"""合并钉钉车队分组指标、工作流样本和全网对标，生成可核对的运营诊断。"""
import re
from collections import Counter, defaultdict

from .benchmark import METRICS, _value
from .report import _md, _month, _trend
from .source import FleetError


_TEAM_FIELDS = {
    "dailyKm": "teamAvgMileage1d",
    "days": "teamOperationDayAvg1m",
    "energy1m": "teamEnergy100km1m",
    "lowPct": "teamLowOperationRatioPct",
}

_CHECKS = {
    "dailyKm": "针对日均里程偏低的分组，核对同期运单量、空驶里程和装卸等待时长，区分货源与调度因素。",
    "days": "将运营天数偏少的月份与排班、维修及停驶记录逐项比对，确认可用运力。",
    "energy1m": "针对能耗偏高的分组，按相同线路、载重和能源类型复核怠速时长与实际能耗。",
    "lowPct": "核对低运营车辆占比偏高月份的绑定清单和统计分母，再检查派车覆盖情况。",
}


def _kind(g):
    return f"{_md(g['carType'])} · {_md(g['energyType'])}"


def _signed(value, suffix=""):
    return ("+" if value is not None and value > 0 else "") + _value(value, suffix)


def _mileage_changes(network):
    """对齐首末月份和车种，区分日均里程变化与相对全网差距变化。"""
    months = network["monthList"]
    if len(months) < 2:
        return
    first, last = months[0], months[-1]
    start = {(g["carType"], g["energyType"]): g["metrics"]["dailyKm"]
             for g in network["groups"] if g["mt"] == first}

    def change(delta):
        if not delta:
            return "持平"
        return ("增加" if delta > 0 else "减少") + " " + _value(abs(delta)) + " 公里"

    def position(gap):
        if not gap:
            return "与全网持平"
        return ("高于" if gap > 0 else "低于") + "全网 " + _value(abs(gap)) + " 公里"

    for group in network["groups"]:
        if group["mt"] != last:
            continue
        before = start.get((group["carType"], group["energyType"]))
        after = group["metrics"]["dailyKm"]
        if not before or before["gap"] is None or after["gap"] is None:
            continue
        fleet = change(round(after["fleet"] - before["fleet"], 4))
        baseline = change(round(after["network"] - before["network"], 4))
        old, new = position(before["gap"]), position(after["gap"])
        gap = f"首末月均{new}" if old == new else f"由{old}变为{new}"
        yield (f"**{_kind(group)}** 从 {_month(first)} 到 {_month(last)}，"
               f"车队样本日均里程{fleet}，全网同期{baseline}。车队{gap}。")


def conclusions(network, monthly=None):
    """各项只在可比组内定位差距，能耗不跨能源排名。"""
    groups = network["groups"]
    facts, actions, unavailable = [], [], []
    for key, (label, unit, direction) in METRICS.items():
        buckets = defaultdict(list)
        for g in groups:
            gap = g["metrics"][key]["gap"]
            if gap is not None:
                buckets[g["energyType"] if key == "energy1m" else ""].append((gap * direction, g))
        if not buckets:
            unavailable.append(label)
            continue
        verb = "低于" if direction < 0 else "高于"
        for fuel, rows in buckets.items():
            size = len(rows)
            count = sum(diff > 0 for diff, _ in rows)
            name = (_md(fuel) if fuel else "") + label
            if not count:
                facts.append(f"{name}共 {size} 组月度数据可比，均未{verb}全网。")
                continue
            worst = max(diff for diff, _ in rows)
            tied = [g for diff, g in rows if diff == worst]
            amount = _value(worst, f" {unit}" if unit else "")
            if len(tied) == size:
                facts.append(f"{name}有 {size} 组月度数据可比，" +
                             ("均" if size > 1 else "") + f"{verb}全网 {amount}。")
                if _CHECKS[key] not in actions:
                    actions.append(_CHECKS[key])
                continue
            where = "、".join(f"{_month(g['mt'])} {_kind(g)}" for g in tied[:3])
            if len(tied) > 3:
                where += f" 等 {len(tied)} 组"
            side = "低" if direction < 0 else "高"
            rank = f"，偏{side}幅度{'并列' if len(tied) > 1 else ''}最大" if size > 1 else ""
            facts.append(f"{name}共 {size} 组月度数据可比，{count} 组{verb}全网。"
                         f"**{where}** {verb}全网 {amount}{rank}。")
            if _CHECKS[key] not in actions:
                actions.append(_CHECKS[key])
    if unavailable:
        facts.append(f"{'、'.join(unavailable)}缺少可比数据，暂不判断与全网的差距。")
    facts.extend(_mileage_changes(network))
    if monthly:
        short = [(r["zeroDays"] + r["days1to9"], r["mt"]) for r in monthly["monthly"]]
        if any(n for n, _ in short):
            facts.append("命中车辆中，运营不足 10 天的有 " +
                         "、".join(f"{_month(mt)} {n} 台" for n, mt in short if n) + "。")
            actions.append("逐车核对运营不足 10 天的排班与维修记录，确认是否存在漏报。")
        unknown = sum(r["unknownDays"] for r in monthly["monthly"])
        if unknown:
            facts.append(f"{unknown} 条车辆月记录缺少运营天数，未计入不足 10 天的车辆。")
            actions.append("核对缺失运营天数的车辆上报记录，再判断实际出车情况。")
    return facts, actions


def _team_table(analysis):
    if not analysis["groups"]:
        return ["车队分组信息不足，无法计算车队指标。", ""]
    lines = ["以下按车队编号、车型和能源分组。车队指标每月只取一次，按有效月份等权平均。"
             "首末差按查询末月减首月计算，任一端缺值则留空。占比差用百分点。", "",
             "| 分组 | 指标 | 有效月 / 查询月 | 月均 | 首月 | 末月 | 首末差 |",
             "|---|---|---:|---:|---:|---:|---:|"]
    aliases = {}
    for g in analysis["groups"]:
        alias = g["teamId"]
        if not re.fullmatch(r"分?组[0-9]+", alias):
            alias = aliases.setdefault(alias, f"分组{len(aliases) + 1:02d}")
        for key, field in _TEAM_FIELDS.items():
            stats = g["stats"][field]
            label, unit, _ = METRICS[key]
            if key in ("dailyKm", "days"):
                label += f"（{unit}）"
            rate = key == "lowPct"
            values = [_value(stats[k], "%" if rate else "")
                      for k in ("monthlyArithmeticMean", "firstValue", "latestValue")]
            diff = _signed(stats["firstLastDelta"], " 个百分点" if rate else "")
            lines.append(f"| {alias} {_kind(g)} | {label} | {stats['validMonths']} / {stats['requestedMonths']} | "
                         + " | ".join([*values, diff]) + " |")
    return lines + [""]


def _sample_table(monthly, network):
    lines = ["里程、天数和能耗取命中车辆的有效样本均值，低运营占比仅引用唯一可信的车队基准。"
             "全网对标限定同月、同车型、同能源。能耗沿用原单位。", ""]
    segments = defaultdict(list)
    for g in monthly["groups"]:
        segments[g["carType"], g["energyType"]].append(g)
    if len(monthly["monthList"]) > 1:
        for rows in segments.values():
            changes = [_trend(rows, key, METRICS[key][0], monthly["monthList"]) for key in ("dailyKm", "energy1m")]
            lines.append(f"- **{_kind(rows[0])}**　{'，'.join(changes)}。")
        lines.append("")
    lines += ["每格依次列出 **本组值 / 全网值 / 差值**。差值为本组减全网，低运营占比差值单位为百分点。", "",
              "| 月份 | 车型 · 能源 | 命中台数 | 日均里程（公里） | 车均运营天数 | 百公里能耗 | 低运营占比 |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for g in network["groups"]:
        cells = [_month(g["mt"]), _kind(g), str(g["vinCount"])]
        for key in METRICS:
            r = g["metrics"][key]
            suffix = "%" if key == "lowPct" else ""
            cells.append(" / ".join((_value(r["fleet"], suffix), _value(r["network"], suffix), _signed(r["gap"]))))
        lines.append("| " + " | ".join(cells) + " |")
    return lines + [""]


def _quality(analysis, network):
    codes = Counter(q["code"] for q in analysis["qualityIssues"])
    labels = {"CONFLICTING_TEAM_METRIC": "同组同月数值冲突", "INVALID_METRIC": "数值无效",
              "ALL_NULL": "整项缺失", "PARTIAL_NULL": "部分为空，沿用唯一有效值"}
    if analysis["unassignedRows"]:
        yield f"{analysis['unassignedRows']} 条记录缺少分组信息，未纳入车队分组。"
    for code, label in labels.items():
        if codes[code]:
            yield f"逐组逐月核对车队九项指标，发现 {codes[code]} 处{label}。"
    issues = Counter(r["issue"] for g in network["groups"] for r in g["metrics"].values() if r.get("issue"))
    for issue, count in issues.items():
        yield f"对标表有 {count} 项因{_md(issue)}未计算差值。"


def render_diagnosis(analysis: dict, monthly: dict, network: dict, *,
                     local: bool, demo: bool) -> tuple[str, list[str]]:
    months = analysis["monthList"]
    def group_keys(result):
        return [(g["mt"], g["carType"], g["energyType"], g["vinCount"]) for g in result["groups"]]

    if (not months or not analysis["complete"] or analysis["totalRecords"] != monthly["processedRecords"]
            or monthly["monthList"] != months or network["monthList"] != months or network["metric"] != "all"
            or group_keys(monthly) != group_keys(network)):
        raise FleetError("INCOMPLETE_RESULT", "车队、月报与全网对标范围不一致，无法生成综合报告。")
    mode = "本地规则联调" if local else "DeepSeek"
    source = "合成示例" if demo else "业务查询接口"
    lines = [f"# {_md(analysis['teamName'])} · 车队运营诊断与综合分析报告", "",
             f"{'、'.join(map(_month, months))} ｜ {mode} ｜ {source}", ""]
    if not analysis["totalRecords"]:
        return "\n".join(lines + ["未查到匹配记录，暂无法判断运营状态。请核对车队全名和月份。", ""]), []
    distinct = monthly.get("distinctVins")
    vehicles = f"，涉及 {distinct} 台车" if distinct is not None else ""
    lines += [f"本次查询命中 {analysis['totalRecords']} 条车辆月记录{vehicles}。", ""]
    if analysis["missingMonths"]:
        missing = "、".join(map(_month, analysis["missingMonths"]))
        lines += [f"{missing} 未查到匹配记录，不能据此判断停运。", ""]
    facts, actions = conclusions(network, monthly)
    quality = list(_quality(analysis, network))
    if quality or analysis["missingMonths"]:
        actions.append("复核缺失或异常的月份、分组及指标，补齐数据后重新对标。")
    if not actions:
        actions.append("保留本期同车型、同能源的对标结果，下一完整自然月按同一口径复核。")
    lines += ["## 诊断结论", "", *("- " + fact for fact in facts), "",
              "## 建议核查", "", *(f"{i}. {action}" for i, action in enumerate(actions, 1)), "",
              "## 车队分组指标", "", *_team_table(analysis),
              "## 月度样本趋势与全网对标", "", *_sample_table(monthly, network)]
    if quality:
        lines += ["## 数据质量", "", *("- " + item for item in quality), ""]
    lines += ["— 表示无有效数据或无法比较。指标差距仅供排查，原因需结合业务记录核实。", ""]
    return "\n".join(lines), actions
