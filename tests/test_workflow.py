"""通过真实 openJiuwen 工作流和本地数据源验证节点路由、汇总和失败语义。"""
import asyncio
import json
import logging
import unittest
from unittest.mock import Mock, patch

from fleet_agent.demo import DemoSource
from fleet_agent.source import FleetError, Source

logging.disable(logging.INFO)
from fleet_agent.workflow import compare, normalize


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_month_paging_after_normalization(self):
        events = []
        opener = self.enterContext(patch("fleet_agent.source.build_opener")).return_value
        response = opener.open.return_value.__enter__.return_value
        response.status = 200
        rows = [dict(mt="202509", vin=f"demo-{i}", teamName="A", carType="牵引",
                     energyType="燃油", vehicleAvgMileage1d=100 + i) for i in range(41)]
        response.read.side_effect = [
            json.dumps({"code": 200, "data": {"records": len(rows), "current": i + 1, "pages": 3,
                                              "size": 20, "rows": rows[i * 20:(i + 1) * 20]}}).encode()
            for i in range(3)
        ]
        source = Source("http://localhost/query", 30, "/al/flc/driveAgg/getVehicleOperationByUserAndMonth")
        result = await compare(source, "A", "202509,202509", trace=lambda k, v: events.append((k, v)))
        summary = result["车辆运营汇总"]
        self.assertEqual(summary["processedRecords"], 41)
        self.assertEqual(summary["distinctVins"], 41)
        self.assertEqual(summary["groups"][0]["sampleMean"]["dailyKm"], 120)
        self.assertEqual([v for k, v in events if k == "single_month"], [{"month": "202509", "pageSize": 20}])
        self.assertEqual([v["received"] for k, v in events if k == "page"], [20, 20, 1])
        requests = [json.loads(json.loads(call.args[0].data)["params"]) for call in opener.open.call_args_list]
        self.assertEqual(requests, [{"teamName": "A", "mt": "202509", "pageSize": 20, "pageNum": n}
                                    for n in (1, 2, 3)])
        self.assertEqual(source.page_size, 30)

    async def test_single_month_failure_does_not_retry_as_multiple_months(self):
        opener = self.enterContext(patch("fleet_agent.source.build_opener")).return_value
        response = opener.open.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = json.dumps({"code": 500, "message": "数据未处理完成"}).encode()
        source = Source("http://localhost/query", 30, "/al/flc/driveAgg/getVehicleOperationByUserAndMonth")
        with self.assertRaises(FleetError) as error:
            await compare(source, "A", "202509")
        self.assertEqual(error.exception.code, "DATA_NOT_READY")
        opener.open.assert_called_once()
        self.assertEqual(json.loads(json.loads(opener.open.call_args.args[0].data)["params"])["mt"], "202509")

    async def test_full_flow(self):
        events = []
        result = await compare(DemoSource(), "测试车队", "202511，202509,202510 202510",
                               dealer_code="D01", trace=lambda k, v: events.append((k, v)))
        self.assertEqual(set(result), {"车辆运营汇总"})
        self.assertNotIn("demo-", json.dumps(result))
        s = result["车辆运营汇总"]
        self.assertEqual(s["monthList"], ["202509", "202510", "202511"])
        self.assertTrue(s["complete"])
        self.assertEqual((s["distinctVins"], s["expectedRecords"], s["processedRecords"]), (6, 18, 18))
        self.assertEqual([v["received"] for k, v in events if k == "page"], [5, 5, 5, 3])
        self.assertEqual((s["groupCount"], s["teamBenchmarkCount"], s["dealerBenchmarkCount"]), (6, 6, 6))
        self.assertEqual([m["days1to9"] for m in s["monthly"]], [2, 2, 2])
        g = [g for g in s["groups"] if g["carType"] == "牵引"]
        self.assertEqual([x["sampleMean"]["dailyKm"] for x in g], [201, 181, 221])
        self.assertEqual([x["sampleDeltaVsPrevious"].get("dailyKm") for x in g], [None, -20, 40])

    async def test_skip_missing_month_and_isolate_sessions(self):
        a, b = await asyncio.gather(
            compare(DemoSource(), "A", ["202509", "202511"]),
            compare(DemoSource(), "B", '["202507", "202508"]'),
        )
        a, b = a["车辆运营汇总"], b["车辆运营汇总"]
        self.assertTrue(all(not g["sampleDeltaVsPrevious"] for g in a["groups"]))
        self.assertEqual((a["teamName"], b["teamName"]), ("A", "B"))
        self.assertEqual((a["processedRecords"], b["processedRecords"]), (12, 0))
        self.assertEqual([m["vinCount"] for m in b["monthly"]], [0, 0])
        self.assertEqual(b["groups"], [])

    async def test_no_network_for_invalid_month(self):
        src = Mock(page_size=5)
        with self.assertRaises(FleetError) as e:
            await compare(src, "测试车队", "202513")
        self.assertEqual(e.exception.code, "INVALID_MONTH")
        src.fetch.assert_not_called()

    async def test_inconsistent_second_page_fails_closed(self):
        src = Mock(page_size=5)
        src.fetch.side_effect = [DemoSource().fetch("A", ["202509"], 1), {"records": 7, "rows": []}]
        with self.assertRaises(FleetError) as e:
            await compare(src, "A", "202509,202508")
        self.assertEqual(e.exception.code, "TOTAL_CHANGED")
        self.assertEqual(src.fetch.call_count, 2)

    async def test_group_validity_and_benchmarks(self):
        rows = [
            {"mt": "202412", "vin": "v1", "teamName": "A", "carType": "牵引",
             "energyType": "燃油", "vehicleAvgMileage1d": 100, "vehicleOperationDayCnt1m": 12},
            {"mt": "202501", "vin": "v1", "teamName": "A", "carType": "牵引",
             "energyType": "燃油", "teamId": "T", "vehicleAvgMileage1d": 0,
             "vehicleOperationDayCnt1m": 1, "teamLowOperationRatioPct": 25},
        ]
        rows.append(dict(rows[1], vin="v2", vehicleAvgMileage1d=None, vehicleOperationDayCnt1m=0,
                         teamLowOperationRatioPct=15))
        rows.append(dict(rows[1], vin="v3", energyType="燃气", vehicleAvgMileage1d=220))
        src = Mock(page_size=5)
        src.fetch.return_value = {"records": 4, "rows": rows}
        s = (await compare(src, "A", "202412,202501"))["车辆运营汇总"]
        src.fetch.assert_called_once_with("A", ["202412", "202501"], 1)
        group = next(g for g in s["groups"] if g["mt"] == "202501" and g["energyType"] == "燃油")
        self.assertEqual(group["sampleDeltaVsPrevious"]["dailyKm"], -100)
        self.assertEqual(group["validN"]["dailyKm"], 1)
        self.assertEqual(group["zeroDays"], 1)
        bench = next(g for g in s["teamBenchmarks"] if g["energyType"] == "燃油")
        self.assertEqual(bench["metrics"]["conflicts"], "lowPct")
        self.assertNotIn("lowPct", bench["metrics"])
        self.assertEqual(s["dealerBenchmarks"], [])

    def test_reject_invalid_input(self):
        for raw in ["000012", "202500", "999912", [], ["202501", None], "[bad", ""]:
            with self.subTest(raw=raw), self.assertRaises(FleetError):
                normalize("车队", raw)
