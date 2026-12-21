"""本地协议测试。实际使用 SDK 的模型适配器和 ReActAgent，不连接外部服务。"""
import json
import logging
import os
import unittest
from unittest.mock import patch

logging.disable(logging.INFO)
from fleet_agent.agent import conversation, credentials
from fleet_agent.demo import DemoSource
from fleet_agent.local_model import respond
from fleet_agent.source import FleetError


class DialogueTests(unittest.IsolatedAsyncioTestCase):
    def test_no_key(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}), patch("fleet_agent.agent.dotenv_values", return_value={}):
            with self.assertRaises(FleetError) as exc:
                credentials()
            self.assertEqual(exc.exception.code, "NO_DEEPSEEK_KEY")

    async def test_react_registers_native_workflow_and_uses_tool_result(self):
        events, requests = [], []

        def capture(body, today):
            requests.append(body)
            return respond(body, today)

        def trace(event, detail):
            events.append((event, detail))

        with patch("fleet_agent.local_model.respond", side_effect=capture), \
                patch("fleet_agent.agent.credentials", side_effect=AssertionError("local must not read a real key")):
            async with conversation(DemoSource(), local=True, demo=True, trace=trace) as dialog:
                first = await dialog.ask("帮我分析演示一车队的运营情况")
                self.assertIn("年月", first)
                self.assertIsNone(dialog.summary)
                self.assertNotIn("page", [k for k, _ in events])
                report = await dialog.ask("2025年9月至11月，生成分析报告")
                self.assertIn("演示一车队", report)
                self.assertIn("18 条车辆月记录", report)
                self.assertIn("日均里程先降后升", report)
                self.assertEqual(dialog.summary["monthList"], ["202509", "202510", "202511"])
                self.assertEqual([d["received"] for k, d in events if k == "page"], [5, 5, 5, 3])
                self.assertEqual([x["messages"][-1]["role"] for x in requests], ["user", "user", "tool"])
                self.assertEqual(requests[0]["thinking"]["type"], "disabled")
                self.assertEqual(requests[0]["model"], "deepseek-flash")
                tools = [t["function"] for t in requests[0]["tools"]]
                self.assertCountEqual([t["name"] for t in tools],
                                      ["fleet_monthly_comparison", "fleet_network_benchmark", "fleet_diagnosis"])
                system = requests[0]["messages"][0]["content"]
                self.assertIn("同组同月只计一次", system)
                self.assertNotIn("SKILL.md", system)
                self.assertNotIn("read_file", system)
                for tool in tools:
                    self.assertEqual(set(tool["parameters"]["required"]), {"team_name", "monthList"})
                result = requests[-1]["messages"][-1]["content"]
                self.assertIn("processedRecords", result)
                self.assertIn("dailyKm", result)
                for field in ("teamId", "teamName", "demo-", "dealerCode", "演示一车队"):
                    self.assertNotIn(field, result)

                followup = await dialog.ask("再查9月和11月")
                self.assertIn("12 条车辆月记录", followup)
                self.assertNotIn("2025-10", followup)
                self.assertEqual(dialog.summary["teamName"], "演示一车队")
                self.assertEqual(sum(k == "workflow" for k, _ in events), 2)
                empty = await dialog.ask("改查2025年1月和2月")
                self.assertIn("未查到匹配记录", empty)
                self.assertNotIn("运营变化", empty)

                with patch.object(dialog.source, "fetch", side_effect=FleetError("TIMEOUT", "服务超时")):
                    with self.assertRaises(FleetError) as exc:
                        await dialog.ask("再查2025年10月至11月")
                    self.assertEqual(exc.exception.code, "TIMEOUT")
                    self.assertIsNone(dialog.summary)
                self.assertNotIn("demo-", json.dumps(events))

    async def test_followup_selects_benchmark_reuses_snapshot_and_resets(self):
        events, requests = [], []

        def capture(body, today):
            requests.append(body)
            return respond(body, today)

        def details(kind):
            return [d for event, d in events if event == kind]

        with patch("fleet_agent.local_model.respond", side_effect=capture):
            async with conversation(DemoSource(), local=True, demo=True,
                                    trace=lambda k, v: events.append((k, v))) as dialog:
                await dialog.ask("查示例一车队2025年9月至11月的运营情况")
                self.assertEqual(len(details("page")), 4)
                with patch.object(dialog.source, "fetch", side_effect=AssertionError("不应重复查询")):
                    report = await dialog.ask("跟全网平均水平相比怎么样？")
                    prior = [m["content"] for m in requests[-2]["messages"] if m["role"] == "tool"]
                    self.assertEqual(prior, ["上轮已完成，指标保存在本地。"])
                    self.assertIn("车队与全网运营对标", report)
                    self.assertEqual(len(dialog.benchmark["groups"]), 6)
                    report = await dialog.ask("10月哪类车日均里程落后最多？")
                    self.assertIn("低于全网 21 公里", report)
                    self.assertNotIn("2025-09", report)
                    result = requests[-1]["messages"][-1]
                    self.assertEqual(result["role"], "tool")
                    self.assertIn("dailyKm", result["content"])
                    self.assertNotIn("202509", result["content"])
                    self.assertNotIn("processedRecords", json.dumps(requests[-1]["messages"]))
                    for forbidden in ("示例一车队", "teamId", "dealerCode", "demo-", "teamName", "D01"):
                        self.assertNotIn(forbidden, result["content"])
                    report = await dialog.ask("能耗呢？")
                    self.assertIn("百公里能耗缺少全网基准", report)
                    self.assertEqual(dialog.last.months, ["202510"])
                    self.assertIn("全网对标 dailyKm，选定月份 202510", requests[-1]["messages"][0]["content"])
                    await dialog.ask("再看9月和11月的里程")
                    self.assertEqual(dialog.last.months, ["202509", "202511"])
                self.assertEqual([d["name"] for d in details("tool")],
                                 ["fleet_monthly_comparison"] + ["fleet_network_benchmark"] * 4)
                self.assertEqual([d["status"] for d in details("cache")], ["hit"] * 4)
                self.assertEqual(len(details("workflow")), 1)
                self.assertNotIn("示例一车队", json.dumps(events, ensure_ascii=False))
                other = await dialog.ask("换成示例二车队")
                self.assertIn("示例二车队", other)
                self.assertEqual(details("cache")[-1]["status"], "miss")
                self.assertEqual(len(details("workflow")), 2)
                await dialog.ask("改查2025年10月的全网差距")
                self.assertEqual(len(details("workflow")), 3)
                self.assertEqual(dialog.last.team, "示例二车队")
                monthly = await dialog.ask("看普通月报")
                self.assertIn("车队运营分析报告", monthly)
                self.assertEqual(details("tool")[-1]["name"], "fleet_monthly_comparison")
                session = dialog.session_id
                await dialog.reset()
                self.assertIsNone(dialog.last)
                self.assertNotEqual(session, dialog.session_id)
                question = await dialog.ask("跟全网比呢？")
                self.assertIn("车队", question)
                self.assertIsNone(dialog.summary)
                self.assertNotIn("示例二车队", json.dumps(requests[-1], ensure_ascii=False))

    async def test_direct_benchmark_clarification_and_failure(self):
        events = []
        async with conversation(DemoSource(), local=True, demo=True,
                                trace=lambda k, v: events.append((k, v))) as dialog:
            question = await dialog.ask("对标示例一车队和全网的日均里程")
            self.assertIn("年月", question)
            self.assertEqual([d for k, d in events if k == "page"], [])
            report = await dialog.ask("2025年10月")
            self.assertIn("低于全网 21 公里", report)
            self.assertEqual([d["status"] for k, d in events if k == "cache"], ["miss"])
            self.assertEqual([d["name"] for k, d in events if k == "tool"], ["fleet_network_benchmark"])
            with patch.object(dialog.source, "fetch", side_effect=FleetError("TIMEOUT", "服务超时")):
                with self.assertRaises(FleetError) as exc:
                    await dialog.ask("换成示例二车队")
                self.assertEqual(exc.exception.code, "TIMEOUT")
                self.assertIsNone(dialog.last)
                self.assertIsNone(dialog.summary)
                self.assertIn("车队", await dialog.ask("全网对标呢？"))

    async def test_skill_on_verified_cache_and_subset(self):
        events, requests = [], []

        def capture(body, today):
            requests.append(body)
            return respond(body, today)

        with patch("fleet_agent.local_model.respond", side_effect=capture):
            async with conversation(DemoSource(), local=True, demo=True,
                                    trace=lambda k, v: events.append((k, v))) as dialog:
                self.assertTrue(dialog.skills.get("fleet-direct"))
                await dialog.ask("分析示例一车队2025年9月至11月的运营情况")
                await dialog.ask("10月日均里程跟全网比呢？")
                with patch.object(dialog.source, "fetch", side_effect=AssertionError("不应重复取数")):
                    report = await dialog.ask("结合刚才的结果做一次车队运营诊断，生成综合分析报告")
                    self.assertIn("2025-10", report)
                    self.assertNotIn("2025-09", report)
                    self.assertIn("低于全网 21 公里", report)
                    self.assertEqual(dialog.summary["processedRecords"], 6)
                    report = await dialog.ask("对整个查询期间做综合诊断，导出Excel")
                    self.assertIn("18 条车辆月记录", report)
                    self.assertIn("车队运营诊断与综合分析报告", report)
                    self.assertEqual(len(dialog.workbook[0]["groups"]), 2)
                    self.assertEqual(len(dialog.workbook[1]["groups"]), 6)
                    self.assertEqual(dialog.summary["distinctVins"], 6)
                self.assertEqual([v["name"] for k, v in events if k == "tool"],
                                 ["fleet_monthly_comparison", "fleet_network_benchmark",
                                  "fleet_diagnosis", "fleet_diagnosis"])
                self.assertEqual(sum(k == "workflow" for k, v in events), 1)
                receipt = requests[-1]["messages"][-1]
                self.assertEqual(receipt["role"], "tool")
                self.assertIn("fleet-direct", receipt["content"])
                for token in ("示例一车队", "demo-", "validMonths", "teamId", "network", "DEEPSEEK_API_KEY"):
                    self.assertNotIn(token, receipt["content"])
                self.assertNotIn("demo-", repr(dialog.last))
                self.assertNotIn("D01", repr(dialog.last))
                await dialog.ask("再看普通月报")
                self.assertIsNone(dialog.workbook)

    async def test_skill_direct_empty_and_failure(self):
        async with conversation(DemoSource(), local=True, demo=True, trace=lambda *_: None) as dialog:
            self.assertIn("年月", await dialog.ask("诊断一下示例一车队"))
            self.assertIsNone(dialog.workbook)
            report = await dialog.ask("2025年9月和11月")
            self.assertIn("运营诊断与综合分析报告", report)
            self.assertNotIn("2025-10", report)
            self.assertEqual(dialog.selected, "fleet_diagnosis")
            empty = await dialog.ask("2025年1月呢？")
            self.assertIn("未查到匹配记录", empty)
            self.assertIsNone(dialog.summary)
            self.assertIsNone(dialog.workbook)
            with patch.object(dialog.source, "fetch", side_effect=FleetError("TIMEOUT", "服务超时")):
                with self.assertRaises(FleetError):
                    await dialog.ask("换成示例二车队")
            self.assertIsNone(dialog.last)
            self.assertIsNone(dialog.workbook)
