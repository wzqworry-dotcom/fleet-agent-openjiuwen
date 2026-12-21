"""同月、同车型、同能源的全网对标。只缓存分组值，不保存车辆明细。"""
from collections import defaultdict

from .report import _md, _month, compact
from .source import FleetError

# 指标名称、差值单位、应优先关注的偏差方向。
METRICS = {
    "dailyKm": ("日均里程", "公里", -1),
    "days": ("车均运营天数", "天", -1),
    "energy1m": ("百公里能耗", "", 1),
    "lowPct": ("低运营占比", "个百分点", 1),
}


def snapshot(summary: dict) -> dict:
    """复用月报的完整性检查及车队低运营占比校验。仅投影对标需要的字段。"""
    data = compact(summary)
    for g, raw in zip(data["groups"], summary["groups"], strict=True):
        network = raw["network"]
        conflicts = network["conflicts"].split(",")
        g["conflicts"] = [key for key in METRICS if key in conflicts]
        g["network"] = {key: network.get(key) for key in METRICS if key not in conflicts}
        g["validN"] = {key: raw["validN"][key] for key in METRICS if key != "lowPct"}
    return {"monthList": list(data["monthList"]), "groups": data["groups"]}


def _compare(g, key):
    count = g["validN"].get(key)
    fleet = g[key] if count != 0 else None
    network = g["network"].get(key)
    issues = []
    if fleet is None:
        issues.append("车队基准缺失、冲突或无效" if key == "lowPct" else "无有效样本")
    if key in g["conflicts"]:
        issues.append("全网基准冲突")
    elif network is None:
        issues.append("缺少全网基准")
    elif key == "lowPct" and not 0 <= network <= 100:
        network = None
        issues.append("全网占比无效")
    record = {"fleet": fleet, "network": network, "validN": count, "gap": None}
    if issues:
        record["issue"] = "，".join(issues)
    else:
        record["gap"] = round(fleet - network, 4)
    return record


def compare_network(snapshot: dict, months: list[str], metric: str = "all") -> dict:
    """从本次会话已核验的月份中选取数据，差值统一为车队减全网。"""
    if not isinstance(metric, str) or (metric != "all" and metric not in METRICS):
        raise FleetError("INVALID_METRIC", "可对标日均里程、运营天数、百公里能耗或低运营占比。")
    if not months or any(m not in snapshot["monthList"] for m in months):
        raise FleetError("MONTH_NOT_CACHED", "所选月份尚未查询，请先获取对应月份的车队数据。")
    keys = METRICS if metric == "all" else [metric]
    groups = []
    for g in snapshot["groups"]:
        if g["mt"] in months:
            groups.append({**{k: g[k] for k in ("mt", "carType", "energyType", "vinCount")},
                           "metrics": {key: _compare(g, key) for key in keys}})
    return {"monthList": sorted(set(months)), "metric": metric, "groups": groups}


def _value(x, suffix=""):
    return "—" if x is None else f"{x:.4f}".rstrip("0").rstrip(".") + suffix


def _findings(groups, key):
    label, unit, direction = METRICS[key]
    # 百公里能耗沿用上游单位，燃油、电力等能源之间不能按绝对差值排行。
    buckets = defaultdict(list)
    for g in groups:
        gap = g["metrics"][key]["gap"]
        if gap is not None:
            buckets[g["energyType"] if key == "energy1m" else ""].append((gap, g))
    if not buckets:
        reasons = {g["metrics"][key]["issue"] for g in groups}
        reason = reasons.pop() if len(reasons) == 1 else "缺少可比数据"
        yield f"- {label}{reason}，无法对标。"
    for energy, rows in buckets.items():
        worst = max((gap for gap, _ in rows), key=lambda gap: gap * direction)
        verb = "低于" if direction < 0 else "高于"
        if worst * direction <= 0:
            scope = f"{_md(energy)}车型" if energy else ""
            yield f"- 可比组中，{scope}{label}均未{verb}全网基准。"
        else:
            tied = [g for gap, g in rows if gap == worst]
            by_kind = defaultdict(list)
            for g in tied:
                by_kind[g["carType"], g["energyType"]].append(_month(g["mt"]))
            who = "、".join(f"{'、'.join(months)} {_md(car)} · {_md(fuel)}"
                           for (car, fuel), months in by_kind.items())
            tie = "并列" if len(tied) > 1 else ""
            side = "低" if direction < 0 else "高"
            rank = f"（偏{side}幅度{tie}最大）" if len(rows) > 1 else ""
            suffix = f" {unit}" if unit else ""
            yield f"- **{who}** 的{label}{verb}全网 {_value(abs(worst), suffix)}{rank}。"


def render_network(data: dict, team: str, *, local: bool, demo: bool) -> str:
    mode = "本地规则联调" if local else "DeepSeek"
    source = "合成示例" if demo else "业务查询接口"
    groups = data["groups"]
    lines = [f"# {_md(team)} · 车队与全网运营对标分析报告", "",
             f"{'、'.join(map(_month, data['monthList']))} ｜ {mode} ｜ {source}", ""]
    missing = [_month(m) for m in data["monthList"] if not any(g["mt"] == m for g in groups)]
    if missing:
        lines += [f"{'、'.join(missing)} 未查到匹配记录，无法对标。", ""]
    if not groups:
        return "\n".join(lines)
    keys = groups[0]["metrics"]
    lines += ["## 对标结论", ""]
    for key in keys:
        lines.extend(_findings(groups, key))
    lines += ["", "按同月、同车型、同能源比较。差值为车队减全网，只对具备双方数据的分组计算。"]
    for key in keys:
        label, unit, _ = METRICS[key]
        rate = key == "lowPct"
        suffix = "%" if rate else ""
        title = label + (f"（{unit}）" if unit and not rate else "")
        count_title = "命中台数" if rate else "有效台数"
        gap_title = "差值（百分点）" if rate else "差值"
        lines += ["", f"## {title}", "",
                  f"| 月份 | 车型 | 能源 | {count_title} | 车队 | 全网 | {gap_title} | 说明 |",
                  "|---|---|---|---:|---:|---:|---:|---|"]
        for g in groups:
            r = g["metrics"][key]
            count = g["vinCount"] if rate else r["validN"]
            cells = [_month(g["mt"]), _md(g["carType"]), _md(g["energyType"]), str(count),
                     _value(r["fleet"], suffix), _value(r["network"], suffix),
                     _value(r["gap"]), r.get("issue", "")]
            lines.append("| " + " | ".join(cells) + " |")
    notes = ""
    if any(k != "lowPct" for k in keys):
        notes += "车队均值按各项有效样本计算。"
    if "energy1m" in keys:
        notes += "能耗沿用原单位，按能源类型分别比较。"
    if "lowPct" in keys:
        notes += "低运营占比取唯一可信的车队基准，命中台数不作为占比分母。"
    lines += ["", notes + "— 表示无法取值。", ""]
    return "\n".join(lines)
