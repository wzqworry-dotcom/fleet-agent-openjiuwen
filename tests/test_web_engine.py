"""真实 ReActAgent 与本机模拟端点，验证 Web 会话隔离及报告输出。"""
import asyncio
import logging
import unittest
from io import BytesIO
from threading import get_ident
from unittest.mock import patch
from zipfile import ZipFile

logging.disable(logging.INFO)
from fleet_agent.demo import DemoSource
from fleet_agent.source import FleetError
from fleet_agent.web_engine import Engine


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.source = DemoSource()
        self.events = []
        self.engine = await self.enterAsyncContext(Engine(self.source, local=True, demo=True))

    def trace(self, event, data):
        self.events.append((event, data, get_ident()))

    async def test_monthly_network_diagnosis(self):
        first = await self.engine.ask("a", "分析示例一车队2025年9月至11月的运营情况", self.trace)
        self.assertEqual(first["tool"], "fleet_monthly_comparison")
        self.assertEqual(first["team"], "示例一车队")
        self.assertEqual((first["records"], first["vehicles"]), (18, 6))
        self.assertEqual(len(first["chart"]), 6)
        self.assertEqual(first["chart"][0], dict(month="202509", car="牵引", energy="燃油",
                                                    dailyKm=201, network=202))
        self.assertIsNone(first["excel"])
        self.assertEqual([k for k, _, _ in self.events].count("page"), 4)
        self.events.clear()
        with patch.object(self.source, "fetch", side_effect=AssertionError("应复用已核验数据")):
            second = await self.engine.ask("a", "10月日均里程和全网比呢？", self.trace)
            self.assertEqual(second["tool"], "fleet_network_benchmark")
            self.assertEqual(second["months"], ["202510"])
            self.assertEqual((second["records"], second["vehicles"]), (6, 6))
            self.assertEqual([g["month"] for g in second["chart"]], ["202510"] * 2)
            third = await self.engine.ask("a", "对整个查询期间做综合诊断，导出Excel", self.trace)
        self.assertEqual(third["tool"], "fleet_diagnosis")
        self.assertEqual(third["months"], first["months"])
        self.assertIn("18 条车辆月记录", third["answer"])
        self.assertEqual([d["status"] for k, d, _ in self.events if k == "cache"], ["hit", "hit"])
        self.assertEqual([d["status"] for k, d, _ in self.events if k == "excel"], ["building", "ready"])
        self.assertEqual({t for _, _, t in self.events}, {get_ident()})
        with ZipFile(BytesIO(third.pop("excel"))) as file:
            self.assertIsNone(file.testzip())
            self.assertIn("08-诊断建议", file.read("xl/workbook.xml").decode())
            xml = file.read("xl/sharedStrings.xml").decode()
        for secret in ["demo-", "D01", "teamId", "dealerCode"]:
            self.assertNotIn(secret, repr((first, second, third, self.events)) + xml)

    async def test_interleaved_sessions_and_forget(self):
        ask = self.engine.ask
        a, b = await asyncio.gather(ask("a", "诊断示例一车队，不保存", self.trace),
                                    ask("b", "分析示例二车队2025年9月", self.trace))
        self.assertIn("年月", a["answer"])
        self.assertIsNone(a["tool"])
        self.assertEqual(b["team"], "示例二车队")
        a = await ask("a", "2025年10月和11月", self.trace)
        self.assertEqual((a["team"], a["tool"]), ("示例一车队", "fleet_diagnosis"))
        self.assertEqual(a["months"], ["202510", "202511"])
        self.assertIsNone(a["excel"])
        await self.engine.forget("a")
        await self.engine.forget("a")
        cleared = await ask("a", "跟全网比呢？", self.trace)
        self.assertIn("车队", cleared["answer"])
        self.assertEqual(cleared, dict(answer=cleared["answer"], tool=None, team="", months=[],
                                      records=None, vehicles=None, chart=[], excel=None))
        b = await ask("b", "跟全网比呢？", self.trace)
        self.assertEqual((b["team"], b["months"]), ("示例二车队", ["202509"]))

    async def test_empty_failure_and_export_error(self):
        ask = self.engine.ask
        with patch("fleet_agent.web_engine.create_report", side_effect=ValueError("internal")):
            failed = await ask("a", "诊断示例一车队2025年9月", self.trace)
            self.assertIsNone(failed["excel"])
            self.assertIn("Excel 生成失败", failed["answer"])
            self.assertNotIn("internal", failed["answer"])
        empty = await ask("a", "2025年1月呢", self.trace)
        self.assertEqual((empty["records"], empty["vehicles"], empty["chart"], empty["excel"]),
                         (0, 0, [], None))
        self.assertIn("未查到匹配记录", empty["answer"])
        with patch.object(self.source, "fetch", side_effect=FleetError("TIMEOUT", "服务超时")):
            with self.assertRaises(FleetError) as exc:
                await ask("a", "换成示例二车队", self.trace)
            self.assertEqual(exc.exception.code, "TIMEOUT")
        retry = await ask("a", "跟全网比呢？", self.trace)
        self.assertIsNone(retry["tool"])
        self.assertIn("车队", retry["answer"])
