"""车队驾驶舱。位置与常跑城市按车关联，页面仅使用本次查询内的车辆代号。"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import fsum, isfinite
from statistics import median

from .benchmark import METRICS, compare_network, snapshot
from .source import FleetError
from .summary import number, previous


# 初筛阈值只用于安排核查顺序，不是业务考核标准。
_POSITION_RULE = "末次定位距查询时超过 24 小时时提示复核时效，以北京时间为准。"
_CITY_RULE = "常跑城市按车、城市去重。只有定位与城市统计同月、路线固定且城市可核实时才比对常跑城市。"
_RULES = [
    "以下是本地核查规则，提示用于排查，不据此认定原因。月度展示命中车辆各自有效样本的均值。",
    "车队按同月、同车型、同能源与全网对标。日均里程偏低至少 5 公里，运营天数偏低至少 0.5 天，"
    "百公里能耗偏高至少 5%，或低运营占比偏高至少 2 个百分点时提示。连续两个月触发同一条件时优先核查。",
    "单车运营不足 10 天提示核查。零运营日或连续两个月不足 10 天时优先处理。"
    "不将运营天数缺失当作零天，命中数不作为低运营占比分母。",
    "单车里程与能耗按同月、同车型及同能源分别比较。至少 3 个有效样本时，"
    "里程低于中位数至少 20% 或能耗超出中位数至少 15% 时提示。",
    _POSITION_RULE + _CITY_RULE,
    "仅与已查询的自然上月比较，不跨缺月计算变化。全网或车队基准缺失、冲突时跳过相关判断。",
]
_ACTIONS = {
    "dailyKm": "核对同期运单、空驶和装卸等待时长，检查线路与货源变化。",
    "days": "核对车辆出勤、派车和维修记录，检查可用运力。",
    "energy1m": "在同等线路和载重下，复核怠速时长与能耗记录。",
    "lowPct": "确认车队绑定清单与低运营占比统计分母，再核查派车覆盖。",
}


def _adverse(key, m):
    if m["gap"] is None:
        return False
    if key == "energy1m":
        return m["network"] > 0 and Decimal(str(m["gap"])) * 20 >= Decimal(str(m["network"]))
    return m["gap"] * METRICS[key][2] >= {"dailyKm": 5, "days": 0.5, "lowPct": 2}[key]


def _fmt(value):
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _alert(row, level, code, title, evidence, advice):
    return {"scope": "vehicle" if "id" in row else "fleet", "id": row.get("id"),
            "car": row["car"], "energy": row["energy"], "month": row["month"],
            "level": level, "code": code, "title": title, "evidence": evidence, "advice": advice}


def _fleet_alerts(group, prior):
    for key, metric in group["metrics"].items():
        if not _adverse(key, metric):
            continue
        label, unit, direction = METRICS[key]
        before = prior["metrics"][key] if prior else None
        repeat = before is not None and _adverse(key, before)
        unit = " " + unit if unit else "（原单位）"
        suffix = "%" if key == "lowPct" else unit
        side = "高于" if direction > 0 else "低于"
        kind = "车队基准" if key == "lowPct" else "车队样本"
        evidence = (f"{kind} {_fmt(metric['fleet'])}{suffix}，全网 {_fmt(metric['network'])}{suffix}，"
                    f"{side}全网 {_fmt(abs(metric['gap']))}{unit}。")
        if before and before["gap"] is not None:
            delta = round((metric["gap"] - before["gap"]) * direction, 4)
            if before["gap"] * direction <= 0:
                evidence += "自然上月未出现同向偏差。"
            elif delta == 0:
                evidence += "偏差与自然上月相同。"
            else:
                change = "扩大" if delta > 0 else "缩小"
                evidence += f"偏差较自然上月{change} {_fmt(abs(delta))}{unit}。"
        if repeat:
            evidence += "连续两个月触发核查条件。"
        yield _alert(group, "high" if repeat else "medium", "network_" + key,
                     f"{label}{side}全网", evidence, _ACTIONS[key])


def _typical(fleet):
    """各指标单独按同月、车型、能源分组估计中位数，包括当前车辆。"""
    bins = defaultdict(list)
    for vehicle in fleet:
        for field in ("dailyKm", "energy1m"):
            value = vehicle[field]
            if value is not None and value >= 0 and vehicle["days"] != 0:
                bins[vehicle["car"], vehicle["energy"], field].append(value)
    return {key: (median(values), len(values)) for key, values in bins.items() if len(values) >= 3}


def _vehicle_alerts(row, prior, typical):
    days = row["days"]
    if days is not None and days < 10:
        repeat = prior is not None and prior < 10
        evidence = f"当月运营 {days} 天，低于 10 天。"
        if repeat:
            evidence += f"自然上月运营 {int(prior)} 天，连续两个月不足 10 天。"
        yield _alert(row, "high" if repeat or days == 0 else "medium", "short_days",
                     "运营不足 10 天", evidence, "核对排班、维修记录和数据上报情况，确认实际出车天数。")
    for key, side, limit in (("dailyKm", "低", 20), ("energy1m", "高", 15)):
        value = row[key]
        middle, count = typical.get((row["car"], row["energy"], key), (0, 0))
        if days == 0 or not middle or value is None or value < 0:
            continue
        label, unit, direction = METRICS[key]
        delta = (Decimal(str(value)) - Decimal(str(middle))) * direction
        if delta * 100 < Decimal(str(middle)) * limit:
            continue
        unit = " " + unit if unit else "（原单位）"
        ratio = float(delta * 100 / Decimal(str(middle)))
        evidence = (f"单车 {_fmt(value)}{unit}，同组 {count} 台有效样本中位数 {_fmt(middle)}{unit}，"
                    f"偏{side} {ratio:.1f}%。")
        yield _alert(row, "medium", "peer_" + key, f"{label}偏{side}", evidence, _ACTIONS[key])


def _position_cutoff():
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")


def _location_alerts(row, cutoff):
    location = row["position"]
    if location["time"] and location["time"] < cutoff:
        yield _alert(row, "info", "stale_position", "末次定位已超 24 小时",
                     f"最后上报时间为 {location['time']}（北京时间），超过本地 24 小时核查阈值。",
                     "请复核终端及数据上报记录，不能将该点当作实时位置。")
    if (row["route"] == "固定路线" and row["cities"] and location["city"]
            and location["time"] and location["time"][:7].replace("-", "") == row["month"]
            and location["city"].removesuffix("市") not in {city.removesuffix("市") for city in row["cities"]}):
        yield _alert(row, "info", "check_city", "末次定位与常跑城市不同",
                     f"{location['time']} 定位在{location['city']}，未在该月固定路线的常跑城市中出现。",
                     "核对临时运单及定位时间，单个定位点不足以判断车辆偏航。")


def _index(items, month=None):
    """禁止按响应顺序关联或在多条冲突结果中任取一条。"""
    index = {}
    for item in items or ():
        if month is not None and item.get("month") != month:
            continue
        key = item["vin"].strip().upper()
        index[key] = item if key not in index else {"status": "error"}
    return index


def _text(value):
    if not isinstance(value, str) or re.search(r"[A-Za-z0-9]{17}", value):
        return None
    return value.strip() or None


def _numeric(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def _geo(pos, routes):
    status = _status(pos)
    location = dict.fromkeys(("lng", "lat", "city", "time", "province", "district", "speed", "acc"))
    if status == "ok":
        lng, lat = _numeric(pos.get("lng")), _numeric(pos.get("lat"))
        if (lng is None or lat is None or abs(lng) > 180 or abs(lat) > 90
                or (abs(lng) < 1 and abs(lat) < 1)):
            status = "error"
        else:
            location.update(lng=lng, lat=lat, speed=_numeric(pos.get("speed")))
            acc = _numeric(pos.get("acc"))
            location["acc"] = acc if acc in (0, 1) else None
            for field in ("city", "province", "district"):
                location[field] = _text(pos.get(field))
            try:
                dt = datetime.strptime(pos.get("time"), "%Y-%m-%d %H:%M:%S")
                location["time"] = dt.strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                pass
    location["status"] = status
    city_status = _status(routes)
    route, cities, stays = None, {}, {}
    if city_status == "ok":
        route = _text(routes.get("routeType"))
        for name in routes.get("cities") or ():
            if city := _text(name):
                cities[city] = None
        for stay in routes.get("cityStays") or ():
            if city := _text(stay.get("city")):
                cities[city] = None
                times = stays.setdefault(city, set())
                seconds = _numeric(stay.get("stayDurationSeconds"))
                if seconds is not None and seconds >= 0:
                    times.add(seconds)
    # 同城重复返回的时长不相加，冲突时不展示该时长。
    durations = [{"city": city, "stayDurationSeconds": next(iter(times)) if len(times) == 1 else None}
                 for city, times in stays.items()]
    return {"position": location, "cityStatus": city_status, "route": route,
            "cities": list(cities), "cityStays": durations}


def _status(item):
    status = item.get("status", "unqueried")
    return status if status in ("ok", "missing", "error", "unqueried") else "error"


def build_vehicle_lookup(vins, positions, cities, month):
    """按请求顺序生成车辆代号。手动查询不具备车队月报及其运营指标。"""
    month = month or ""
    if month and not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", month):
        raise FleetError("INVALID_MONTH", "常跑城市请指定一个有效月份。")
    identifiers = dict.fromkeys(v.strip().upper() for v in vins if v.strip())
    locations, routes = _index(positions), _index(cities, month) if month else {}
    fleet, alerts = [], []
    cutoff = _position_cutoff()
    for index, key in enumerate(identifiers, 1):
        row = dict(id=f"车辆{index:03d}", month=month, car=None, energy=None,
                   dailyKm=None, days=None, energy1m=None,
                   **_geo(locations.get(key, {}), routes.get(key, {})))
        checks = list(_location_alerts(row, cutoff))
        row["alerts"] = len(checks)
        fleet.append(row)
        alerts.extend(checks)
    rules = ["车辆按去重后的输入顺序编号。本次仅核查地理信息，不判断车辆运营表现。"]
    if locations:
        rules.append(_POSITION_RULE)
    if routes:
        rules.append(_CITY_RULE if locations else "常跑城市按车、城市去重。停留时长冲突时留空。")
    return dict(month=month, months=[month] if month else [], vehicles=len(fleet), records=0,
                monthly=[], groups=[], fleet=fleet, alerts=alerts, rules=rules)


def _mean(rows, field):
    values = [v for row in rows if (v := number(row, field)) is not None]
    return round(fsum(values) / len(values), 4) if values else None


def build_cockpit(summary, rows, positions=None, cities=None, *, month=None):
    """消费 compare 的已核验汇总及明细。所有月份用于趋势，车辆和提醒只取聚焦月。"""
    months = summary["monthList"]
    if not months or (month is not None and month not in months):
        raise FleetError("INVALID_MONTH", "请选择已查询的驾驶舱月份。")
    month = month or months[-1]
    network = compare_network(snapshot(summary), months)
    groups = [dict(month=g["mt"], car=g["carType"], energy=g["energyType"],
                   vehicles=g["vinCount"], metrics=g["metrics"]) for g in network["groups"]]
    by_month = defaultdict(dict)
    counts = Counter()
    aliases = set()
    for row in rows:
        vin, mt = row["vin"].strip(), row["mt"]
        if not vin or mt not in months or row.get("teamName", summary["teamName"]) != summary["teamName"]:
            raise FleetError("INVALID_ROW", "车辆样本与本次车队或月份不符。")
        if vin in by_month[mt]:
            raise FleetError("DUPLICATE_ROW", "同一车辆在当月有多条记录。")
        by_month[mt][vin] = row
        aliases.add(vin)
        counts[mt, row["carType"].strip(), row["energyType"].strip()] += 1
    expected = {(g["month"], g["car"], g["energy"]): g["vehicles"] for g in groups}
    if (counts != expected or len(aliases) != summary["distinctVins"]
            or len({vin.upper() for vin in aliases}) != len(aliases)
            or any(len(by_month[m["mt"]]) != m["vinCount"] for m in summary["monthly"])):
        raise FleetError("INCOMPLETE_RESULT", "驾驶舱车辆和月报覆盖范围不一致。")

    monthly = []
    for m in summary["monthly"]:
        subset = by_month[m["mt"]].values()
        monthly.append({"month": m["mt"], "vehicles": m["vinCount"],
                        "dailyKm": _mean(subset, "vehicleAvgMileage1d"),
                        "days": _mean(subset, "vehicleOperationDayCnt1m"),
                        "short": m["zeroDays"] + m["days1to9"], "unknown": m["unknownDays"]})

    locations, routes = _index(positions), _index(cities, month)
    fleet = []
    prior_days = {}
    prev = previous(month)
    for index, vin in enumerate(sorted(aliases), 1):
        row = by_month[month].get(vin)
        if not row:
            continue
        days = number(row, "vehicleOperationDayCnt1m")
        tag = f"车辆{index:03d}"
        prior_days[tag] = number(by_month[prev].get(vin, {}), "vehicleOperationDayCnt1m")
        fleet.append(dict(id=tag, month=month, car=row["carType"].strip(), energy=row["energyType"].strip(),
                          dailyKm=number(row, "vehicleAvgMileage1d"), days=int(days) if days is not None else None,
                          energy1m=number(row, "vehicleEnergy100km1m"),
                          **_geo(locations.get(vin.upper(), {}), routes.get(vin.upper(), {}))))

    alerts = []
    prior = {(g["car"], g["energy"]): g for g in groups if g["month"] == prev}
    for group in groups:
        if group["month"] == month:
            alerts.extend(_fleet_alerts(group, prior.get((group["car"], group["energy"]))))
    typical = _typical(fleet)
    cutoff = _position_cutoff()
    for vehicle in fleet:
        checks = list(_vehicle_alerts(vehicle, prior_days[vehicle["id"]], typical))
        checks.extend(_location_alerts(vehicle, cutoff))
        vehicle["alerts"] = len(checks)
        alerts.extend(checks)
    priority = {"high": 0, "medium": 1, "info": 2}
    alerts.sort(key=lambda a: priority[a["level"]])
    return dict(month=month, months=months, vehicles=summary["distinctVins"],
                records=summary["processedRecords"], monthly=monthly, groups=groups,
                fleet=fleet, alerts=alerts, rules=list(_RULES))
