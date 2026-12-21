"""钉钉车队单月及多月查询 → openJiuwen 独立工作流。一次调用一个会话。"""
import asyncio
import json
import re
from datetime import datetime, timedelta, timezone

from openjiuwen.core.workflow import (
    BranchRouter, End, Start, Workflow, WorkflowCard, WorkflowComponent,
    create_workflow_session,
)

from .source import FleetError, Source, validate_page
from .summary import summarize

CARD = WorkflowCard(
    id="fleet_monthly_comparison", name="fleet_monthly_comparison", version="1.0.0",
    description="默认处理分析车队运营情况、月报、运营趋势和普通分析报告。按车队全名对比已结束月份的运营指标，按车型和能源汇总。",
    input_params={
        "type": "object",
        "properties": {
            "team_name": {"type": "string", "description": "车队完整名称"},
            "monthList": {"description": "YYYYMM 逗号分隔文本或月份数组",
                          "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
        },
        "required": ["team_name", "monthList"],
        "additionalProperties": False,
    },
)


def normalize(team, raw):
    if not isinstance(team, str) or not team.strip() or not team.isprintable():
        raise FleetError("INVALID_TEAM", "请输入完整车队名称。")
    if isinstance(raw, str):
        text = raw.strip()
        try:
            raw = json.loads(text) if text.startswith("[") else re.split(r"[,，\s]+", text)
        except ValueError:
            raise FleetError("INVALID_MONTH", "月份数组格式错误。") from None
    if not isinstance(raw, list) or not all(isinstance(m, str) for m in raw):
        raise FleetError("INVALID_MONTH", "monthList 应为逗号分隔文本或月份字符串数组。")
    months = sorted({m.strip() for m in raw if m.strip()})
    current = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m")
    if not months or any(not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", m)
                         or m.startswith("0000") or m >= current for m in months):
        raise FleetError("INVALID_MONTH", "月份须为已结束的自然月，格式 YYYYMM。")
    return {"team": team.strip(), "months": months}


class _Step(WorkflowComponent):
    """将业务方法注册为独立节点，保留业务错误码，避免把明细写入框架状态。"""

    def __init__(self, run, action):
        super().__init__()
        self.run = run
        self.action = action

    async def invoke(self, inputs, session, context=None):
        if self.run.error is not None:
            return {}
        try:
            return await self.action(inputs)
        except FleetError as exc:
            self.run.error = exc
            return {}


class FleetRun:
    """数据只在单次 invoke 期间持有。每次调用创建独立的流程和分页缓冲。"""

    def __init__(self, source: Source, dealer: str, trace):
        self.source = source
        self.dealer = dealer
        self.trace = trace
        self.seen = set()
        self.rows = []
        self.total = None
        self.pages = 0
        self.error = None

    async def prepare(self, inputs):
        args = normalize(inputs["team_name"], inputs["monthList"])
        self.trace("normalize", {"months": len(args["months"])})
        # 不改写共享数据源的分页设置，避免单月与多月调用交错时相互影响。
        self.page_size = self.source.page_size
        if isinstance(self.source, Source) and self.source.uses_single_month(args["months"]):
            self.page_size = self.source.SINGLE_MONTH_SIZE
            self.trace("single_month", {"month": args["months"][0], "pageSize": self.page_size})
        return args

    async def _page(self, team, months, page):
        data = await asyncio.to_thread(self.source.fetch, team, months, page)
        self.total, batch = validate_page(
            data, team, months, page, self.page_size, self.total, self.seen
        )
        self.rows.extend(batch)
        self.trace("page", {"number": page, "received": len(batch), "expected": self.total})

    async def first_page(self, inputs):
        await self._page(inputs["team"], inputs["months"], 1)
        size = self.page_size
        self.pages = (self.total + size - 1) // size
        return {"pages": self.pages, "expected": self.total}

    async def remaining(self, inputs):
        for page in range(2, inputs["pages"] + 1):
            await self._page(inputs["team"], inputs["months"], page)
        return {"received": len(self.rows)}

    async def reconcile(self, inputs):
        n = len(self.rows)
        if n != inputs["expected"] or len(self.seen) != n:
            raise FleetError("INCOMPLETE_RESULT", "分页合并不完整。")
        self.trace("reconcile", {"records": n})
        return {
            "schemaVersion": "fleet-merged-v1", "teamName": inputs["team"],
            "monthList": inputs["months"], "complete": True, "hasNext": False,
            "expectedCount": inputs["expected"], "totalRecords": n, "actualCount": n,
        }

    async def aggregate(self, inputs):
        summary = summarize(dict(inputs, rows=self.rows), self.dealer)
        self.trace("aggregate", {"groups": summary["groupCount"], "distinctVins": summary["distinctVins"]})
        return {"summary": summary}

    def graph(self):
        graph = Workflow(CARD)
        graph.set_start_comp("start", Start(), inputs_schema={
            "team_name": "${team_name}", "monthList": "${monthList}",
        })
        query = {"team": "${normalize.team}", "months": "${normalize.months}"}
        graph.add_workflow_comp("normalize", _Step(self, self.prepare), inputs_schema={
            "team_name": "${start.team_name}", "monthList": "${start.monthList}"})
        graph.add_workflow_comp("first_page", _Step(self, self.first_page),
                                inputs_schema=query, timeout=35)
        graph.add_workflow_comp("remaining", _Step(self, self.remaining),
                                inputs_schema={**query, "pages": "${first_page.pages}"})
        graph.add_workflow_comp("reconcile", _Step(self, self.reconcile), wait_for_all=False,
                                inputs_schema={**query, "expected": "${first_page.expected}"})
        graph.add_workflow_comp("aggregate", _Step(self, self.aggregate), inputs_schema={
            field: "${reconcile." + field + "}" for field in (
                "schemaVersion", "teamName", "monthList", "complete", "hasNext",
                "expectedCount", "totalRecords", "actualCount")
        })
        graph.set_end_comp("end", End(), inputs_schema={"车辆运营汇总": "${aggregate.summary}"})
        graph.add_connection("start", "normalize")
        graph.add_connection("normalize", "first_page")
        router = BranchRouter()
        router.add_branch(lambda: self.pages > 1, "remaining", "multi_page")
        router.add_branch(lambda: True, "reconcile", "single_or_empty")
        graph.add_conditional_connection("first_page", router)
        graph.add_connection("remaining", "reconcile")
        graph.add_connection("reconcile", "aggregate")
        graph.add_connection("aggregate", "end")
        return graph


async def compare(source: Source, team_name: str, monthList: str | list[str], *,
                  dealer_code: str = "", trace=None, on_verified=None) -> dict:
    """运行完整工作流，返回与钉钉结束节点一致的对象。错误时不返回部分汇总。"""
    run = FleetRun(source, dealer_code, trace or (lambda *_: None))
    try:
        result = await run.graph().invoke(
            {"team_name": team_name, "monthList": monthList}, create_workflow_session()
        )
        if run.error:
            raise run.error
        final = result.result.get("output") if isinstance(result.result, dict) else None
        if not isinstance(final, dict) or not isinstance(final.get("车辆运营汇总"), dict):
            raise FleetError("WORKFLOW_OUTPUT", "openJiuwen 未返回预期的车辆运营汇总。")
        if on_verified:
            on_verified(final["车辆运营汇总"], run.rows)
        return final
    finally:
        run.rows.clear()
        run.seen.clear()
