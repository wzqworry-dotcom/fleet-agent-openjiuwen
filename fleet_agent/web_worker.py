"""一种模型和数据源共用一个子进程，隔离 openJiuwen 的全局 Runner。"""
import asyncio
import base64
import json
import logging
from pathlib import Path
import subprocess
import sys

from .source import FleetError


# (本地规则, 合成数据)。模式是唯一的子进程参数，用户输入只走管道。
_MODES = {"local": (True, False), "demo": (True, True),
          "deepseek": (False, False), "demo-deepseek": (False, True)}
_ROOT = Path(__file__).resolve().parents[1]
_TIMEOUT = 240
_MAX_LINE = 32 * 1024 * 1024


def _line(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()


class Worker:
    def __init__(self, mode: str):
        if mode not in _MODES:
            raise FleetError("INVALID_MODE", "请选择有效的模型及数据模式。")
        self._mode = mode
        self._lock = asyncio.Lock()
        self._process = None

    async def _start(self):
        self._process = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-X", "utf8", "-u", "-m", "fleet_agent.web_worker", self._mode,
            cwd=_ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=_MAX_LINE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    async def _stop(self, force=False):
        proc, self._process = self._process, None
        if proc is None:
            return
        if not force:
            proc.stdin.close()  # 正常退出让 Engine 清理全部会话和本机回环端点。
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
                return
            except TimeoutError:
                pass
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()

    async def _request(self, request, trace=None):
        async with self._lock:
            try:
                async with asyncio.timeout(_TIMEOUT):
                    if self._process is None or self._process.returncode is not None:
                        if request["op"] == "forget":
                            return
                        await self._start()
                    proc = self._process
                    proc.stdin.write(_line(request))
                    await proc.stdin.drain()
                    while True:
                        line = await proc.stdout.readline()
                        if not line:
                            raise EOFError
                        reply = json.loads(line)
                        if "trace" not in reply:
                            break
                        if trace is not None:
                            trace(*reply["trace"])
                    if "error" in reply:
                        if reply.get("fatal"):
                            await self._stop()
                        error = FleetError(*reply["error"])
                    else:
                        result = reply["result"]
                        if result and result["excel"] is not None:
                            result["excel"] = base64.b64decode(result["excel"], validate=True)
                        return result
            except asyncio.CancelledError:
                # 未读完的应答不能留给下一个会话。
                await self._stop(force=True)
                raise
            except TimeoutError:
                await self._stop(force=True)
                raise FleetError("WORKER_TIMEOUT", "分析超时，请重新提供车队和月份。") from None
            except Exception:
                await self._stop(force=True)
                raise FleetError("WORKER_FAILED", "分析进程已中断，请重新提供车队和月份。") from None
            raise error  # 业务错误已完整读回，其余会话可继续复用进程。

    async def ask(self, sid: str, query: str, trace) -> dict:
        return await self._request({"op": "ask", "sid": sid, "query": query}, trace)

    async def cockpit(self, params: dict, trace) -> dict:
        if self._mode not in ("local", "demo") or params.get("mode") != self._mode:
            raise FleetError("INVALID_MODE", "驾驶舱仅支持本地或示例数据模式。")
        return await self._request({"op": "cockpit", "params": params}, trace)

    async def forget(self, sid: str):
        await self._request({"op": "forget", "sid": sid})

    async def close(self):
        async with self._lock:
            await self._stop()


async def _serve(mode, send):
    # 只在子进程加载 SDK。合成模式不读取业务配置。
    from .__main__ import DEFAULT_CONFIG, load_source
    from .demo import DemoSource
    from .web_engine import Engine

    local, demo = _MODES[mode]
    source = DemoSource() if demo else load_source(DEFAULT_CONFIG)

    def trace(event, data):
        send({"trace": [event, data]})

    async with Engine(source, local, demo) as engine:
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):
            request = json.loads(line)
            try:
                if request["op"] == "forget":
                    await engine.forget(request["sid"])
                    send({"result": None})
                    continue
                if request["op"] == "ask":
                    result = await engine.ask(request["sid"], request["query"], trace)
                elif request["op"] == "cockpit" and local and request["params"].get("mode") == mode:
                    from .cockpit_run import run_cockpit
                    result = await run_cockpit(source, request["params"], trace, demo=demo)
                else:
                    raise FleetError("INVALID_OPERATION", "未知的分析操作。")
                if result["excel"] is not None:
                    result["excel"] = base64.b64encode(result["excel"]).decode("ascii")
                send({"result": result})
            except FleetError as exc:
                send({"error": [exc.code, str(exc)]})
            except Exception:
                send({"error": ["ANALYSIS_FAILED", "本轮分析失败，请核对查询条件后重试。"]})
            finally:
                # 等待下一轮时不保留上次驾驶舱参数或位置结果。
                line = request = result = None


def _main():
    logging.disable(logging.CRITICAL)
    output, sys.stdout = sys.stdout.buffer, sys.stderr

    def send(message):
        data = _line(message)
        if len(data) > _MAX_LINE:
            raise FleetError("REPORT_TOO_LARGE", "报告过大，请缩短查询月份范围。")
        output.write(data)
        output.flush()

    try:
        asyncio.run(_serve(sys.argv[1], send))
    except FleetError as exc:
        send({"fatal": True, "error": [exc.code, str(exc)]})
    except Exception:
        send({"fatal": True, "error": ["WORKER_FAILED", "分析进程异常，请重新指定车队和月份。"]})


if __name__ == "__main__":
    _main()
