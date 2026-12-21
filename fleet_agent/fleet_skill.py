"""fleet-direct 的 openJiuwen 注册和已核验汇总适配。"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from openjiuwen.core.runner import Runner
from openjiuwen.core.single_agent.skills import SkillManager
from openjiuwen.core.sys_operation import LocalWorkConfig, OperationMode, SysOperationCard

from .report import compact
from .skill_analysis import analyze, statistics
from .source import FleetError

SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills" / "fleet-direct"


async def register_fleet_skill(agent, trace):
    """由宿主加载固定技能。模型只收到正文，不暴露本机目录、文件和命令工具。"""
    card = SysOperationCard(
        id="fleet_skill_files", mode=OperationMode.LOCAL,
        work_config=LocalWorkConfig(sandbox_root=[str(SKILL_ROOT)], restrict_to_sandbox=True,
                                    shell_allowlist=[]),
    )
    if Runner.resource_mgr.add_sys_operation(card).is_err():
        raise FleetError("SKILL_REGISTER", "初始化车队分析技能失败。")
    try:
        registry = SkillManager(card.id)
        await registry.register(SKILL_ROOT)
        skill = registry.get(SKILL_ROOT.name)
        if not skill or skill.directory.resolve() != SKILL_ROOT:
            raise ValueError("Skill 未注册")
        fs = Runner.resource_mgr.get_sys_operation(card.id).fs()
        result = await fs.read_file(str(skill.directory / "SKILL.md"), mode="text", encoding="utf-8")
        if result.code != 0 or not result.data:
            raise ValueError("技能读取失败")
        body = result.data.content.split("---", 2)[2].strip()
        if "fleet_diagnosis" not in body:
            raise ValueError("技能缺少诊断入口")
        agent.add_prompt_builder_section("fleet-direct", skill.description + "\n" + body,
                                         priority=90, category="skills")
        trace("skill", {"name": skill.name, "status": "loaded"})
        return registry
    except Exception as exc:
        trace("skill_error", {"type": type(exc).__name__})
        raise FleetError("SKILL_LOAD", "无法载入 skills/fleet-direct/SKILL.md，请检查技能文件。") from None
    finally:
        Runner.resource_mgr.remove_sys_operation(card.id)


@dataclass
class SkillData:
    """跨轮只保留分组和月份覆盖计数。快照不保留 VIN、经销商或真实车队编号。"""
    official: dict
    sample: dict
    coverage: Counter

    @classmethod
    def capture(cls, summary, rows):
        sample = compact(summary)
        team, months = summary["teamName"], summary["monthList"]
        payload = dict(teamName=team, monthList=months, complete=summary["complete"], rows=rows,
                       totalRecords=len(rows), expectedCount=summary["expectedRecords"],
                       actualCount=summary["processedRecords"])
        official, _ = analyze(payload, team, months)
        aliases = {}
        for item in official["groups"] + official["qualityIssues"]:
            if item["teamId"]:
                item["teamId"] = aliases.setdefault(item["teamId"], f"分组{len(aliases) + 1:02d}")
        visits = defaultdict(set)
        for row in rows:
            visits[row["vin"]].add(row["mt"])
        coverage = Counter(frozenset(seen) for seen in visits.values())
        return cls(official, sample, coverage)

    def select(self, months):
        """取快照内月份子集，重新计算首末、并列极值、有效月均和跨月去重车辆数。"""
        if months == self.official["monthList"]:
            return self.official, self.sample
        if not months or not set(months).issubset(self.official["monthList"]):
            raise FleetError("MONTH_NOT_CACHED", "月份不在已核验的查询范围内。")
        selected = set(months)
        by_month = [m for m in self.sample["monthly"] if m["mt"] in selected]
        count = sum(m["vinCount"] for m in by_month)
        monthly = dict(self.sample, monthList=months, monthly=by_month, processedRecords=count,
                       groups=[g for g in self.sample["groups"] if g["mt"] in selected],
                       distinctVins=sum(n for seen, n in self.coverage.items() if seen & selected))
        groups = []
        for group in self.official["groups"]:
            subset = [r for r in group["monthly"] if r["mt"] in selected]
            n = sum(r["returnedVehicleCount"] for r in subset)
            if n:
                groups.append(dict(group, monthly=subset, returnedRows=n,
                                   monthsWithRows=sum(r["returnedVehicleCount"] > 0 for r in subset),
                                   stats=statistics(subset, months)))
        keys = {(g["teamId"], g["carType"], g["energyType"]) for g in groups}
        issues = [q for q in self.official["qualityIssues"] if q["mt"] in selected
                  and (q["code"] in {"MISSING_GROUP_KEY", "NO_MONTH_ROWS"}
                       or (q["teamId"], q["carType"], q["energyType"]) in keys)]
        official = dict(self.official, monthList=months, totalRecords=count, groupCount=len(groups),
                        groups=groups, qualityIssues=issues, issueCount=len(issues),
                        unassignedRows=count - sum(g["returnedRows"] for g in groups),
                        missingMonths=[m["mt"] for m in by_month if not m["vinCount"]])
        return official, monthly
