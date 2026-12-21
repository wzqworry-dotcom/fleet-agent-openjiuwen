"""本机 Web 入口。浏览器只接收对话、工具事件和已核验的分析结果。"""
import argparse
import asyncio
import base64
import contextlib
import json
import os
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import web
from dotenv import dotenv_values
from markdown_it import MarkdownIt

from .source import FleetError
from .web_worker import Worker

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "fleet_agent" / "static"
MD = MarkdownIt("commonmark", {"html": False}).enable("table").disable(["link", "image", "autolink"])
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPIRY = 7200
MAX_CHATS = 20
MAX_TURNS = 30
COOKIE = "fleet_workspace_5"
COCKPIT_FIELDS = {"mode", "kind", "team", "months", "focus", "vins", "query", "previous"}
# 挡在发起模型请求、创建对话和保存历史之前。连续 VIN、全角字符和常用位置问法均走本地驾驶舱。
LOCAL_QUERY = re.compile(
    r"[A-Za-z0-9]{17}|(?<![a-z])vins?(?![a-z])|车架号|车辆识别代[号码]|"
    r"定位|位置|经纬度|经度|纬度|地理分布|车辆分布|地图|轨迹|常跑|常去城市|常驻城市|途经城市|路线类型|"
    r"(?:车|车辆|车队).{0,10}(?:在哪|去过|跑哪|分布在哪|停在哪|常去)|末次上报|"
    r"(?:longitude|latitude|vehiclelocation|frequentcities)", re.IGNORECASE)
# “202509 202510 202511”去空格后有 18 位数字，先保护按空格枚举的月份。
_MONTH = r"(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])"
MONTH_LIST = re.compile(rf"(?<![A-Za-z0-9]){_MONTH}(?:\s+{_MONTH}){{2,}}(?![A-Za-z0-9])")
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data:; object-src 'none'; base-uri 'none'; "
                                "form-action 'self'; frame-ancestors 'none'"),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# 仅暴露工作流的字段白名单。不要把 SDK 日志或原始工具消息拼入响应。
OBSERVED = {
    "skill": ("name", "status"), "agent": ("type", "model"), "tool": ("name", "months", "metric"),
    "cache": ("status",), "workflow": ("name", "months"), "normalize": ("months",),
    "single_month": ("month", "pageSize"), "page": ("number", "received", "expected"),
    "reconcile": ("records",), "aggregate": ("groups", "distinctVins"), "component": ("name", "groups"),
    "diagnosis": ("skill", "records", "groups", "actions"), "excel": ("status",), "context": ("status",),
    "geo_workflow": ("name", "requested"), "geo_progress": ("name", "requested", "completed"),
    "geo_result": ("name", "ok", "missing", "error"), "alerts": ("count",),
}


def available_modes():
    cfg = (ROOT / "fleet.local.json").is_file()
    key = os.getenv("DEEPSEEK_API_KEY") or dotenv_values(ROOT / ".env", interpolate=False).get("DEEPSEEK_API_KEY")
    online = bool(key and key.strip() and key.strip().lower() not in {"your_key", "sk-xxx", "your_api_key"})
    return {"local": cfg, "demo": True, "deepseek": cfg and online, "demo-deepseek": online}


@dataclass
class Chat:
    mode: str
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    turns: list = field(default_factory=list)
    files: dict = field(default_factory=dict)
    busy: bool = False

    def public(self):
        return {"mode": self.mode, "id": self.id, "turns": self.turns, "busy": self.busy}


@dataclass
class Workspace:
    chats: dict = field(default_factory=dict)
    touched: float = field(default_factory=time.monotonic)
    cockpit_busy: bool = False


@web.middleware
async def local_only(request, handler):
    host = request.host.lower()
    if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host):
        raise web.HTTPForbidden()
    if request.headers.get("Origin", "http://" + host) != "http://" + host:
        raise web.HTTPForbidden()
    if request.method not in {"GET", "HEAD"} and request.headers.get("X-Fleet") != "web":
        raise web.HTTPForbidden()
    result = await handler(request)
    if not result.prepared:
        result.headers.update(HEADERS)
    return result


def problem(text, status=400):
    return web.json_response({"error": text}, status=status)


async def read_body(request):
    try:
        body = json.loads((await request.read()).decode("utf-8"))
        if isinstance(body, dict):
            # 过滤转义后的孤立代理字符和非有限数字，避免损坏复用的 Worker 管道。
            json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            return body
    except (ValueError, RecursionError):
        pass
    return None


class Desk:
    def __init__(self, factory=Worker, modes=None):
        self.modes = modes or available_modes()
        self.workers = {name: factory(name) for name, enabled in self.modes.items() if enabled}
        self.spaces = {}

    def space(self, request):
        space = self.spaces.get(request.cookies.get(COOKIE))
        if space is None:
            raise web.HTTPUnauthorized(text="会话已失效，请刷新页面。")
        space.touched = time.monotonic()
        return space

    async def state(self, request):
        key = request.cookies.get(COOKIE)
        if key not in self.spaces:
            if len(self.spaces) >= 40:
                return problem("本机工作区数量已达上限，请稍后重试。", 429)
            key = secrets.token_urlsafe(32)
            self.spaces[key] = Workspace()
        space = self.spaces[key]
        space.touched = time.monotonic()
        res = web.json_response({"modes": self.modes, "chats": [c.public() for c in space.chats.values()]})
        res.set_cookie(COOKIE, key, httponly=True, samesite="Strict", path="/api")
        return res

    async def remove(self, request):
        space = self.space(request)
        chat = space.chats.get(request.match_info["id"])
        if chat is None:
            raise web.HTTPNotFound()
        if chat.busy:
            return problem("本轮正在分析，请稍后再删除。", 409)
        del space.chats[chat.id]
        await self.workers[chat.mode].forget(chat.id)
        return web.json_response({"ok": True})

    async def download(self, request):
        space = self.space(request)
        key = request.match_info["key"]
        for chat in space.chats.values():
            if key in chat.files:
                title, binary = chat.files[key]
                return web.Response(body=binary, content_type=EXCEL,
                                    headers={"Content-Disposition": 'attachment; filename="' + title + '"'})
        raise web.HTTPNotFound()

    async def ask(self, request):
        space = self.space(request)
        body = await read_body(request)
        if not body or not isinstance(body.get("query"), str):
            return problem("请输入问题。")
        query = body["query"].strip()
        if not query or len(query) > 1500 or re.search(r"[\x00\ud800-\udfff]", query):
            return problem("请输入 1 至 1500 个字符。")
        normalized = re.sub(r"[\u200b-\u200d\ufeff]", "", unicodedata.normalize("NFKC", query))
        compact = re.sub(r"\s+", "", MONTH_LIST.sub("月份", normalized))
        if LOCAL_QUERY.search(normalized) or LOCAL_QUERY.search(compact):
            return problem("车辆位置、常跑城市及含 VIN 的查询请使用经营驾驶舱。该请求不会发送给模型。")
        mode, cid = body.get("mode"), body.get("id")
        if not isinstance(mode, str) or mode not in self.workers:
            return problem("此模式尚未配置，请选择其他模式。")
        if "deepseek" in mode and body.get("online") is not True:
            return problem("需在页面确认使用在线模型。")
        if cid is None:
            if len(space.chats) >= MAX_CHATS:
                return problem("已保留 20 个对话，请先删除不需要的对话。", 409)
            chat = Chat(mode)
            space.chats[chat.id] = chat
        else:
            chat = space.chats.get(cid) if isinstance(cid, str) else None
            if not chat or chat.mode != mode:
                return problem("对话已失效或模式发生变化，请新建对话。", 409)
        if chat.busy:
            return problem("请等待上一轮完成。", 409)
        if len(chat.turns) >= MAX_TURNS:
            return problem("本次对话已达 30 轮，请新建对话继续。", 409)
        chat.busy = True
        try:
            return await self.stream(request, mode, body, chat, query)
        finally:
            space.touched = time.monotonic()
            chat.busy = False

    async def cockpit(self, request):
        space = self.space(request)
        body = await read_body(request)
        if not body or not body.keys() <= COCKPIT_FIELDS:
            return problem("驾驶舱请求格式不正确。")
        mode = body.get("mode")
        if mode not in ("demo", "local") or mode not in self.workers:
            return problem("驾驶舱仅支持已配置的本地或示例数据模式。")
        if space.cockpit_busy:
            return problem("驾驶舱正在查询，请等待本轮完成。", 409)
        space.cockpit_busy = True
        try:
            return await self.stream(request, mode, body)
        finally:
            space.touched = time.monotonic()
            space.cockpit_busy = False

    async def stream(self, request, mode, body, chat=None, query=None):
        response = web.StreamResponse(headers={**HEADERS, "Content-Type": "application/x-ndjson; charset=utf-8"})
        await response.prepare(request)
        events = asyncio.Queue()
        start = time.monotonic()
        turn = {"query": query, "at": int(time.time() * 1000), "trace": []} if chat else {}

        def trace(event, data):
            if event in OBSERVED:
                details = {k: data[k] for k in OBSERVED[event] if k in data}
                item = {"event": event, "data": details, "ms": int((time.monotonic() - start) * 1000)}
                if chat:
                    turn["trace"].append(item)
                events.put_nowait({"type": "trace", **item})

        async def generate():
            try:
                if not chat:
                    # 单次返回，不生成服务端下载地址，不写入工作区对话或报告历史。
                    result = await self.workers[mode].cockpit(body, trace)
                    excel = result.get("excel")
                    turn.update(board=result["board"], html=MD.render(result.get("report") or ""),
                                excel=base64.b64encode(excel).decode("ascii") if excel else None)
                    return
                result = await self.workers[mode].ask(chat.id, query, trace)
                excel = result.pop("excel", None)
                for field_name in ("answer", "tool", "team", "months", "records", "vehicles", "chart"):
                    turn[field_name] = result.get(field_name)
                if excel:
                    token = secrets.token_hex(16)
                    chat.files[token] = (f"fleet-{time.strftime('%Y%m%d-%H%M%S')}-{token[:6]}.xlsx", excel)
                    turn["download"] = f"/api/excel/{token}"
                if result["tool"] and result["records"]:
                    turn["html"] = MD.render(result["answer"])
            except FleetError as exc:
                turn.update(error=str(exc), code=exc.code)
            except Exception:
                turn.update(error="本次分析未完成，请重新提供车队和月份。", code="WEB_FAILURE")
            finally:
                turn["ms"] = int((time.monotonic() - start) * 1000)
                if chat:
                    chat.turns.append(turn)
                events.put_nowait({"type": "result", "turn": turn} if chat else {"type": "result", **turn})

        events.put_nowait({"type": "start", "id": chat.id} if chat else {"type": "start"})
        job = asyncio.create_task(generate())
        try:
            while True:
                event = await events.get()
                await response.write((json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n").encode())
                if event["type"] == "result":
                    break
        except ConnectionError:
            pass  # 刷新页面后仍能取回已完成的报告。
        finally:
            await job
        return response

    async def prune(self):
        while True:
            await asyncio.sleep(60)
            for key, space in list(self.spaces.items()):
                if (time.monotonic() - space.touched > EXPIRY and not space.cockpit_busy
                        and not any(c.busy for c in space.chats.values())):
                    del self.spaces[key]
                    for chat in space.chats.values():
                        await self.workers[chat.mode].forget(chat.id)

    async def lifetime(self, _app):
        task = asyncio.create_task(self.prune())
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await asyncio.gather(*(w.close() for w in self.workers.values()))


async def asset(request):
    name = request.match_info.get("name", "index.html")
    if name not in {"index.html", "app.css", "app.js", "truck.svg", "mark.svg",
                    "geo-map.js", "geo-base.js", "geo-map.css", "cockpit.js", "cockpit.css"}:
        raise web.HTTPNotFound()
    return web.FileResponse(STATIC / name)


def create_app(factory=Worker, modes=None):
    app = web.Application(middlewares=[local_only], client_max_size=16384)
    desk = Desk(factory, modes)
    app.cleanup_ctx.append(desk.lifetime)
    app.router.add_get("/", asset)
    app.router.add_get("/static/{name}", asset)
    app.router.add_get("/api/state", desk.state)
    app.router.add_post("/api/chat", desk.ask)
    app.router.add_post("/api/cockpit", desk.cockpit)
    app.router.add_delete("/api/chat/{id}", desk.remove)
    app.router.add_get("/api/excel/{key}", desk.download)
    return app


def main():
    parser = argparse.ArgumentParser(description="车队智析 · 仅监听本机地址")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--open", action="store_true", help="启动后在默认浏览器打开页面，已有同一服务时直接复用")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("请选择 1 到 65535 之间的端口。")
    address = f"http://127.0.0.1:{args.port}/"
    if args.open:
        from urllib.request import ProxyHandler, build_opener
        import webbrowser
        from .source import _NoRedirect

        # 双击启动器时优先复用本机服务，保留当前对话和工作簿。
        try:
            with build_opener(ProxyHandler({}), _NoRedirect()).open(address, timeout=1) as res:
                if res.read(65536) == (STATIC / "index.html").read_bytes():
                    webbrowser.open(address)
                    return
        except OSError:
            pass

    def ready(message):
        print(message, flush=True)
        if args.open:
            webbrowser.open(address)

    web.run_app(create_app(), host="127.0.0.1", port=args.port, access_log=None, print=ready)


if __name__ == "__main__":
    main()
