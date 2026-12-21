import json
import unittest
from datetime import date

from fleet_agent.local_model import respond
from fleet_agent.local_parse import parse

TODAY = date(2026, 12, 18)
TEAM = "联调测试一车队"


class LocalParseTests(unittest.TestCase):
    def check(self, messages, *months, team=TEAM):
        self.assertEqual(parse(messages, TODAY), ({"team_name": team, "monthList": list(months)}, ""))

    def test_date_range(self):
        for prompt in [
            "帮我分析联调测试一车队2026年9月至11月的运营情况，生成分析报告",
            "联调测试一车队 26年九月至十一月的运营情况怎么样",
            "我想看看联调测试一车队最近三个月的运营情况",
            "联调测试一车队今年9到11月",
            "联调测试一车队最近三个月",
            "联调测试一车队 202609-202611",
            "帮我出一份联调测试一车队2026年的9月份至11月份的报告",
            "查询联调测试一车队 2026-09 至 2026-11",
        ]:
            with self.subTest(prompt=prompt):
                self.check([prompt], "202609", "202610", "202611")

    def test_separate_months_and_followup(self):
        self.check(["查询联调测试一车队 202611,202609,202609"], "202609", "202611")
        self.check([TEAM, "再查2026年9月和11月"], "202609", "202611")
        self.check(["2026年9月和11月", TEAM], "202609", "202611")
        self.check([TEAM + "2026年9月", "再查11月"], "202611")
        self.check([TEAM + "9月到11月", "2026年"], "202609", "202610", "202611")
        self.check([TEAM + "2026年9月", "改成联调测试二车队"], "202609", team="联调测试二车队")

    def test_exact_team(self):
        self.check(["分析“西南 A-02 / 物流”上个月"], "202611", team="西南 A-02 / 物流")
        self.check(["帮我查一下联调测试一车队 2026 年 10 月"], "202610")

    def test_new_year(self):
        self.check(["请查询联调测试一车队2025年12月至2026年2月"], "202512", "202601", "202602")
        self.assertEqual(parse([TEAM + "近3个月"], date(2026, 2, 1))[0]["monthList"],
                         ["202511", "202512", "202601"])

    def test_relative_and_absolute_comparisons(self):
        self.check([TEAM + "2026年1月比上月怎么样"], "202512", "202601")
        self.check([TEAM + "2026年9月跟去年同期比"], "202509", "202609")
        self.check([TEAM + "9月与上个月相比", "2026年"], "202608", "202609")
        self.check([TEAM + "2026年9月和11月", "去年同期呢"], "202509", "202511")
        self.check([TEAM + "2026年9月和11月", "较去年同期变化呢"],
                   "202509", "202511", "202609", "202611")
        self.check([TEAM + "2026年1月里程环比增长率"], "202601")
        self.check([TEAM + "2026年9月", "再看看上月的运营情况"], "202611")
        self.check([TEAM + "上个月跟去年同期比"], "202511", "202611")
        self.check([TEAM + "2026年9月", "再查10月和11月一起比较"], "202610", "202611")
        self.check([TEAM + "2026年9月", "加上去年同期"], "202509", "202609")

    def test_relative_months_need_clear_baseline(self):
        for prompt in ("跟上月比", "去年同期呢"):
            args, question = parse([TEAM + prompt], TODAY)
            self.assertIsNone(args)
            self.assertIn("基准月份", question)
        for prompt in ["本月比上月", "这个月与去年同期比", "近13个月跟去年同期比"]:
            args, question = parse([TEAM + "2026年9月", prompt], TODAY)
            self.assertIsNone(args)
            self.assertTrue(question)

    def test_ask_instead_of_guess(self):
        for messages in [
            [], [""], [TEAM], ["查车队202609"], [TEAM + "9月到11月"], [TEAM + "202612"],
            [TEAM + "202613"], [TEAM + "202600"], [TEAM + "本月"], [TEAM + "今年12月"],
            [TEAM + "2026年11月至9月"], [TEAM + "2020年1月至2026年9月"],
            [TEAM + "202609", "你好"], [TEAM + "和联调测试二车队202611"],
        ]:
            with self.subTest(messages=messages):
                args, reply = parse(messages, TODAY)
                self.assertIsNone(args)
                self.assertTrue(reply)


class LocalToolTests(unittest.TestCase):
    def setUp(self):
        self.body = {"messages": [], "tools": [{"type": "function", "function": {"name": name}}
                                              for name in ("fleet_monthly_comparison", "fleet_network_benchmark",
                                                           "fleet_diagnosis")]}

    def ask(self, text):
        messages = self.body["messages"]
        messages.append({"role": "user", "content": text})
        response = respond(self.body, TODAY)
        messages.append(response)
        if "tool_calls" not in response:
            return response["content"]
        call, = response["tool_calls"]
        func = call["function"]
        result = '{"monthList": [], "metric": "all"}' if "benchmark" in func["name"] else '{"processedRecords": 18}'
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        messages.append(respond(self.body, TODAY))
        return func["name"], json.loads(func["arguments"])

    def test_route_and_inherit(self):
        monthly, network = "fleet_monthly_comparison", "fleet_network_benchmark"
        args = {"team_name": TEAM, "monthList": ["202609", "202610", "202611"]}
        self.assertEqual(self.ask(f"分析{TEAM}2026年9月至11月"), (monthly, args))
        self.assertEqual(self.ask("跟全网平均水平相比怎么样？"), (network, dict(args, metric="all")))
        args["monthList"] = ["202610"]
        self.assertEqual(self.ask("10月哪类车日均里程落后最多？"), (network, dict(args, metric="dailyKm")))
        self.assertEqual(self.ask("这支车队的能耗呢？"), (network, dict(args, metric="energy1m")))
        args["team_name"] = "示例二车队"
        self.assertEqual(self.ask("换成示例二车队"), (network, dict(args, metric="energy1m")))
        self.assertEqual(self.ask("低运营占比呢"), (network, dict(args, metric="lowPct")))
        self.assertEqual(self.ask("重新生成这支车队的普通月报"), (monthly, args))
        self.assertEqual(self.ask("取消全网对标，回到普通月报"), (monthly, args))

    def test_pending_network_intent_and_no_guesses(self):
        self.assertIn("车队", self.ask("跟全网对标一下这支车队的运营天数"))
        self.assertIn("年月", self.ask(TEAM))
        self.assertEqual(self.ask("2026年9月"), ("fleet_network_benchmark", {
            "team_name": TEAM, "monthList": ["202609"], "metric": "days"
        }))
        self.assertIn("请", self.ask("你好"))

    def test_first_turn_network(self):
        self.assertEqual(self.ask(f"全网对标{TEAM}2026年9月的日均里程"), (
            "fleet_network_benchmark", {"team_name": TEAM, "monthList": ["202609"], "metric": "dailyKm"}
        ))

    def test_add_replace_and_clarify_previous(self):
        self.assertEqual(self.ask(f"查询{TEAM}2026年9月")[1]["monthList"], ["202609"])
        self.assertEqual(self.ask("加上10月一起比")[1]["monthList"], ["202609", "202610"])
        self.assertIn("基准月份", self.ask("跟上月比呢"))
        self.assertEqual(self.ask("9月")[1]["monthList"], ["202608", "202609"])
        self.assertEqual(self.ask("再看11月")[1]["monthList"], ["202611"])
        self.assertEqual(self.ask("环比呢")[1]["monthList"], ["202611"])
        self.assertEqual(self.ask("跟上月比呢")[1]["monthList"], ["202610", "202611"])
        self.assertEqual(self.ask("去年同期呢")[1]["monthList"], ["202510", "202511"])

    def test_web_chat_flow(self):
        months = ["202609", "202610", "202611"]
        self.body["messages"].append({"role": "system", "content": "原始查询范围 " + ",".join(months) + "。"})
        args = {"team_name": TEAM, "monthList": months}
        self.assertEqual(self.ask(f"分析{TEAM}2026年9月至11月的运营情况"), ("fleet_monthly_comparison", args))
        self.assertEqual(self.ask("和全网对标"), ("fleet_network_benchmark", dict(args, metric="all")))
        self.assertEqual(self.ask("生成综合诊断报告和Excel"), ("fleet_diagnosis", args))
        self.assertEqual(self.ask("只看10月"), ("fleet_diagnosis", dict(args, monthList=["202610"])))
        self.assertEqual(self.ask("对整个查询期间做综合诊断"), ("fleet_diagnosis", args))
