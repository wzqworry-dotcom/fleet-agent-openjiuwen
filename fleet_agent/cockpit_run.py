"""本机驾驶舱编排。通过校验后再按聚焦月关联车辆，原始车号不进聊天上下文。"""
import asyncio
import re
from collections import Counter
from datetime import datetime
from io import BytesIO

from .benchmark import compare_network, snapshot
from .cockpit import build_cockpit, build_vehicle_lookup
from .diagnosis import render_diagnosis
from .excel_report import create_report
from .fleet_skill import SkillData
from .geo_workflows import BEIJING, VIN, query_cities, query_positions
from .local_parse import parse
from .source import FleetError
from .workflow import compare, normalize


_IDENT = re.compile(r"[a-zA-Z0-9]{17,}")
_POSITION = re.compile(r"定位|位置|地图|在哪|分布")
_CITIES = re.compile(r"常跑|常去|途经|停留|路线|城市")
_BOTH = re.compile(r"驾驶舱|异常|地理分析|综合分析")


def _scope(team, months):
    args = normalize(team, months)
    if len(args["team"]) > 100 or _IDENT.search(args["team"]):
        raise FleetError("INVALID_TEAM", "请填写车队全名，单车查询请使用 VIN 入口。")
    if len(args["months"]) > 24:
        raise FleetError("INVALID_MONTH", "一次最多分析 24 个已结束月份。")
    return args["team"], args["months"]


def _parse_query(query, previous):
    if not isinstance(query, str) or len(query) > 1500 or not query.strip():
        raise FleetError("INVALID_QUERY", "请提供车队全名和月份，或使用车辆查询。")
    query = re.sub(r"(?i)(?<![a-z0-9])vin(?=[a-z0-9]{17}(?![a-z0-9]))", " ", query)
    identifiers = _IDENT.findall(query)
    if not identifiers and re.search(r"(?i)\bvin[s]?\b|车架号|车辆识别代[号码]", query):
        raise FleetError("INVALID_VIN", "请通过「按 VIN 查询」填写完整的 17 位车辆识别代号。")
    text = _IDENT.sub(" ", query)
    both = _BOTH.search(text) or (_POSITION.search(text) and _CITIES.search(text))
    kind = "all" if both else "cities" if _CITIES.search(text) else "positions" if _POSITION.search(text) else "all"
    if identifiers and not _CITIES.search(text) and not _BOTH.search(text):
        kind = "positions"
    if identifiers and kind == "positions":
        return {"kind": kind, "vins": identifiers}
    context = None
    if isinstance(previous, dict) and previous.get("team") and previous.get("months"):
        team, months = _scope(previous["team"], previous["months"])
        context = {"team_name": team, "monthList": months}
    if identifiers:
        text = "“单车车队” " + text
    text = re.sub(r"打开|展示|进入|调出|切换到驾驶舱|智能异常诊断|经营驾驶舱|驾驶舱", "", text)
    if not context and not identifiers and not re.search(r"月|[0-9]{6}|[0-9]{4}[-/][0-9]{2}", text):
        # 车队查询需要用已结束月份确定车辆集合。只查询位置时默认使用上个月。
        if kind == "positions":
            text += " 上个月"
    result, message = parse([text + " 运营情况"], datetime.now(BEIJING).date(), previous=context)
    if not result:
        raise FleetError("NEED_SCOPE", message)
    if identifiers:
        return {"kind": kind, "vins": identifiers, "months": result["monthList"]}
    return {"kind": kind, "team": result["team_name"], "months": result["monthList"]}


def _input(params):
    if not isinstance(params, dict):
        raise FleetError("INVALID_QUERY", "请检查查询参数。")
    if "query" in params:
        params = _parse_query(params["query"], params.get("previous"))
    kind = params.get("kind", "all")
    if kind not in ("all", "cities", "positions"):
        raise FleetError("INVALID_KIND", "请选择末次位置、常跑城市或综合查询。")
    if "vins" in params:
        vins = params["vins"]
        if isinstance(vins, str):
            vins = re.split(r"[\s,，、;；]+", vins.strip())
        if not isinstance(vins, list) or not all(isinstance(v, str) for v in vins):
            raise FleetError("INVALID_VIN", "请提供 17 位 VIN。")
        vins = list(dict.fromkeys(v.strip().upper() for v in vins if v.strip()))
        if not 1 <= len(vins) <= 100 or not all(VIN.fullmatch(v) for v in vins):
            raise FleetError("INVALID_VIN", "每次可查 1 至 100 台车。VIN 须为 17 位字母或数字，不含 I、O、Q。")
        months = [] if kind == "positions" else normalize("单车", params.get("months", []))["months"]
        if len(months) > 1:
            raise FleetError("INVALID_MONTH", "单车查询常跑城市时，请只选一个已结束月份。")
        return kind, vins, "", months, months[0] if months else ""
    team, months = _scope(params.get("team"), params.get("months"))
    focus = params.get("focus") or months[-1]
    if focus not in months:
        raise FleetError("INVALID_MONTH", "请在查询区间内选择聚焦月份。")
    return kind, None, team, months, focus


async def _geography(source, vins, month, kind, trace):
    async def run(name, action):
        if not vins or kind not in ("all", name):
            return []
        try:
            return await action()
        except Exception:
            # 车队月报已单独核验。子查询失败时保留月报，明确标记受影响车辆。
            trace("geo_result", dict(name="vehicle_last_positions" if name == "positions" else
                                     "vehicle_frequent_cities", error=len(vins), ok=0, missing=0))
            return [dict(vin=vin, month=month, status="error", error="GEO_FAILED") for vin in vins]
    return await asyncio.gather(
        run("positions", lambda: query_positions(source, vins, trace)),
        run("cities", lambda: query_cities(source, vins, month, trace)),
    )


def _coverage(rows):
    counts = Counter(r["status"] for r in rows)
    errors = Counter(r["error"] for r in rows if r.get("error"))
    return dict(ok=counts["ok"], missing=counts["missing"], error=counts["error"], reasons=dict(errors))


def _workbook(official, network, actions, sample, board):
    with BytesIO() as stream:
        create_report(stream, official, network, actions, sample, cockpit=board)
        return stream.getvalue()


async def run_cockpit(source, params, trace, *, demo):
    kind, vins, team, months, month = _input(params)
    report, excel, rows = "", None, []
    direct = vins is not None
    try:
        if not direct:
            trace("workflow", {"name": "fleet_monthly_comparison", "months": ",".join(months)})
            outcome = await compare(source, team, months, trace=trace,
                                    on_verified=lambda _, records: rows.extend(records))
            summary = outcome["车辆运营汇总"]
            vins = list(dict.fromkeys((r["vin"].strip() if demo else r["vin"].strip().upper())
                                      for r in rows if r["mt"] == month))
            official, sample = SkillData.capture(summary, rows).select(months)
            network = compare_network(snapshot(summary), months)
            report, actions = render_diagnosis(official, sample, network, local=True, demo=demo)
        pos, routes = await _geography(source, vins, month, kind, trace)
        board = (build_vehicle_lookup(vins, pos, routes, month) if direct else
                 build_cockpit(summary, rows, pos, routes, month=month))
        board.update(team=team, direct=direct, kind=kind, demo=demo,
                     updated=datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                     coverage={"positions": _coverage(pos), "cities": _coverage(routes)})
    finally:
        rows.clear()
    trace("alerts", {"count": len(board["alerts"])})
    if not direct and board["records"]:
        alerts = board["alerts"]
        report += f"\n## {month[:4]} 年 {month[4:]} 月核查清单\n\n"
        report += f"当月 {len(vins)} 台车，共 {len(alerts)} 条核查提示。末次位置独立于统计月份。\n\n"
        for key, label in (("positions", "末次位置"), ("cities", "常跑城市")):
            c = board["coverage"][key]
            if kind in ("all", key):
                report += f"- {label}有效 {c['ok']} 台，无记录 {c['missing']} 台，查询失败 {c['error']} 台。\n"
        for a in alerts[:20]:
            scope = a["id"] or (a["car"] + " · " + a["energy"])
            report += f"\n- **{scope} · {a['title']}**　{a['evidence']} {a['advice']}\n"
        if len(alerts) > 20:
            report += "\n这里只列出前 20 条，完整清单可在驾驶舱查看。\n"
        trace("excel", {"status": "building"})
        try:
            excel = await asyncio.to_thread(_workbook, official, network, actions, sample, board)
        except Exception:
            trace("excel", {"status": "failed"})
        else:
            trace("excel", {"status": "ready"})
    return {"board": board, "report": report, "excel": excel}
