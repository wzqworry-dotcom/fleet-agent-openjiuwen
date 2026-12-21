"""Web 子进程全链路测试，仅使用本机规则和合成数据。"""
import asyncio
import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from fleet_agent.source import FleetError
from fleet_agent.web_worker import Worker


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_lazy_start_and_mode_allowlist(self):
        with self.assertRaises(FleetError) as exc:
            Worker("demo --other")
        self.assertEqual(exc.exception.code, "INVALID_MODE")
        w = Worker("demo")
        await w.forget("a")
        await w.close()
        self.assertIsNone(w._process)

    async def test_progress_context_and_excel(self):
        w = Worker("demo")
        self.addAsyncCleanup(w.close)
        events = []

        def trace(name, details):
            events.append((name, details))

        first = await w.ask("a", "分析示例一车队2025年9月至11月的运营情况", trace)
        self.assertEqual((first["tool"], first["records"]), ("fleet_monthly_comparison", 18))
        proc = w._process
        self.assertEqual([k for k, _ in events].count("page"), 4)
        with self.assertRaises(FleetError) as exc:
            await w.ask("b", " ", trace)
        self.assertEqual(exc.exception.code, "EMPTY_QUESTION")
        second, blank = await asyncio.gather(w.ask("a", "10月和全网比呢？", trace),
                                             w.ask("b", "10月和全网比呢？", trace))
        self.assertEqual(second["months"], ["202510"])
        self.assertIsNone(blank["tool"])
        third = await w.ask("a", "对整个查询期间做综合诊断，\n导出Excel", trace)
        self.assertIs(w._process, proc)
        self.assertEqual(third["months"], first["months"])
        self.assertEqual([d["name"] for e, d in events if e == "tool"],
                         ["fleet_monthly_comparison", "fleet_network_benchmark", "fleet_diagnosis"])
        self.assertNotIn("demo-", repr(events))
        with ZipFile(BytesIO(third["excel"])) as f:
            self.assertIsNone(f.testzip())
            self.assertIn("07-全网对标", f.read("xl/workbook.xml").decode())
        await w.forget("a")
        cleared = await w.ask("a", "跟全网比呢？", trace)
        self.assertIsNone(cleared["tool"])
        await w.close()
        self.assertEqual(proc.returncode, 0)
        self.assertIsNone(w._process)

    async def test_timeout_and_unexpected_exit(self):
        w = Worker("demo")
        self.addAsyncCleanup(w.close)

        async def delayed():
            await asyncio.sleep(10)

        with patch("fleet_agent.web_worker._TIMEOUT", 0.05), patch.object(w, "_start", delayed):
            with self.assertRaises(FleetError) as exc:
                await w.ask("a", "敏感提问", None)
        self.assertEqual(exc.exception.code, "WORKER_TIMEOUT")
        with patch.object(w, "_start", side_effect=OSError("敏感异常")):
            with self.assertRaises(FleetError) as exc:
                await w.ask("b", "敏感提问", None)
        self.assertEqual(exc.exception.code, "WORKER_FAILED")
        self.assertNotIn("敏感", str(exc.exception))
        self.assertIsNone(w._process)
