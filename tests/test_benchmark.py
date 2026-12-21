import json
import unittest

from fleet_agent.benchmark import compare_network, render_network, snapshot
from fleet_agent.demo import DemoSource
from fleet_agent.source import FleetError
from fleet_agent.summary import summarize


MONTHS = ["202509", "202510", "202511"]


def rows():
    source = DemoSource()
    source.page_size = 30
    return source.fetch("测试车队", MONTHS, 1)["rows"]


def fixture(records):
    n = len(records)
    return summarize(dict(teamName="测试车队", rows=records, monthList=MONTHS,
                          expectedCount=n, actualCount=n, totalRecords=n, complete=True), "D01")


def report(data):
    return render_network(data, "测试|车队", local=True, demo=True)


class BenchmarkTests(unittest.TestCase):
    def test_selected_month_metric_and_privacy(self):
        summary = fixture(rows())
        summary["groups"][0]["network"]["unknown"] = "PRIVATE"
        cache = snapshot(summary)
        data = compare_network(cache, ["202510"], "dailyKm")
        self.assertEqual(data["monthList"], ["202510"])
        self.assertEqual([g["metrics"] for g in data["groups"]], [
            {"dailyKm": {"fleet": 181, "validN": 3, "network": 202, "gap": -21}},
            {"dailyKm": {"fleet": 184, "validN": 3, "network": 202, "gap": -18}}])
        text = report(data)
        self.assertIn(r"测试\|车队", text)
        self.assertIn("牵引 · 燃油", text)
        self.assertIn("低于全网 21 公里", text)
        self.assertNotIn("低运营占比", text)
        self.assertNotIn("2025-09", text)
        self.assertEqual(len(compare_network(cache, MONTHS)["groups"]), 6)
        for value in ("demo", "D01", "测试车队", "teamId", "dealer", "PRIVATE"):
            self.assertNotIn(value, json.dumps([cache, data], ensure_ascii=False))

    def test_metric_specific_missing_sample_and_zero_baseline(self):
        part = rows()[:3]
        for row in part:
            row.update(avgMileage1d=0, lowOperationRatioPct=10)
        part[0]["vehicleAvgMileage1d"] = None
        data = compare_network(snapshot(fixture(part)), ["202509"])
        metrics = data["groups"][0]["metrics"]
        self.assertEqual(metrics["dailyKm"], {"fleet": 201.5, "validN": 2, "network": 0, "gap": 201.5})
        self.assertEqual(metrics["days"]["validN"], 3)
        self.assertIsNone(metrics["energy1m"]["gap"])
        self.assertEqual(metrics["lowPct"]["gap"], 5)
        self.assertIsNone(metrics["lowPct"]["validN"])
        self.assertIn("缺少全网基准", report(data))
        self.assertIn("高于全网 5 个百分点", report(data))

    def test_conflict_and_ambiguous_low_rate(self):
        part = rows()[:3]
        part[1].update(avgMileage1d=222, teamId="another-team")
        for row in part:
            row.update(lowOperationRatioPct=15)
        data = compare_network(snapshot(fixture(part)), ["202509"])
        metrics = data["groups"][0]["metrics"]
        self.assertIsNone(metrics["dailyKm"]["gap"])
        self.assertIn("全网基准冲突", report(data))
        self.assertIsNone(metrics["lowPct"]["fleet"])
        self.assertIsNone(metrics["lowPct"]["gap"])

    def test_report_names_both_tied_vehicle_types(self):
        part = rows()[:6]
        for row in part:
            row["avgMileage1d"] = row["teamAvgMileage1d"] + 9
        data = compare_network(snapshot(fixture(part)), ["202509"], "dailyKm")
        findings = report(data).split("按同月")[0]
        for token in ("牵引", "载货", "低于全网 9 公里", "并列"):
            self.assertIn(token, findings)

    def test_energy_is_ranked_by_fuel_only(self):
        part = rows()[:6]
        for i, row in enumerate(part):
            row.update(energyType="燃油" if i < 3 else "纯电", energy100km1m=25 if i < 3 else 24)
        data = compare_network(snapshot(fixture(part)), ["202509"], "energy1m")
        text = report(data)
        self.assertIn("牵引 · 燃油", text)
        self.assertIn("载货 · 纯电", text)
        self.assertIn("高于全网 1.1", text)
        self.assertIn("高于全网 2.4", text)

    def test_empty_month_and_invalid_requests(self):
        cache = snapshot(fixture([]))
        self.assertIn("未查到匹配记录", report(compare_network(cache, ["202510"])))
        for months, metric, code in [(["202501"], "all", "MONTH_NOT_CACHED"),
                                     ([], "days", "MONTH_NOT_CACHED"),
                                     (MONTHS, "teamId", "INVALID_METRIC")]:
            with self.assertRaises(FleetError) as exc:
                compare_network(cache, months, metric)
            self.assertEqual(exc.exception.code, code)
        invalid = fixture(rows())
        invalid["complete"] = False
        with self.assertRaises(FleetError):
            snapshot(invalid)
