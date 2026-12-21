import contextlib
import io
import logging
import tempfile
import unittest
from pathlib import Path

logging.disable(logging.INFO)
from fleet_agent.__main__ import save_reports
from fleet_agent.benchmark import compare_network, snapshot
from fleet_agent.fleet_skill import SkillData
from fleet_agent.source import FleetError
from fleet_agent.summary import summarize


class SkillDataTests(unittest.TestCase):
    def setUp(self):
        self.months = ["202501", "202502", "202503"]
        rows = []
        for mt, vins, km in zip(self.months, ["ab", "c", "ad"], [20, 0, 20]):
            for vin in vins:
                rows.append(dict(mt=mt, vin=vin, teamId="SECRET_ID", carType="牵引", energyType="燃油",
                                 vehicleAvgMileage1d=21, vehicleOperationDayCnt1m=9,
                                 teamAvgMileage1d=km, teamLowOperationRatioPct=10, avgMileage1d=22,
                                 teamOperationDayAvg1m="无效", teamMileageMomPct=1))
        rows[0]["teamLowOperationRatioPct"] = None
        self.summary = summarize(dict(teamName="测试车队", monthList=self.months, rows=rows, complete=True,
                                      expectedCount=5, actualCount=5, totalRecords=5))
        self.data = SkillData.capture(self.summary, rows)

    def test_official_metrics_and_unique_coverage(self):
        s, m = self.data.select(self.months)
        self.assertEqual(m["distinctVins"], 4)
        self.assertNotIn("SECRET_ID", repr(self.data))
        stats = s["groups"][0]["stats"]
        self.assertAlmostEqual(stats["teamAvgMileage1d"]["monthlyArithmeticMean"], 40 / 3)
        self.assertEqual(stats["teamAvgMileage1d"]["maxMonths"], ["202501", "202503"])
        self.assertNotIn("monthlyArithmeticMean", stats["teamMileageMomPct"])
        self.assertEqual(stats["teamOperationDayAvg1m"]["validMonths"], 0)
        self.assertEqual(stats["teamLowOperationRatioPct"]["validMonths"], 3)
        self.assertIn("PARTIAL_NULL", {q["code"] for q in s["qualityIssues"]})
        part, m = self.data.select(self.months[::2])
        self.assertEqual(m["distinctVins"], 3)
        self.assertEqual(part["totalRecords"], 4)
        self.assertEqual(part["groups"][0]["stats"]["teamAvgMileage1d"]["monthlyArithmeticMean"], 20)
        self.assertTrue(all(q["mt"] != "202502" for q in part["qualityIssues"]))

    def test_excel_and_markdown_are_not_overwritten(self):
        network = compare_network(snapshot(self.summary), self.months)
        book = (self.data.official, network, ["测试"])
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stderr(io.StringIO()):
            target = Path(folder, "report.md")
            save_reports("测试", book, target)
            self.assertEqual(target.read_text(encoding="utf-8"), "测试")
            excel = target.with_suffix(".xlsx")
            self.assertTrue(excel.read_bytes().startswith(b"PK"))
            with self.assertRaises(FleetError):
                save_reports("不应覆盖", book, target)
            self.assertEqual(target.read_text(encoding="utf-8"), "测试")
