"""车队单月和多月查询的 HTTP 适配与逐页完整性校验。"""

import json
import re
import socket
import ssl
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class FleetError(Exception):
    """可向调用方展示的错误，不包含接口地址、请求参数或原始响应。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_GROUP_METRICS = (
    "avgMileage1d", "avgMileage12m", "operationDayAvg1m", "energy100km1m",
    "energy100km12m", "mileageMomPct", "operationDaysMomPct",
    "lowOperationRatioPct", "lowOperationChangePp",
)
_METRICS = set(_GROUP_METRICS) | {
    prefix + name[0].upper() + name[1:]
    for prefix in ("team", "dealer")
    for name in _GROUP_METRICS
} | {
    "vehicleAvgMileage1d", "vehicleAvgMileage12m", "vehicleOperationDayCnt1m",
    "vehicleEnergy100km1m", "vehicleEnergy100km12m",
    "vehicleMileageMomPct", "vehicleOperationDaysMomPct",
}


def _check_url(value: str, *, allow_path: bool = False) -> None:
    try:
        if (not isinstance(value, str) or not value.isascii() or not value.isprintable()
                or any(ch in value for ch in ("?", "#", "\\", " "))):
            raise ValueError
        if allow_path and value.startswith("/") and not value.startswith("//"):
            return
        parts = urlsplit(value)
        if (not parts.hostname or parts.username is not None or parts.password is not None
                or parts.port == 0 or parts.netloc.endswith(":")):
            raise ValueError
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOOPBACK):
            raise ValueError
    except ValueError:
        raise FleetError("CONFIG_INVALID", "请配置不含凭证或查询参数的 HTTPS 接口，本机测试可用 HTTP。") from None


def _compact(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _decode(raw: bytes) -> dict:
    try:
        reply = json.loads(raw)
        for _ in range(5):
            if isinstance(reply, str):
                reply = json.loads(reply)
            elif isinstance(reply, dict) and "code" not in reply:
                wrapped = next((reply.get(k) for k in ("body", "content", "rawContent") if reply.get(k)), None)
                if wrapped is None:
                    break
                reply = wrapped
            else:
                break
        if not isinstance(reply, dict):
            raise FleetError("INVALID_RESPONSE", "接口应返回 JSON 对象。")
        code = str(reply.get("code", ""))
        if code != "200" or reply.get("success") is False:
            message = str(reply.get("message") or reply.get("msg") or "")
            if "数据未处理完成" in message:
                raise FleetError("DATA_NOT_READY", "所选月份的数据尚未处理完成，请稍后重试。")
            suffix = "_" + code if re.fullmatch(r"[0-9]{1,9}", code) else ""
            raise FleetError("API_ERROR" + suffix, "车队运营查询失败，请核对接口业务状态。")
        data = reply.get("data")
        if isinstance(data, str):
            data = json.loads(data)
    except (ValueError, RecursionError):
        raise FleetError("INVALID_JSON", "车队运营接口响应无法按 JSON 解析。") from None
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise FleetError("INVALID_DATA", "接口响应缺少 data.rows 数组。")
    return data


class Source:
    """直连发送 JSON 参数，转发模式将同一组参数编码到 params 字符串。"""

    SINGLE_MONTH_SIZE = 20

    def __init__(self, url: str, page_size: int = 30, forward_uri: str | None = None):
        _check_url(url)
        if forward_uri is not None:
            _check_url(forward_uri, allow_path=True)
        if type(page_size) is not int or not 5 <= page_size <= 30:
            raise FleetError("CONFIG_INVALID", "每页条数须为 5 至 30 之间的整数。")
        self.url = url
        self.page_size = page_size
        self.forward_uri = forward_uri
        local = urlsplit(url).hostname in _LOOPBACK
        self._opener = build_opener(_NoRedirect(), ProxyHandler({}) if local else ProxyHandler())

    def uses_single_month(self, months: list[str]) -> bool:
        """只为钉钉已验证的车队转发接口选用单月协议。"""
        return self.forward_uri == "/al/flc/driveAgg/getVehicleOperationByUserAndMonth" and len(months) == 1

    def fetch(self, team: str, months: list[str], page: int) -> dict:
        if type(page) is not int or page < 1:
            raise FleetError("INVALID_PAGING", "请求页码必须为正整数。")
        if self.uses_single_month(months):
            body = {"teamName": team, "mt": months[0], "pageSize": self.SINGLE_MONTH_SIZE, "pageNum": page}
        else:
            body = {"teamName": team, "monthList": months, "pageSize": self.page_size, "pageNum": page}
        if self.forward_uri is not None:
            # 钉钉联调网关使用相对路径 uri，完整地址转发网关使用 url。
            field = "uri" if self.forward_uri.startswith("/") else "url"
            body = {field: self.forward_uri, "method": "POST", "params": _compact(body)}
        request = Request(self.url, data=_compact(body).encode("utf-8"),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self._opener.open(request, timeout=25) as response:
                if response.status != 200:
                    raise FleetError(f"HTTP_{response.status}", "车队运营服务返回异常状态。")
                raw = response.read()
        except HTTPError as exc:
            exc.close()
            msg = "请配置最终接口地址，禁止自动重定向。" if 300 <= exc.code < 400 else "请检查服务状态及访问权限。"
            raise FleetError(f"HTTP_{exc.code}", msg) from None
        except (URLError, OSError, HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, socket.gaierror):
                raise FleetError("DNS_FAILED", "无法解析车队运营服务域名。") from None
            if isinstance(reason, ssl.SSLError):
                raise FleetError("TLS_FAILED", "HTTPS 连接失败，请检查证书与域名。") from None
            if isinstance(reason, TimeoutError):
                raise FleetError("TIMEOUT", "车队运营服务请求超时。") from None
            raise FleetError("CONNECTION_FAILED", "无法连接车队运营服务。") from None
        return _decode(raw)


def _integer(data: dict, name: str) -> int:
    value = data.get(name)
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,15}", str(value)):
        raise FleetError("INVALID_PAGING", f"分页字段 data.{name} 必须为非负整数。")
    return int(value)


def validate_page(
    data: dict, team: str, months: list[str], page: int, size: int,
    total: int | None, seen: set[tuple[str, str]],
) -> tuple[int, list[dict]]:
    """核验一页并返回总记录数和全字段明细。整页通过后才将月份、VIN 组合写入 seen。"""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise FleetError("INVALID_DATA", "接口响应缺少 data.rows 数组。")
    if type(page) is not int or page < 1 or type(size) is not int or size < 1:
        raise FleetError("INVALID_PAGING", "请求页码和每页条数必须为正整数。")
    count = _integer(data, "records")
    if total is not None and count != total:
        raise FleetError("TOTAL_CHANGED", "分页期间总记录数发生变化，请重试。")
    pages = (count + size - 1) // size
    if page > max(1, pages) or ("current" in data and _integer(data, "current") != page):
        raise FleetError("PAGE_MISMATCH", "返回的页码与请求页码不一致或超出范围。")
    if "pages" in data and _integer(data, "pages") not in ((pages,) if count else (0, 1)):
        raise FleetError("PAGES_MISMATCH", "总页数与总记录数不一致。")
    if "size" in data and _integer(data, "size") != size:
        raise FleetError("SIZE_MISMATCH", "接口实际每页条数与请求不一致。")
    if "hasNext" in data:
        flag = data["hasNext"]
        if isinstance(flag, str):
            flag = {"true": True, "false": False}.get(flag.strip().lower())
        if flag is not (page < pages):
            raise FleetError("HAS_NEXT_MISMATCH", "下一页标志与总记录数及当前页码不一致。")
    if len(data["rows"]) != min(size, count - (page - 1) * size):
        raise FleetError("PAGE_INCOMPLETE", "本页明细数与预期不符，无法生成完整汇总。")

    rows = []
    keys = set()
    for row in data["rows"]:
        if not isinstance(row, dict):
            raise FleetError("INVALID_ROW", "车辆明细必须是对象。")
        mt, vin = str(row.get("mt", "")).strip(), row.get("vin")
        if mt not in months or not isinstance(vin, str) or not vin.strip():
            raise FleetError("INVALID_ROW", "明细月份超出查询范围或 VIN 缺失。")
        if not isinstance(row.get("teamName"), str) or row["teamName"].strip() != team:
            raise FleetError("TEAM_MISMATCH", "明细车队名称缺失或与本次查询不一致。")
        key = (mt, vin.strip())
        if key in seen or key in keys:
            raise FleetError("DUPLICATE_ROW", "同一个月出现重复车辆记录，请检查分页排序。")
        if _METRICS.isdisjoint(row):
            raise FleetError("METRICS_MISSING", "明细未包含车辆运营指标字段。")
        keys.add(key)
        item = dict(row, mt=mt, vin=key[1], teamName=team)
        if item.get("teamId") is not None:
            item["teamId"] = str(item["teamId"])
        rows.append(item)
    seen.update(keys)
    return count, rows
