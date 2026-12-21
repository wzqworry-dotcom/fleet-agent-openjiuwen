"""驾驶舱本地编排和真实 openJiuwen 子进程联测，仅使用离线合成数据。"""
import logging
import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from fleet_agent.demo import DemoSource
from fleet_agent.source import FleetError
from fleet_agent.web_worker import Worker

logging.disable(logging.INFO)
from fleet_agent.cockpit_run import _input, run_cockpit
from fleet_agent.geo_workflows import DEMO_VINS


TEAM = "示例一车队"
MONTHS = ["202509", "202510", "202511"]
VIN, OTHER = DEMO_VINS[:2]


class CockpitInputTests(unittest.TestCase):
    def test_vin_and_month_normalization(self):
        query = f" {OTHER.lower()}，{VIN}；{OTHER} 、{VIN.lower()} "
        self.assertEqual(_input(dict(kind="positions", vins=query)),
                         ("positions", [OTHER, VIN], "", [], ""))
        self.assertEqual(_input(dict(query=f"查看 {VIN} 2025年10月常跑城市")),
                         ("cities", [VIN], "", ["202510"], "202510"))
        self.assertEqual(_input(dict(team=" 示例一车队 ", months="202511,202510，202509 202510")),
                         ("all", None, TEAM, MONTHS, "202511"))

    def test_invalid_scope_rejected_before_lookup(self):
        cases = [
            (None, "INVALID_QUERY"),
            (dict(query=" "), "INVALID_QUERY"),
            (dict(query="看看地图"), "NEED_SCOPE"),
            (dict(kind="private"), "INVALID_KIND"),
            (dict(team=VIN, months=MONTHS), "INVALID_TEAM"),
            (dict(team=TEAM, months=[]), "INVALID_MONTH"),
            (dict(team=TEAM, months=MONTHS, focus="202508"), "INVALID_MONTH"),
            (dict(team=TEAM, months=[f"{2020 + i // 12}{1 + i % 12:02d}" for i in range(25)]), "INVALID_MONTH"),
            (dict(kind="positions", vins=["I" + VIN[1:]]), "INVALID_VIN"),
            (dict(kind="positions", vins=[f"TSTFLEET{i:09d}" for i in range(101)]), "INVALID_VIN"),
            (dict(kind="cities", vins=VIN, months=[]), "INVALID_MONTH"),
            (dict(kind="all", vins=VIN, months=MONTHS), "INVALID_MONTH"),
        ]
        for params, code in cases:
            with self.subTest(code=code, params=params):
                with self.assertRaises(FleetError) as failure:
                    _input(params)
                self.assertEqual(failure.exception.code, code)
                self.assertNotIn(VIN, str(failure.exception))

    def test_explicit_team_overrides_previous(self):
        params = dict(query="打开示例一车队经营驾驶舱 2025年10月", previous=dict(team="原车队", months=MONTHS))
        self.assertEqual(_input(params), ("all", None, TEAM, ["202510"], "202510"))


class CockpitRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []

    def trace(self, name, details):
        self.events.append((name, details))

    def events_for(self, name):
        return [data for key, data in self.events if key == name]

    def assert_private(self, result):
        for secret in (VIN, OTHER, "demo-", "SECRET"):
            self.assertNotIn(secret, str((result["board"], result["report"], self.events)))

    async def test_worker_end_to_end_and_followups(self):
        worker = Worker("demo")
        self.addAsyncCleanup(worker.close)

        async def lookup(**params):
            self.events.clear()
            result = await worker.cockpit(dict(mode="demo", **params), self.trace)
            self.assert_private(result)
            return result

        first = await lookup(query="打开示例一车队2025年9月至11月的经营驾驶舱")
        proc = worker._process
        board = first["board"]
        self.assertTrue(board["demo"])
        self.assertFalse(board["direct"])
        self.assertEqual((board["team"], board["months"], board["month"]), (TEAM, MONTHS, "202511"))
        self.assertEqual((board["records"], board["vehicles"], len(board["groups"])), (18, 6, 6))
        self.assertEqual([r["received"] for r in self.events_for("page")], [5, 5, 5, 3])
        self.assertCountEqual([r["name"] for r in self.events_for("geo_workflow")],
                              ["vehicle_last_positions", "vehicle_frequent_cities"])
        self.assertEqual([v["ok"] for v in board["coverage"].values()], [6, 6])
        self.assertEqual(self.events_for("alerts"), [{"count": len(board["alerts"])}])
        self.assertIn("stale_position", [a["code"] for a in board["alerts"]])
        self.assertIn("车队运营诊断与综合分析报告", first["report"])
        self.assertIn("2025 年 11 月核查清单", first["report"])
        self.assertIn("车辆001", first["report"])
        self.assertEqual(self.events_for("excel"), [{"status":"building"}, {"status":"ready"}])
        with ZipFile(BytesIO(first["excel"])) as book:
            self.assertIsNone(book.testzip())
            names = book.read("xl/workbook.xml").decode()
            for label in ("07-全网对标", "10-经营异常核查", "11-车辆城市分布"):
                self.assertIn(label, names)
            xml = "".join(book.read(p).decode() for p in book.namelist() if p.endswith((".xml", ".rels")))
            self.assertIn("南京市", xml)
            for vehicle in board["fleet"]:
                pos = vehicle["position"]
                for secret in (pos["district"], pos["time"], str(pos["lng"]), "demo-"):
                    self.assertNotIn(secret, xml)

        scope = dict(team=board["team"], months=board["months"])
        second = await lookup(**scope, focus="202510")
        focused = second["board"]
        self.assertEqual(focused["monthly"], board["monthly"])
        self.assertEqual([v["id"] for v in focused["fleet"]], [v["id"] for v in board["fleet"]])
        self.assertEqual(focused["fleet"][0]["dailyKm"], 180)
        self.assertEqual({a["month"] for a in focused["alerts"]}, {"202510"})
        self.assertIn("2025 年 10 月核查清单", second["report"])
        self.assertNotIn("2025 年 11 月核查清单", second["report"])

        third = await lookup(query="10月常跑城市呢？", previous=scope)
        cities = third["board"]
        self.assertEqual((cities["team"], cities["months"], cities["kind"]), (TEAM, ["202510"], "cities"))
        self.assertEqual([r["name"] for r in self.events_for("geo_workflow")], ["vehicle_frequent_cities"])
        self.assertTrue(all(v["position"]["status"] == "unqueried" for v in cities["fleet"]))
        self.assertNotIn("末次位置有效", third["report"])

        direct = await lookup(query=f"查 {OTHER} 和 {VIN} 的末次位置")
        single = direct["board"]
        self.assertTrue(single["direct"])
        self.assertEqual((single["vehicles"], single["records"], single["months"]), (2, 0, []))
        self.assertEqual([v["position"]["city"] for v in single["fleet"]], ["常州市", "南京市"])
        self.assertTrue(all(v["cityStatus"] == "unqueried" for v in single["fleet"]))
        self.assertFalse(self.events_for("page"))
        self.assertEqual((direct["report"], direct["excel"]), ("", None))
        self.assertIs(worker._process, proc)

    async def test_empty_and_partially_empty_interval(self):
        for months, records in [(["202508"], 0), (["202511", "202512"], 6)]:
            with self.subTest(months=months):
                self.events.clear()
                result = await run_cockpit(DemoSource(), dict(team=TEAM, months=months), self.trace, demo=True)
                board = result["board"]
                self.assertEqual((board["records"], board["fleet"], board["alerts"]), (records, [], []))
                self.assertEqual(board["monthly"][-1]["vehicles"], 0)
                self.assertIsNone(board["monthly"][-1]["days"])
                self.assertFalse(self.events_for("geo_workflow"))
                self.assertIn("未查到匹配记录", result["report"])
                self.assertEqual(result["excel"] is not None, bool(records))

    async def test_geo_failure_keeps_business_report_and_distinct_statuses(self):
        params = dict(team=TEAM, months=["202510"])
        with patch("fleet_agent.cockpit_run.query_positions", side_effect=RuntimeError("SECRET")):
            result = await run_cockpit(DemoSource(), params, self.trace, demo=True)
        self.assert_private(result)
        board = result["board"]
        self.assertEqual(board["coverage"]["positions"],
                         dict(ok=0, missing=0, error=6, reasons={"GEO_FAILED":6}))
        self.assertEqual(board["coverage"]["cities"]["ok"], 6)
        self.assertTrue(all(v["position"]["status"] == "error" and v["cityStatus"] == "ok"
                            for v in board["fleet"]))
        self.assertIn("查询失败 6 台", result["report"])
        self.assertTrue(result["excel"])
        self.assertNotIn("stale_position", [a["code"] for a in board["alerts"]])

        missing = await run_cockpit(DemoSource(), dict(vins=[VIN], months=["202508"], kind="cities"),
                                    self.trace, demo=True)
        self.assertEqual(missing["board"]["coverage"]["cities"], dict(ok=0, missing=1, error=0, reasons={}))
        self.assertEqual(missing["board"]["fleet"][0]["cityStatus"], "missing")

    async def test_spreadsheet_failure_does_not_discard_diagnosis(self):
        with patch("fleet_agent.cockpit_run.create_report", side_effect=ValueError("SECRET")):
            result = await run_cockpit(DemoSource(), dict(team=TEAM, months=MONTHS), self.trace, demo=True)
        self.assert_private(result)
        self.assertIsNone(result["excel"])
        self.assertEqual(self.events_for("excel")[-1], {"status":"failed"})
        self.assertIn("核查清单", result["report"])
        self.assertEqual(result["board"]["records"], 18)
