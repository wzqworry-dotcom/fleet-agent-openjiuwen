"""驾驶舱 HTTP 契约。只用模拟 Worker 和本机端口，不连接模型和业务接口。"""
import asyncio
import base64
import json
import unittest

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from fleet_agent.source import FleetError
from fleet_agent.web import COOKIE, create_app
from fleet_agent.web_worker import Worker


HEADERS = {"X-Fleet": "web"}
VIN = "TESTFLEET00000001"


class Stub:
    def __init__(self, mode):
        self.calls = []
        self.release = asyncio.Event()

    async def ask(self, sid, query, trace):
        self.calls.append(("ask", query))
        return dict(answer="请提供月份。", tool=None, records=None)

    async def cockpit(self, params, trace):
        self.calls.append(("cockpit", params))
        if params.get("kind") == "timeout":
            raise FleetError("TIMEOUT", "请稍后再试。")
        if params.get("kind") == "exception":
            raise RuntimeError("SECRET")
        trace("internal", {"value": "SECRET"})
        trace("geo_workflow", {"name": "position", "requested": 2, "vin": VIN})
        if params.get("kind") == "wait":
            await asyncio.wait_for(self.release.wait(), timeout=5)
        trace("geo_progress", {"name": "position", "requested": 2, "completed": 2, "params": params})
        trace("geo_result", {"name": "position", "ok": 1, "missing": 1, "error": 0, "locations": ["SECRET"]})
        trace("alerts", {"count": 1, "data": "SECRET"})
        minimal = params.get("kind") == "locations"
        if not minimal:
            trace("excel", {"status": "ready", "source": "SECRET"})
        return dict(board={"fleet": [{"id": "车辆01"}]}, private="SECRET",
                    report="" if minimal else "# 车队\n\n<script>1</script>\n\n![file](https://example.invalid/map)",
                    excel=None if minimal else b"PK\x03\x04test")

    async def close(self):
        pass


class CockpitWebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.workers = {k: Stub(k) for k in ("local", "demo", "deepseek", "demo-deepseek")}
        app = create_app(self.workers.get, dict.fromkeys(self.workers, True))
        self.client = TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, **params):
        return await self.client.post("/api/cockpit", json=params, headers=HEADERS)

    async def test_stream_scoped_to_one_request(self):
        state = await self.client.get("/api/state")
        self.assertTrue(COOKIE.endswith("_5"))
        self.assertTrue(state.cookies[COOKIE]["httponly"])
        params = dict(mode="demo", kind="wait", team="示例车队", months=["202510"], focus="202510",
                      vins=[VIN], query="常跑城市", previous={})
        r = await self.post(**params)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.content_type, "application/x-ndjson")
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        try:
            self.assertEqual(json.loads(await r.content.readline()), {"type": "start"})
            first = json.loads(await asyncio.wait_for(r.content.readline(), timeout=2))
            self.assertEqual(first["event"], "geo_workflow")
            self.assertEqual(first["data"], {"name": "position", "requested": 2})
            self.assertEqual((await self.post(mode="local")).status, 409)
        finally:
            self.workers["demo"].release.set()
        events = [json.loads(line) async for line in r.content]
        self.assertEqual([e["event"] for e in events[:-1]], ["geo_progress", "geo_result", "alerts", "excel"])
        self.assertEqual(events[1]["data"], {"name": "position", "ok": 1, "missing": 1, "error": 0})
        self.assertEqual(self.workers["demo"].calls, [("cockpit", params)])
        last = events[-1]
        self.assertEqual(set(last), {"type", "board", "html", "excel", "ms"})
        self.assertEqual(last["type"], "result")
        self.assertEqual(last["board"]["fleet"][0]["id"], "车辆01")
        self.assertIn("&lt;script&gt;", last["html"])
        self.assertNotIn("<img", last["html"])
        self.assertEqual(base64.b64decode(last["excel"], validate=True), b"PK\x03\x04test")
        for word in (VIN, "SECRET", "download"):
            self.assertNotIn(word, str(events))
        self.assertEqual((await (await self.client.get("/api/state")).json())["chats"], [])

    async def test_mode_origin_session_and_input_checks(self):
        self.assertEqual((await self.post(mode="demo")).status, 401)
        await self.client.get("/api/state")
        for headers in ({}, {**HEADERS, "Origin": "https://example.invalid"}, {**HEADERS, "Host": "external.invalid"}):
            self.assertEqual((await self.client.post("/api/cockpit", headers=headers, json={"mode": "demo"})).status, 403)
        for bad in ({}, {"mode": []}, {"mode": "deepseek"}, {"mode": "demo-deepseek"},
                    {"mode": "demo", "url": "untrusted"}, {"mode": "demo", "vins": ["\ud800"]},
                    {"mode": "demo", "previous": {"value": float("nan")}}):
            self.assertEqual((await self.post(**bad)).status, 400)
        self.assertFalse(any(w.calls for w in self.workers.values()))
        for mode in ("deepseek", "demo-deepseek", "local"):
            worker = Worker(mode)
            with self.assertRaises(FleetError):
                await worker.cockpit({"mode": "demo"}, None)
            self.assertIsNone(worker._process)
        for path in ("geo-base.js", "geo-map.js", "geo-map.css"):
            self.assertEqual((await self.client.get("/static/" + path)).status, 200)
        self.assertEqual((await self.client.get("/static/arbitrary.js")).status, 404)

    async def test_safe_errors_and_optional_export(self):
        await self.client.get("/api/state")
        for kind, code in (("exception", "WEB_FAILURE"), ("timeout", "TIMEOUT")):
            r = await self.post(mode="local", kind=kind)
            last = [json.loads(line) async for line in r.content][-1]
            self.assertEqual(set(last), {"type", "code", "error", "ms"})
            self.assertEqual(last["code"], code)
            self.assertNotIn("SECRET", str(last))
        r = await self.post(mode="local", kind="locations")
        last = [json.loads(line) async for line in r.content][-1]
        self.assertEqual((last["html"], last["excel"]), ("", None))
        self.assertTrue(last["board"])
        self.assertEqual((await (await self.client.get("/api/state")).json())["chats"], [])

    async def test_chat_cannot_forward_or_save_sensitive_queries(self):
        await self.client.get("/api/state")
        for query in (VIN, VIN[:9] + " " + VIN[9:], "多月对标 " + VIN, "查常跑 城市", "定位", "车辆在哪儿",
                      "查看车辆的末次位置", "车辆分布", "途经城市",
                      "车架号", "vin", "ｖｉｎ", "查一下经纬度", "查询车辆路线类型"):
            for mode in self.workers:
                r = await self.client.post("/api/chat", json=dict(mode=mode, query=query, online=True), headers=HEADERS)
                self.assertEqual(r.status, 400)
                self.assertIn("驾驶舱", (await r.json())["error"])
        self.assertFalse(any(w.calls for w in self.workers.values()))
        self.assertEqual((await (await self.client.get("/api/state")).json())["chats"], [])
        questions = ["分析联调测试一车队2026年9月至11月运营情况", "联调测试一车队202509 202510 202511多月对标"]
        for q in questions:
            r = await self.client.post("/api/chat", json=dict(mode="demo", query=q), headers=HEADERS)
            self.assertEqual(r.status, 200)
            await r.read()
        self.assertEqual(self.workers["demo"].calls, [("ask", q) for q in questions])
