"""用合成车辆数据同时驱动 Skill 和两类分析，核对综合报告。"""
import unittest

from fleet_agent.benchmark import compare_network, snapshot
from fleet_agent.diagnosis import render_diagnosis
from fleet_agent.report import compact
from fleet_agent.skill_analysis import analyze
from fleet_agent.source import FleetError
from fleet_agent.summary import summarize


MONTHS = ["202509", "202510", "202511"]


def row(mt, vin="VIN_PRIVATE", **fields):
    data = dict(mt=mt, vin=vin, teamName="华东|车队", teamId="ID_PRIVATE",
                carType="牵引", energyType="燃油", vehicleAvgMileage1d=181,
                vehicleOperationDayCnt1m=9, vehicleEnergy100km1m=24,
                avgMileage1d=202, operationDayAvg1m=12, energy100km1m=23,
                lowOperationRatioPct=10, teamAvgMileage1d=150,
                teamOperationDayAvg1m=11, teamEnergy100km1m=22, teamLowOperationRatioPct=15)
    return {**data, **fields}


def inputs(rows, months=MONTHS):
    count = len(rows)
    payload = dict(teamName="华东|车队", monthList=months, rows=rows, complete=True,
                   totalRecords=count, expectedCount=count, actualCount=count)
    analysis, _ = analyze(payload, payload["teamName"], months)
    summary = summarize(payload)
    return analysis, compact(summary), compare_network(snapshot(summary), months)


class DiagnosisTests(unittest.TestCase):
    def test_mileage_change_against_same_segment_and_period(self):
        rows = [row("202509", vehicleAvgMileage1d=208, avgMileage1d=217),
                row("202511", vehicleAvgMileage1d=220, avgMileage1d=229)]
        report, _ = render_diagnosis(*inputs(rows, MONTHS[::2]), local=True, demo=True)
        self.assertIn("车队样本日均里程增加 12 公里，全网同期增加 12 公里", report)
        self.assertIn("首末月均低于全网 9 公里", report)
        rows[-1]["avgMileage1d"] = 219
        report, _ = render_diagnosis(*inputs(rows), local=True, demo=True)
        self.assertIn("由低于全网 9 公里变为高于全网 1 公里", report)
        rows[-1]["carType"] = "载货"
        report, _ = render_diagnosis(*inputs(rows), local=True, demo=True)
        self.assertNotIn("全网同期", report)

    def test_official_and_observed_values_remain_distinct(self):
        rows = [row("202509"), row("202509", "SECOND"), row("202510", teamAvgMileage1d=0),
                row("202511", teamAvgMileage1d=210, teamLowOperationRatioPct=5)]
        report, actions = render_diagnosis(*inputs(rows), local=True, demo=True)
        self.assertIn(r"华东\|车队", report)
        self.assertIn("4 条车辆月记录", report)
        self.assertIn("涉及 2 台车", report)
        self.assertIn("3 / 3 | 120 | 150 | 210 | +60", report)
        self.assertIn("15% | 5% | -10 个百分点", report)
        self.assertIn("181 / 202 / -21", report)
        self.assertIn("低于全网 21 公里", report)
        self.assertIn("2025-09 2 台", report)
        for word in ("线路", "派车", "运单"):
            self.assertTrue(any(word in action for action in actions))
        for word in ("VIN_PRIVATE", "ID_PRIVATE", "SECOND", "teamAvgMileage1d"):
            self.assertNotIn(word, report + str(actions))

    def test_missing_final_month_and_conflicts(self):
        rows = [row("202509"), row("202509", "OTHER", teamAvgMileage1d=120, avgMileage1d=199),
                row("202510", avgMileage1d=None)]
        report, _ = render_diagnosis(*inputs(rows), local=False, demo=True)
        self.assertIn("1 / 3 | 150 | — | — | —", report)
        self.assertIn("同组同月数值冲突", report)
        self.assertIn("全网基准冲突", report)
        self.assertIn("缺少全网基准", report)
        self.assertIn("2025-11 未查到匹配记录", report)
        self.assertNotIn("低于全网 21 公里", report)

    def test_different_ids_and_skipped_months(self):
        rows = [row("202509"), row("202509", "OTHER", teamId="OTHER_ID", teamAvgMileage1d=80),
                row("202511", teamAvgMileage1d=200)]
        report, _ = render_diagnosis(*inputs(rows, MONTHS[::2]), local=True, demo=True)
        self.assertIn("分组01", report)
        self.assertIn("分组02", report)
        self.assertIn("按有值月份比较", report)
        self.assertIn("2 / 2 | 175 | 150 | 200 | +50", report)
        self.assertIn("1 / 2 | 80 | 80 | — | —", report)
        self.assertNotIn("环比", report)
        self.assertNotIn("2025-10", report)

    def test_empty_and_mismatched_period(self):
        analysis, monthly, network = inputs([])
        report, actions = render_diagnosis(analysis, monthly, network, local=True, demo=True)
        self.assertIn("未查到匹配记录", report)
        self.assertFalse(actions)
        with self.assertRaises(FleetError):
            render_diagnosis(analysis, monthly, dict(network, monthList=["202509"]), local=True, demo=True)

    def test_unknown_days_and_different_segments(self):
        analysis, monthly, network = inputs([row("202509", vehicleOperationDayCnt1m=None)], MONTHS[:1])
        report, _ = render_diagnosis(analysis, monthly, network, local=True, demo=True)
        self.assertIn("1 条车辆月记录缺少运营天数", report)
        self.assertNotIn("运营不足 10 天的有", report)
        network["groups"][0]["carType"] = "其他"
        with self.assertRaises(FleetError):
            render_diagnosis(analysis, monthly, network, local=True, demo=True)
