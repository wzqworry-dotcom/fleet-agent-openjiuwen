"""手动运行的只读联调验收。普通 unittest discover 不触发接口请求。"""
import json
import subprocess
import sys
import unittest
from pathlib import Path


class DingTalkAcceptance(unittest.TestCase):
    def test_monthly_baseline(self):
        run = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "fleet_agent",
             "--team_name", "联调测试一车队", "--monthList", "202609,202610,202611",
             "--json", "--trace"],
            cwd=Path(__file__).resolve().parents[1], encoding="utf-8",
            capture_output=True, timeout=180,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-500:])
        output = json.loads(run.stdout)
        self.assertEqual(set(output), {"车辆运营汇总"})
        s = output["车辆运营汇总"]
        self.assertTrue(s["complete"])
        self.assertEqual((s["expectedRecords"], s["processedRecords"]), (120, 120))
        self.assertEqual((s["distinctVins"], s["groupCount"]), (40, 6))
        self.assertEqual([m["vinCount"] for m in s["monthly"]], [40, 40, 40])
        self.assertEqual([m["days10Plus"] for m in s["monthly"][::2]], [35, 37])
        self.assertNotIn('"vin":', run.stdout)
        self.assertNotIn('"rows":', run.stdout)
        groups = {(g["mt"], g["carType"]): g for g in s["groups"]}
        rates = {(b["mt"], b["carType"]): b["metrics"].get("lowPct") for b in s["teamBenchmarks"]}
        for month, car, km, days, energy, low in [
            ("202609", "牵引", 208, 18.1, 26.68, 10), ("202609", "载货", 209.8, 17.3, 26.73, 15),
            ("202610", "牵引", 180, 18.2, 26.98, 15), ("202610", "载货", 181.8, 17.0, 27.03, 5),
            ("202611", "牵引", 220, 17.9, 27.58, 5), ("202611", "载货", 221.8, 17.1, 27.63, 10)
        ]:
            with self.subTest(month=month, car=car):
                group = groups[month, car]
                self.assertEqual(group["vinCount"], 20)
                mean = group["sampleMean"]
                self.assertEqual((mean["dailyKm"], mean["days"], round(mean["energy1m"], 2)),
                                 (km, days, energy))
                self.assertEqual(rates[month, car], low)
        for line in run.stderr.splitlines():
            if line.startswith(("[normalize]", "[page]", "[reconcile]", "[aggregate]")):
                print(line)


if __name__ == "__main__":
    unittest.main()
