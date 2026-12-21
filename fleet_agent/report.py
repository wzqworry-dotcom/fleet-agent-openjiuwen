"""车队月报。所有数值和趋势均来自本次已核验的汇总。"""
import html
import re
from collections import defaultdict
from itertools import pairwise

from .source import FleetError
from .summary import previous


def compact(summary: dict) -> dict:
    """按允许字段生成模型可见的指标，不转交标识符、业务原文或原始明细。"""
    total = summary["processedRecords"]
    if (summary["complete"] is not True or summary["expectedRecords"] != total
            or len(summary["groups"]) != summary["groupCount"]
            or [m["mt"] for m in summary["monthly"]] != summary["monthList"]
            or any(sum(r["vinCount"] for r in summary[k]) != total for k in ("groups", "monthly"))):
        raise FleetError("INCOMPLETE_RESULT", "汇总数据不完整，无法生成报告。")

    rates = defaultdict(list)
    for b in summary["teamBenchmarks"]:
        metrics = b["metrics"]
        rate = None if "lowPct" in metrics.get("conflicts", "") else metrics.get("lowPct")
        rates[b["mt"], b["carType"], b["energyType"]].append(rate)
    groups = []
    for g in summary["groups"]:
        candidates = rates[g["mt"], g["carType"], g["energyType"]]
        rate = candidates[0] if len(candidates) == 1 else None
        if g["teamIdCount"] != 1 or g["unmappedVins"] or rate is None or not 0 <= rate <= 100:
            rate = None
        groups.append({**{k: g[k] for k in ("mt", "carType", "energyType", "vinCount")},
                       **{k: g["sampleMean"].get(k) for k in ("dailyKm", "days", "energy1m")},
                       "lowPct": rate})
    fields = ("mt", "vinCount", "zeroDays", "days1to9", "days10Plus", "unknownDays")
    return {"monthList": summary["monthList"], "processedRecords": total,
            "distinctVins": summary["distinctVins"], "groups": groups,
            "monthly": [{k: r[k] for k in fields} for r in summary["monthly"]]}


def _md(text):
    line = html.escape(" ".join(text.splitlines()), quote=False)
    return re.sub(r"([\\|`*_~\[\]#!])", r"\\\1", line)


def _month(mt):
    return mt[:4] + "-" + mt[4:]


def _number(x, unit=""):
    return "—" if x is None else f"{x:.2f}".rstrip("0").rstrip(".") + unit


def _trend(rows, metric, label, months):
    points = [(g["mt"], g[metric]) for g in rows if g[metric] is not None]
    if len(points) < 2:
        return label + "缺少可比数据"
    changes = [b - a for (_, a), (_, b) in pairwise(points)]
    full = ([m for m, _ in points] == months and all(a == previous(b) for a, b in pairwise(months)))
    if not full:
        trend = "按有值月份比较"
    elif all(v == 0 for v in changes):
        trend = "持平"
    elif all(v > 0 for v in changes) or all(v < 0 for v in changes):
        trend = ("连续" if len(changes) > 1 else "") + ("上升" if changes[0] > 0 else "下降")
    elif len(changes) == 2 and changes[0] * changes[1] < 0:
        trend = "先降后升" if changes[0] < 0 else "先升后降"
    else:
        trend = "有波动"
    series = " → ".join(_number(x) if full else f"{_month(m)} 为 {_number(x)}" for m, x in points)
    return f"{label}{trend}（{series}）"


def render(summary: dict, *, local: bool, demo: bool, advice: str = "") -> str:
    data = compact(summary)
    months = data["monthList"]
    mode = "本地规则联调" if local else "DeepSeek"
    source = "合成示例" if demo else "业务查询接口"
    lines = [f"# {_md(summary['teamName'])} · 车队运营分析报告", "",
             f"{'、'.join(map(_month, months))} ｜ {mode} ｜ {source}", ""]
    if not data["processedRecords"]:
        return "\n".join(lines + ["所选月份均未查到匹配记录。请核对车队全名和月份，暂无法判断运营状态。", ""])

    lines += [f"本次查询覆盖 **{data['distinctVins']} 台车**，共 {data['processedRecords']} 条车辆月记录。", ""]
    missing = [_month(m["mt"]) for m in data["monthly"] if not m["vinCount"]]
    if missing:
        lines += [f"{'、'.join(missing)} 未查到匹配记录，无法判断是否停运。", ""]
    segments = defaultdict(list)
    for g in data["groups"]:
        segments[g["carType"], g["energyType"]].append(g)
    if len(months) > 1:
        lines += ["## 运营变化", ""]
        for (car, energy), rows in segments.items():
            km = _trend(rows, "dailyKm", "日均里程", months)
            usage = _trend(rows, "energy1m", "百公里能耗", months)
            lines.append(f"- **{_md(car)} · {_md(energy)}**　{km}，{usage}。")
        lines.append("")

    lines += ["## 分组指标", "",
              "| 月份 | 车型 | 能源 | 台数 | 日均里程（公里） | 车均运营天数 | 百公里能耗 | 低运营占比 |",
              "|---|---|---|---:|---:|---:|---:|---:|"]
    for g in data["groups"]:
        cells = [_month(g["mt"]), _md(g["carType"]), _md(g["energyType"]), str(g["vinCount"]),
                 _number(g["dailyKm"]), _number(g["days"]), _number(g["energy1m"]), _number(g["lowPct"], "%")]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "里程、天数及能耗按各自有效样本求均值。能耗沿用原单位，低运营占比取车队基准。— 表示缺失或无法确认。",
              "", "## 车辆活跃度", "", "| 月份 | 命中车辆 | 运营 0 天 | 运营 1–9 天 | 至少 10 天 | 天数未知 |",
              "|---|---:|---:|---:|---:|---:|"]
    for m in data["monthly"]:
        if m["vinCount"]:
            counts = (m[k] for k in ("vinCount", "zeroDays", "days1to9", "days10Plus", "unknownDays"))
            lines.append(f"| {_month(m['mt'])} | " + " | ".join(map(str, counts)) + " |")
    observed = [m for m in data["monthly"] if m["vinCount"] and not m["unknownDays"]]
    if len(observed) >= 2:
        first, last = observed[0], observed[-1]
        lines += ["", f"{_month(first['mt'])} 有 {first['days10Plus']} 台车运营至少 10 天，"
                  f"{_month(last['mt'])} 有 {last['days10Plus']} 台。该计数只覆盖查询命中的车辆。"]
    lines += ["", "## 建议核查", ""]
    if any(m["zeroDays"] or m["days1to9"] for m in data["monthly"]):
        lines.append("- 对运营不足 10 天的车辆，核对排班、维修记录和数据上报情况。")
    if any(m["unknownDays"] for m in data["monthly"]):
        lines.append("- 先补核运营天数缺失的车辆，避免将缺报计为停运。")
    if any(a["energy1m"] is not None and b["energy1m"] is not None and a["energy1m"] < b["energy1m"]
           for rows in segments.values() for a, b in pairwise(rows)):
        lines.append("- 对百公里能耗上升的车型，先固定线路和载重范围，再比较怠速时长和能耗。")
    if any(a["dailyKm"] is not None and b["dailyKm"] is not None and a["dailyKm"] > b["dailyKm"]
           for rows in segments.values() for a, b in pairwise(rows)):
        lines.append("- 将日均里程下降月份的运单量与空驶里程分开核对，检查运力匹配情况。")
    if not lines[-1]:
        lines.append("- 结合相同线路的派车计划和实际运营天数，核实运力利用情况。")
    if advice.strip() and not re.search(r"\d|https?://|@", advice):
        lines.append("- " + _md(advice.strip()))
    return "\n".join(lines) + "\n"
