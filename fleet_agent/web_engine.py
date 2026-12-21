"""Web 进程复用一个 ReActAgent，按对话隔离 SDK 上下文和车队汇总。"""
import asyncio
import re
from dataclasses import dataclass, field
from io import BytesIO
from threading import get_ident
from uuid import uuid4

from .agent import Analysis, conversation
from .excel_report import create_report
from .source import FleetError

_NO_FILES = re.compile(r"只看结论|只要结论|仅看结论|不(?:用|要|必)?保存|无需保存|不生成文件")


@dataclass
class _State:
    session_id: str = field(default_factory=lambda: uuid4().hex)
    last: Analysis | None = None
    pending: list[str] = field(default_factory=list)


def _excel(workbook):
    with BytesIO() as stream:
        create_report(stream, *workbook)
        return stream.getvalue()


def _result(dialog, answer):
    """只投影本轮所选月份。补问和空结果均不得携带上轮报告。"""
    result = dict(answer=answer, tool=dialog.selected, team="", months=[],
                  records=None, vehicles=None, chart=[], excel=None)
    if not dialog.selected or not dialog.last:
        return result
    last = dialog.last
    _, sample = last.skill.select(last.months)
    result.update(team=last.team, months=list(last.months), records=sample["processedRecords"],
                  vehicles=sample["distinctVins"])
    selected = set(last.months)
    result["chart"] = [
        dict(month=g["mt"], car=g["carType"], energy=g["energyType"],
             dailyKm=g["dailyKm"], network=g["network"]["dailyKm"])
        for g in last.data["groups"] if g["mt"] in selected
    ]
    return result


class Engine:
    """一个进程固定一种模式。Runner 的工具绑定到同一个 Dialogue，切换时需串行。"""

    def __init__(self, source, local: bool, demo: bool):
        self._source, self._local, self._demo = source, local, demo
        self._states = {}
        self._lock = asyncio.Lock()
        self._startup = []
        self._trace = None

    def _emit(self, event, data):
        # 本地模型的 HTTP 请求在线程中执行，回调需要回到 Web 事件循环。
        trace = self._trace
        if trace is not None:
            if get_ident() == self._thread:
                trace(event, data)
            else:
                self._loop.call_soon_threadsafe(trace, event, data)

    async def __aenter__(self):
        self._loop, self._thread = asyncio.get_running_loop(), get_ident()
        self._startup.clear()
        self._trace = lambda event, data: self._startup.append((event, data))
        self._context = conversation(self._source, local=self._local, demo=self._demo, trace=self._emit)
        try:
            self._dialog = await self._context.__aenter__()
        finally:
            self._trace = None
        return self

    async def __aexit__(self, *exc):
        try:
            for sid in list(self._states):
                await self.forget(sid)
        finally:
            await self._context.__aexit__(*exc)

    def _activate(self, state):
        d = self._dialog
        d.session_id, d.last, d.pending = state.session_id, state.last, state.pending
        return d

    def _detach(self):
        d = self._dialog
        d.last, d.pending = None, []
        d._new_turn()
        self._trace = None

    async def forget(self, sid: str):
        async with self._lock:
            state = self._states.pop(sid, None)
            if state is not None:
                try:
                    await self._activate(state).reset()
                finally:
                    self._detach()

    async def ask(self, sid: str, query: str, trace) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise FleetError("EMPTY_QUESTION", "请输入车队名称和查询月份。")
        async with self._lock:
            d = self._activate(self._states.pop(sid, None) or _State())
            self._trace = trace
            try:
                for event, data in self._startup:
                    self._emit(event, data.copy())
                skip_files = any(_NO_FILES.search(text) for text in [*d.pending, query])
                answer = await d.ask(query.strip())
                result = _result(d, answer)
                if d.workbook and not skip_files:
                    self._emit("excel", {"status": "building"})
                    try:
                        result["excel"] = await asyncio.to_thread(_excel, d.workbook)
                    except Exception:
                        self._emit("excel", {"status": "failed"})
                        result["answer"] += "\n\nExcel 生成失败，已保留本次分析报告。"
                    else:
                        self._emit("excel", {"status": "ready"})
                self._states[sid] = _State(d.session_id, d.last, d.pending)
                return result
            except FleetError:
                # Dialogue 已释放本轮失败的上下文。
                raise
            except asyncio.CancelledError:
                await d.reset()
                raise
            except Exception:
                await d.reset()
                raise FleetError("ANALYSIS_FAILED", "本轮分析未完成，请重新指定车队和月份。") from None
            finally:
                self._detach()
