"""openJiuwen 车辆末次位置、单车常跑城市工作流。业务请求仅指向已配置的钉钉网关。"""
import asyncio
import json
import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request

from openjiuwen.core.workflow import End, Start, Workflow, WorkflowCard, WorkflowComponent, create_workflow_session

from .demo import DemoSource
from .source import FleetError, Source, _compact


BEIJING = timezone(timedelta(hours=8))
GATEWAY = "https://sy.smartlink.com.cn:44300/test/smartflc/api/faw/faw-financial-api/http/forward"
ROUTE_URI = "/al/flc/driveAgg/getVehicleOperationRouteByVinAndMonth"
LOCATION = "https://test-yk-sop.smartlink.com.cn/api/rest-platform-latest/query/location1.0"
REGEO = "https://test-yk-sop.smartlink.com.cn/api/octopus-tool/regeo1.0"
POSITION_BATCH = 100
VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")
LIMIT_BYTES = 2 * 1024 * 1024
# 同一驾驶舱可并发运行两个工作流，位置、逆地理和城市请求合计至多 4 个。
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fleet_geo")


def _decode(raw):
    try:
        body = json.loads(raw)
        for _ in range(5):
            if isinstance(body, str):
                body = json.loads(body)
            elif isinstance(body, dict) and "code" not in body and "resultCode" not in body:
                body = next((body[k] for k in ("body", "content", "rawContent") if body.get(k)), None)
            else:
                break
        if not isinstance(body, dict) or ("code" not in body and "resultCode" not in body):
            raise FleetError("INVALID_RESPONSE", "车辆服务响应格式不正确。")
        code = str(body["code"] if body.get("code") is not None else body.get("resultCode"))
        if code != "200" or body.get("success") is False:
            suffix = "_" + code if re.fullmatch(r"[0-9]{1,6}", code) else ""
            raise FleetError("API_ERROR" + suffix, "车辆服务未返回成功状态。")
        data = body.get("data")
        return json.loads(data) if isinstance(data, str) else data
    except (ValueError, RecursionError):
        raise FleetError("INVALID_JSON", "车辆服务响应解析失败。") from None


def _post(source, path, params):
    if not isinstance(source, Source) or source.url != GATEWAY or path not in {LOCATION, REGEO, ROUTE_URI}:
        raise FleetError("GEO_CONFIG", "未配置兼容的车辆查询转发接口。")
    # 联调环境的 SOP 目录未命中常跑城市（HTTP 404）。该接口与月报同属运营服务，
    # 使用已验证的 HTTP 相对路径。GPS 与逆地理继续使用 SOP，不在两种网关间重试。
    if path == ROUTE_URI:
        gateway = GATEWAY
        body = {"uri": path, "method": "POST", "params": _compact(params)}
    else:
        gateway = GATEWAY.removesuffix("/http/forward") + "/sop/forward"
        body = {"url": path, "method": "GET" if path == REGEO else "POST", "params": _compact(params)}
    request = Request(gateway, data=_compact(body).encode(), method="POST",
                      headers={"Content-Type": "application/json"})
    try:
        # 复用 Source 的禁止重定向和代理设置，域名和业务路径均不接收自然语言输入。
        with source._opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise FleetError("HTTP_ERROR", "车辆服务请求失败。")
            raw = response.read(LIMIT_BYTES + 1)
    except HTTPError as exc:
        exc.close()
        raise FleetError(f"HTTP_{exc.code}", "车辆服务请求失败。") from None
    except (URLError, OSError, HTTPException) as exc:
        code = "TIMEOUT" if isinstance(getattr(exc, "reason", exc), TimeoutError) else "CONNECTION_FAILED"
        raise FleetError(code, "访问车辆服务失败。") from None
    if len(raw) > LIMIT_BYTES:
        raise FleetError("GEO_OVERSIZE", "车辆服务响应过大。")
    return _decode(raw)


def _text(value):
    if isinstance(value, str) and value.isprintable() and len(value) <= 80:
        value = value.strip()
        if value.upper() not in {"", "NULL", "(NULL)", "UNDEFINED"}:
            return value
    return None


def _route(source, vin, month):
    if isinstance(source, DemoSource):
        data = _demo_route(vin, month)
    else:
        data = _post(source, ROUTE_URI, {"mt": month, "vin": vin})
    if data == {}:
        return _empty(vin, month)
    if not isinstance(data, dict) or data.get("routeType") not in ("固定路线", "非固定路线"):
        return _empty(vin, month, "INVALID_ROUTE")
    if data.get("vin", vin) != vin or data.get("mt", month) != month:
        return _empty(vin, month, "ROUTE_MISMATCH")
    names = data.get("cities")
    if not isinstance(names, list) or not 1 <= len(names) <= 10 or not all(map(_text, names)):
        return _empty(vin, month, "INVALID_CITIES")
    cities = [name.strip() for name in names]
    # 老版本仅提供城市名称。缺时长保留 null，不能将其视为 0 秒。
    raw_stays = data.get("cityStays", [{"city": name, "stayDurationSeconds": None} for name in cities])
    if not isinstance(raw_stays, list) or len(raw_stays) != len(cities):
        return _empty(vin, month, "INVALID_STAYS")
    stays = []
    for city, record in zip(cities, raw_stays, strict=True):
        if not isinstance(record, dict) or _text(record.get("city")) != city:
            return _empty(vin, month, "INVALID_STAYS")
        seconds = record.get("stayDurationSeconds")
        if seconds is not None and (type(seconds) is not int or seconds < 0):
            return _empty(vin, month, "INVALID_STAYS")
        stays.append({"city": city, "stayDurationSeconds": seconds})
    return {"vin": vin, "status": "ok", "error": None, "month": month, "routeType": data["routeType"],
            "cities": cities, "cityStays": stays}


def _empty(vin, month, error=None):
    row = {"vin": vin, "status": "error" if error else "missing", "error": error}
    if month is not None:
        return dict(row, month=month, routeType=None, cities=[], cityStays=[])
    return dict(row, lng=None, lat=None, time=None, speed=None, acc=None,
                province=None, city=None, district=None, address=None)


def _number(value):
    if type(value) not in (int, float, str):
        return None
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, OverflowError):
        return None


def _epoch(item):
    stamp = _number(item.get("gpsTimeStamp"))
    if stamp is None or stamp <= 0:
        return 0
    if stamp > 1e11:
        stamp /= 1000
    return stamp if stamp < 253402271999 else 0


def _coordinates(x, y, *, microdegrees):
    x, y = _number(x), _number(y)
    if x is None or y is None:
        return None
    if microdegrees or abs(x) > 180 or abs(y) > 90:
        x, y = x / 1e6, y / 1e6
    if abs(x) > 180 or abs(y) > 90:
        return None
    lng, lat = round(x, 6), round(y, 6)
    # GCJ-02 车载设备联调中出现过经纬度同时接近原点的占位值。
    # 仅剔除原点附近的小范围，避免猜测单位或用常跑城市中心补点。
    if abs(lng) < 1 and abs(lat) < 1:
        return None
    return lng, lat


def _lonlat(lng, lat):
    return f"{lng:.6f},{lat:.6f}"


def _positions(source, batch):
    if isinstance(source, DemoSource):
        return [_demo_position(v) for v in batch]
    params = {"batchVinRequests": [{"vin": vin, "terminalType": 1} for vin in batch],
              "fields": ["lng02", "lat02", "gpsTimeStamp", "gpsSpeed", "acc"],
              "latest0200Type": "LATEST_0200_INFO"}
    data = _post(source, LOCATION, params)
    if not isinstance(data, list) or any(not isinstance(item, dict) or not _text(item.get("vin")) for item in data):
        raise FleetError("INVALID_LOCATIONS", "位置服务响应格式有误。")
    latest = {}
    for item in data:
        vin = item["vin"].strip().upper()
        if vin in batch and (vin not in latest or _epoch(item) > _epoch(latest[vin])):
            latest[vin] = item
    result = []
    for vin in batch:
        if vin not in latest:
            result.append(_empty(vin, None))
            continue
        item = latest[vin]
        pair = _coordinates(item.get("lng02"), item.get("lat02"), microdegrees=True)
        if not pair:
            result.append(_empty(vin, None, "INVALID_COORDINATES"))
            continue
        stamp, speed, acc = _epoch(item), _number(item.get("gpsSpeed")), _number(item.get("acc"))
        epoch = datetime(1970, 1, 1, 8, tzinfo=BEIJING)
        when = (epoch + timedelta(seconds=stamp)).strftime("%Y-%m-%d %H:%M:%S") if stamp else None
        result.append(dict(_empty(vin, None), status="ok", lng=pair[0], lat=pair[1], time=when,
                           speed=speed if speed is not None and speed >= 0 else None,
                           acc=int(acc) if acc in (0, 1) else None))
    return result


def _address(item):
    ad = item.get("ad") if isinstance(item.get("ad"), dict) else {}
    names = [_text(ad.get(k)) for k in ("prov", "city", "dist")]
    address = _text(item.get("faddr"))
    if not address:
        parts = list(dict.fromkeys(n for n in names if n))
        roads = item.get("roads")
        if isinstance(roads, list) and roads and isinstance(roads[0], dict):
            road = roads[0]
            parts.extend(_text(road.get(k)) or "" for k in ("rnm", "dir"))
            distance = _number(road.get("dis"))
            if distance is not None and distance >= 0:
                parts.append(f"{distance:g}米")
        address = "".join(parts) or None
    return dict(province=names[0], city=names[1], district=names[2], address=address)


def _reverse(source, points):
    data = _post(source, REGEO, {"lonlats": ";".join(points), "road": "true"})
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        return {}
    if len(data) == len(points) and all(item.get("lonlat") in (None, "") for item in data):
        return {p: _address(item) for p, item in zip(points, data, strict=True)}
    result = {}
    for item in data:
        pair = item.get("lonlat")
        if isinstance(pair, str) and pair.count(",") == 1:
            coords = _coordinates(*pair.split(","), microdegrees=False)
            if coords and (point := _lonlat(*coords)) in points:
                result[point] = _address(item)
    return result


async def _parallel(batches, execute):
    shared = iter(batches)

    async def process():
        for item in shared:
            await execute(item)

    await asyncio.gather(*(process() for _ in range(4)))


async def _addresses(source, rows):
    if isinstance(source, DemoSource):
        return
    grouped = {}
    for item in rows.values():
        if item["status"] == "ok":
            grouped.setdefault(_lonlat(item["lng"], item["lat"]), []).append(item)
    points = list(grouped)

    async def attach(batch):
        try:
            matched = await asyncio.get_running_loop().run_in_executor(_POOL, _reverse, source, batch)
        except FleetError:
            return  # 逆地理失败不影响 GPS 位置。
        for point, address in matched.items():
            for item in grouped[point]:
                item.update(address)

    await _parallel((points[i:i + 10] for i in range(0, len(points), 10)), attach)


# 合成样本沿用 DemoSource 的匿名标识，地理点仅用于演示。
_DEMO = [
    ("江苏省", "南京市", "栖霞区", 118.91, 32.12),
    ("江苏省", "常州市", "新北区", 119.97, 31.88),
    ("江苏省", "无锡市", "新吴区", 120.36, 31.51),
    ("江苏省", "苏州市", "吴中区", 120.64, 31.26),
    ("上海市", "上海市", "嘉定区", 121.26, 31.36),
    ("浙江省", "杭州市", "钱塘区", 120.38, 30.31),
]


DEMO_VINS = tuple(f"TSTFLEET{i:09d}" for i in range(1, 7))


def _demo_number(vin):
    if vin in DEMO_VINS:
        return DEMO_VINS.index(vin)
    return int(vin[-1]) if re.fullmatch(r"demo-[0-5]", vin.lower()) else None


def _demo_position(vin):
    i = _demo_number(vin)
    if i is None:
        return _empty(vin, None)
    prov, city, dist, lng, lat = _DEMO[i]
    stamp = datetime.now(BEIJING) - timedelta(minutes=(5, 16, 18, 1500, 32, 9)[i])
    return dict(_empty(vin, None), status="ok", time=stamp.strftime("%Y-%m-%d %H:%M:%S"),
                lng=lng, lat=lat, province=prov, city=city, district=dist, address=city + dist,
                speed=(0, 67, 23, 0, 58, 0)[i], acc=(0, 1, 1, 0, 1, 1)[i])


def _demo_route(vin, month):
    i = _demo_number(vin)
    if i is None or month not in ("202509", "202510", "202511"):
        return {}
    route = [(0, 1, 4), (1, 3, 4), (2, 3, 4), (0, 1, 2), (4, 3), (5, 4, 3)][i]
    cities = [_DEMO[j][1] for j in route]
    return {"routeType": "非固定路线" if i in (2, 5) else "固定路线", "cities": cities,
            "cityStays": [{"city": c, "stayDurationSeconds": 3600 * (50 + i * 2 - j * 14)}
                          for j, c in enumerate(cities)]}


def _card(name, description):
    # VIN、位置和城市明细只在本次运行对象中保留，不进入框架消息、检查点或日志。
    return WorkflowCard(id=name, name=name, version="1.0.0", description=description, input_params={
        "type": "object", "properties": {"requested": {"type": "integer"}},
        "required": ["requested"], "additionalProperties": False,
    })


POSITIONS = _card("vehicle_last_positions", "按已核验车队车辆集合分批查询末次位置")
CITIES = _card("vehicle_frequent_cities", "按 VIN 和结束月份查询常跑城市及各城市停留秒数")


class _Node(WorkflowComponent):
    def __init__(self, execute):
        super().__init__()
        self.execute = execute

    async def invoke(self, inputs, session, context=None):
        return await self.execute(inputs)


class _GeoRun:
    def __init__(self, source, vins, month, trace):
        self.month, self.source = month, source
        self.card = POSITIONS if month is None else CITIES
        self.trace = trace or (lambda *_: None)
        if not isinstance(vins, list) or any(not isinstance(v, str) for v in vins):
            raise FleetError("INVALID_VIN", "车辆标识格式无效，请核对查询范围。")
        self.vins = list(dict.fromkeys(vins))
        self.rows = {}
        for v in self.vins:
            valid = _demo_number(v) is not None if isinstance(source, DemoSource) else VIN.fullmatch(v)
            if not valid:
                self.rows[v] = _empty(v, month, "INVALID_VIN")

    async def fetch(self, inputs):
        name, requested = self.card.name, len(self.vins)
        self.trace("geo_workflow", {"name": name, "requested": requested})
        size = POSITION_BATCH if self.month is None else 1
        valid_vins = [v for v in self.vins if v not in self.rows]
        batches = (valid_vins[i:i + size] for i in range(0, len(valid_vins), size))
        loop = asyncio.get_running_loop()

        async def worker(batch):
            try:
                if self.month is None:
                    result = await loop.run_in_executor(_POOL, _positions, self.source, batch)
                else:
                    result = [await loop.run_in_executor(_POOL, _route, self.source, batch[0], self.month)]
            except FleetError as exc:
                result = [_empty(vin, self.month, exc.code) for vin in batch]
            self.rows.update((r["vin"], r) for r in result)
            self.trace("geo_progress", {"name": name, "completed": len(self.rows), "requested": requested})

        # 有界并发，不为大车队一次性创建成千上万个任务。总时限保留已返回车辆。
        try:
            async with asyncio.timeout(60):
                await _parallel(batches, worker)
                if self.month is None:
                    await _addresses(self.source, self.rows)
        except TimeoutError:
            for vin in self.vins:
                if vin not in self.rows:
                    self.rows[vin] = _empty(vin, self.month, "TIMEOUT")
        return {"received": len(self.rows)}

    async def reconcile(self, inputs):
        counts = Counter(row["status"] for row in self.rows.values())
        stats = {k: counts[k] for k in ("ok", "missing", "error")}
        valid = (set(self.vins) == self.rows.keys() and inputs["received"] == len(self.vins) == sum(stats.values()))
        return {"valid": valid, "stats": stats}

    async def run(self):
        graph = Workflow(self.card)
        graph.set_start_comp("start", Start(), inputs_schema={"requested": "${requested}"})
        graph.add_workflow_comp("fetch", _Node(self.fetch), inputs_schema={"requested": "${start.requested}"},
                                timeout=70)
        graph.add_workflow_comp("reconcile", _Node(self.reconcile), inputs_schema={"received": "${fetch.received}"})
        graph.set_end_comp("end", End(), inputs_schema={"valid": "${reconcile.valid}", "stats": "${reconcile.stats}"})
        graph.add_connection("start", "fetch")
        graph.add_connection("fetch", "reconcile")
        graph.add_connection("reconcile", "end")
        try:
            reply = await graph.invoke({"requested": len(self.vins)}, create_workflow_session())
            final = reply.result.get("output") if isinstance(reply.result, dict) else None
            if not isinstance(final, dict) or final.get("valid") is not True:
                raise FleetError("GEO_OUTPUT", "车辆查询结果与请求范围不一致。")
            self.trace("geo_result", {"name": self.card.name, **final["stats"]})
            return [self.rows[v] for v in self.vins]
        finally:
            self.rows.clear()
            self.vins.clear()


async def query_positions(source, vins: list[str], trace=None):
    return await _GeoRun(source, vins, None, trace).run()


async def query_cities(source, vins: list[str], month: str, trace=None):
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}(?:0[1-9]|1[0-2])", month) or (
            month.startswith("0000") or month >= datetime.now(BEIJING).strftime("%Y%m")):
        raise FleetError("INVALID_MONTH", "请选择一个已结束的自然月，格式 YYYYMM。")
    return await _GeoRun(source, vins, month, trace).run()
