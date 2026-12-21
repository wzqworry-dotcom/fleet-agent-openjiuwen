"""只连本机 aiohttp 测试端口，注入假 Worker，不读业务配置或调用模型。"""
import asyncio
import json
import unittest

from aiohttp import ClientSession, CookieJar
from aiohttp.test_utils import TestClient, TestServer

from fleet_agent.source import FleetError
from fleet_agent.web import COOKIE, EXCEL, create_app


HEADERS = {"X-Fleet": "web"}
FILE = b"PK\x03\x04offline-test-workbook"
ANSWER = """# 示例报告

<script>test()</script>

[文档](https://example.invalid/) ![图片](https://example.invalid/chart)

<https://example.invalid/>

| 月份 | 台数 |
|---|---|
| 202510 | 2 |
"""


class FakeWorker:
    def __init__(self, mode):
        self.mode = mode
        self.calls, self.forgotten = [], []
        self.release = asyncio.Event()
        self.closed = False

    async def ask(self, sid, query, trace):
        self.calls.append((sid, query))
        trace("tool", {"name": "fleet_diagnosis", "months": "202510", "rows": ["PRIVATE_ROW"]})
        trace("internal", {"message": "PRIVATE_LOG"})
        if query == "等待":
            await asyncio.wait_for(self.release.wait(), timeout=5)
        if query == "服务超时":
            raise FleetError("TIMEOUT", "查询超时，请重试。")
        if query == "异常":
            raise RuntimeError("PRIVATE_EXCEPTION")
        if query == "补问":
            return dict(answer="请补充月份。", tool=None, team="", months=[],
                        records=None, vehicles=None, chart=[], excel=None)
        trace("reconcile", {"records": 2})
        return dict(answer=ANSWER, tool="fleet_diagnosis", team="示例车队", months=["202510"],
                    records=2, vehicles=2, chart=[], excel=FILE, raw="PRIVATE_INTERNAL")

    async def forget(self, sid):
        self.forgotten.append(sid)

    async def close(self):
        self.closed = True


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.workers = {}

        def factory(mode):
            self.workers[mode] = FakeWorker(mode)
            return self.workers[mode]

        self.modes = {"demo": True, "local": False, "demo-deepseek": True}
        app = create_app(factory=factory, modes=self.modes)
        self.client = TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.worker = self.workers["demo"]
        self.initial = await self.client.get("/api/state")
        self.assertEqual(await self.initial.json(), {"modes": self.modes, "chats": []})

    async def start(self, query, **kwargs):
        body = {"mode": "demo", "query": query, **kwargs}
        return await self.client.post("/api/chat", headers=HEADERS, json=body)

    async def ask(self, query, **kwargs):
        response = await self.start(query, **kwargs)
        self.assertEqual(response.status, 200)
        events = [json.loads(line) async for line in response.content]
        self.assertEqual((events[0]["type"], events[-1]["type"]), ("start", "result"))
        self.assertNotIn("PRIVATE_", repr(events))
        return events[0]["id"], events[-1]["turn"]

    async def state(self):
        return await (await self.client.get("/api/state")).json()

    async def test_stream_before_completion_and_history(self):
        response = await self.start(" 等待 ")
        self.assertEqual(response.content_type, "application/x-ndjson")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        try:
            start = json.loads(await asyncio.wait_for(response.content.readline(), timeout=2))
            item = json.loads(await asyncio.wait_for(response.content.readline(), timeout=2))
            self.assertEqual(start["type"], "start")
            sid = start["id"]
            self.assertEqual((item["type"], item["event"]), ("trace", "tool"))
            self.assertEqual(item["data"], {"name": "fleet_diagnosis", "months": "202510"})
            self.assertTrue((await self.state())["chats"][0]["busy"])
            self.assertEqual((await self.start("重复", id=sid)).status, 409)
            self.assertEqual((await self.client.delete("/api/chat/" + sid, headers=HEADERS)).status, 409)
        finally:
            self.worker.release.set()
        rest = [json.loads(line) async for line in response.content]
        self.assertEqual([e["type"] for e in rest], ["trace", "result"])
        turn = rest[-1]["turn"]
        self.assertEqual([t["event"] for t in turn["trace"]], ["tool", "reconcile"])
        self.assertFalse({"excel", "files"} & turn.keys())
        self.assertNotIn("PRIVATE_", repr(turn))
        same, followup = await self.ask("补问", id=sid)
        self.assertEqual(same, sid)
        self.assertFalse({"html", "download"} & followup.keys())
        self.assertEqual(self.worker.calls, [(sid, "等待"), (sid, "补问")])
        chats = (await self.state())["chats"]
        self.assertEqual(chats, [{"id": sid, "mode": "demo", "busy": False, "turns": [turn, followup]}])

    async def test_markdown_and_scoped_download(self):
        cookie = self.initial.cookies[COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"].lower(), "strict")
        sid, turn = await self.ask("诊断")
        html = turn["html"].lower()
        self.assertIn("<table>", html)
        self.assertIn("&lt;script&gt;", html)
        for fragment in ("<script", "<img", "<a ", "href=", "src="):
            self.assertNotIn(fragment, html)
        path = turn["download"]
        fetched = await self.client.get(path)
        self.assertEqual(fetched.content_type, EXCEL)
        self.assertIn("attachment", fetched.headers["Content-Disposition"])
        self.assertIn(".xlsx", fetched.headers["Content-Disposition"])
        self.assertEqual(fetched.headers["Cache-Control"], "no-store")
        self.assertEqual(await fetched.read(), FILE)
        async with ClientSession(base_url=self.client.make_url("/"), cookie_jar=CookieJar(unsafe=True)) as other:
            self.assertEqual((await other.get(path)).status, 401)
            self.assertEqual((await (await other.get("/api/state")).json())["chats"], [])
            self.assertEqual((await other.get(path)).status, 404)
            self.assertEqual((await other.delete("/api/chat/" + sid, headers=HEADERS)).status, 404)
            body = {"id": sid, "mode": "demo", "query": "继续"}
            self.assertEqual((await other.post("/api/chat", json=body, headers=HEADERS)).status, 409)
        self.assertEqual((await self.client.delete("/api/chat/" + sid, headers=HEADERS)).status, 200)
        self.assertEqual(self.worker.forgotten, [sid])
        self.assertEqual((await self.client.get(path)).status, 404)
        self.assertEqual((await self.state())["chats"], [])

    async def test_reject_invalid_origin_input_and_mode(self):
        for headers in ({"Origin": "https://example.invalid"}, {"Host": "outside.invalid"}):
            self.assertEqual((await self.client.get("/api/state", headers=headers)).status, 403)
        self.assertEqual((await self.client.get("/static/.env")).status, 404)
        self.assertEqual((await self.client.post("/api/chat", json={})).status, 403)
        for data in (b"{", b"[]", b"\xff"):
            self.assertEqual((await self.client.post("/api/chat", headers=HEADERS, data=data)).status, 400)
        for query in ("", "  ", None, 12, "a\x00b", "问" * 1501, "\ud800", "b\udfff"):
            self.assertEqual((await self.start(query)).status, 400)
        self.assertEqual((await self.start("问" * 18000)).status, 413)
        for mode in (None, "local", "missing", ["demo"]):
            self.assertEqual((await self.start("查询", mode=mode)).status, 400)
        for consent in (None, False, 1, "true"):
            self.assertEqual((await self.start("查询", mode="demo-deepseek", online=consent)).status, 400)
        self.assertEqual((await self.state())["chats"], [])
        self.assertFalse(any(w.calls for w in self.workers.values()))
        sid, _ = await self.ask("查询", mode="demo-deepseek", online=True)
        self.assertEqual((await self.start("查询", id=sid, mode="demo")).status, 409)

    async def test_utf8_request_ignores_untrusted_charset(self):
        headers = {**HEADERS, "Content-Type": "application/json; charset=invalid-encoding"}
        data = json.dumps({"mode": "demo", "query": "诊断"}, ensure_ascii=False).encode()
        response = await self.client.post("/api/chat", data=data, headers=headers)
        self.assertEqual(response.status, 200)
        events = [json.loads(line) async for line in response.content]
        self.assertEqual(events[-1]["turn"]["query"], "诊断")
        self.assertNotIn("PRIVATE_", repr(events))
        self.assertNotIn("PRIVATE_", repr(await self.state()))

    async def test_safe_errors_and_recovery(self):
        sid, failure = await self.ask("异常")
        self.assertEqual(failure["code"], "WEB_FAILURE")
        self.assertFalse({"html", "answer", "download"} & failure.keys())
        _, timeout = await self.ask("服务超时", id=sid)
        self.assertEqual((timeout["code"], timeout["error"]), ("TIMEOUT", "查询超时，请重试。"))
        _, ok = await self.ask("重试", id=sid)
        self.assertIn("download", ok)
        self.assertNotIn("PRIVATE_", repr(await self.state()))
        await self.client.close()
        self.assertTrue(all(w.closed for w in self.workers.values()))
