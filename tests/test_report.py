import json
import unittest

from fleet_agent.report import compact, render
from fleet_agent.source import FleetError
from fleet_agent.summary import summarize

MONTHS = ["202411", "202412", "202501"]


def fixture(months=None):
    months = MONTHS if months is None else months
    rows = [dict(mt=month, vin="VIN_PRIVATE", teamId="TEAM_PRIVATE", dealerCode="DEALER_PRIVATE",
                 carType="牵引", energyType="燃油", vehicleOperationDayCnt1m=10,
                 vehicleAvgMileage1d=km, vehicleEnergy100km1m=energy, teamLowOperationRatioPct=rate)
            for month, km, energy, rate in zip(MONTHS, (208, 180, 220), (26.676, 26.976, 27.576), (10, 15, 5))
            if month in months]
    count = len(rows)
    return summarize(dict(teamName="测试|车队", rows=rows, monthList=months,
                          expectedCount=count, actualCount=count, totalRecords=count, complete=True),
                     dealer_code="DEALER_PRIVATE")


class ReportTests(unittest.TestCase):
    def test_report_and_projection(self):
        summary = fixture()
        summary["notes"] = "https://server.invalid"
        payload = json.dumps(compact(summary), ensure_ascii=False)
        text = render(summary, local=True, demo=True)
        self.assertNotIn("测试", payload)
        for s in ("VIN_PRIVATE", "TEAM_PRIVATE", "DEALER_PRIVATE", "server.invalid"):
            self.assertNotIn(s, payload + text)
        for s in (r"测试\|车队", "本地规则联调", "合成示例", "日均里程先降后升", "百公里能耗连续上升",
                  "| 2024-12 | 牵引 | 燃油 | 1 | 180 | 10 | 26.98 | 15% |", "线路", "运单量"):
            self.assertIn(s, text)

    def test_missing_month_or_nonconsecutive_selection(self):
        for months in (["202411", "202501"], ["202411", "202412", "202501", "202502"]):
            text = render(fixture(months), local=False, demo=False)
            self.assertIn("按有值月份比较", text)
            self.assertNotIn("连续", text)
            self.assertNotIn("环比", text)
            self.assertIn("DeepSeek", text)
            self.assertIn("业务查询接口", text)
        self.assertIn("2025-02 未查到匹配记录", text)

    def test_empty_and_incomplete(self):
        summary = fixture(["202401"])
        self.assertIn("无法判断运营状态", render(summary, local=True, demo=False))
        summary["expectedRecords"] = 2
        with self.assertRaises(FleetError):
            render(summary, local=True, demo=False)

    def test_conflicting_rate_or_ambiguous_group_is_not_disclosed(self):
        summary = fixture()
        summary["groups"][0]["teamIdCount"] = 2
        summary["groups"][1]["unmappedVins"] = 1
        summary["teamBenchmarks"][2]["metrics"]["conflicts"] = "days,lowPct"
        self.assertEqual([g["lowPct"] for g in compact(summary)["groups"]], [None] * 3)

    def test_single_month_suggestion_and_sanitization(self):
        summary = fixture(["202411"])
        text = render(summary, local=False, demo=False, advice="关注<异常>车辆。")
        self.assertIn("关注&lt;异常&gt;车辆。", text)
        self.assertNotIn("运营变化", text)
        text = render(summary, local=False, demo=False, advice="额外记录999条。")
        self.assertNotIn("999", text)
