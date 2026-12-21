"""本地模式仅解析可明确识别的车队与月份，不调用外部服务。"""
import re
from datetime import date

_CN = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")
_NUM = r"(?:[0-9]{1,2}|[一二三四五六七八九十两]{1,3})"
_YEAR = r"(?:[0-9]{4}|[0-9]{2})年|今年|去年|前年"
_MONTH = re.compile(
    rf"(?<![0-9])(?:(?P<compact>[0-9]{{6}})(?![0-9])|"
    rf"(?:(?P<year>{_YEAR})的?)?(?P<month>{_NUM})(?:月份?|(?=[到至~～])))"
)
_RECENT = re.compile(rf"(?:最近|近|过去)(?P<n>{_NUM})个月")
_APPEND = re.compile(r"加上|再加|加入|追加|补上")
_SAME_TIME = re.compile(r"(?:去年|上年)同期")
_COMPARE_PREV = re.compile(r"(?:和|跟|与|及|比|较|对照|加上)上个?月|上个?月(?:相比|比呢|差距|差多少)")
_COMPARE_YEAR = re.compile(r"(?:和|跟|与|及|比|较|对照|加上)(?:去年|上年)同期|(?:去年|上年)同期(?:相比|比|对比|差距|差多少)")
_PREFIX = re.compile(
    r"^(?:(?:我想要|我需要|我想|能不能|能否|可以|请|麻烦|帮忙|帮我|给我|为我|再|重新|查询|查查|查|看看|查看|看|分析|对比|比较|对标|"
    r"[和跟与]?全网(?:平均水平)?(?:对标|相比|对比|比较)|了解|一下|下|生成|出一份|一份|切换为|切换到|换成|换到|改为|改成|改查|"
    r"(?:结合|根据|基于)(?:上面|上次|刚才|之前|以上|前面)的?(?:数据|查询结果|对标结果|结果|分析)?|"
    r"做一次|做一份|做个|做|综合诊断|诊断|这几个月的|车队名称是|车队是|的|从|对|把|给|是)\s*)+"
)
_DIAGNOSIS = re.compile(r"诊断|体检|综合(?:运营|分析|报告)|整改|改进建议|优化建议|Excel|运营报表", re.I)
_NETWORK = re.compile(r"全网|对标|落后|领先")
_REPORT = re.compile(r"月报|运营(?:情况|报告|趋势|分析|数据)|重新查询|环比")
_ALL = re.compile(r"全部|综合|所有指标|各项|整体")
_METRICS = {
    "dailyKm": re.compile(r"里程|公里数"),
    "days": re.compile(r"(?:运营|营运|出勤|开工)天数|运营日数"),
    "energy1m": re.compile(r"能耗|油耗|电耗|耗油|耗电"),
    "lowPct": re.compile(r"低运营|低活跃占比"),
}
_LIMIT = 24


def local_intent(messages, previous_tool="", metric="all"):
    """仅供本机模拟服务选择工具。切换车队、月份或指标时继承上一轮意图。"""
    benchmark = previous_tool == "fleet_network_benchmark"
    diagnosis = previous_tool == "fleet_diagnosis"
    for text in messages:
        if _DIAGNOSIS.search(text):
            diagnosis, benchmark = True, False
        elif re.search(r"(?:不用|无需|不再|取消|不要)(?:全网|对标)", text):
            diagnosis = False
            benchmark = False
        elif _NETWORK.search(text):
            diagnosis, benchmark = False, True
        elif _REPORT.search(text):
            diagnosis, benchmark = False, False
        requested = [key for key, pattern in _METRICS.items() if pattern.search(text)]
        if not benchmark or len(requested) > 1 or (not requested and _ALL.search(text)):
            metric = "all"
        elif requested:
            metric = requested[0]
    if diagnosis:
        return "fleet_diagnosis", None
    return ("fleet_network_benchmark", metric) if benchmark else ("fleet_monthly_comparison", None)


def _team(text):
    quoted = re.findall(r"""[“「『"']([^”」』"']+)[”」』"']""", text)
    if len(quoted) == 1 and not _MONTH.search(quoted[0]):
        return quoted[0].strip()
    text = _MONTH.sub("，", _RECENT.sub("，", text))
    names = []
    for match in re.finditer(r"[^，,。！？?!：:；;、]*?车队", text):
        name = _PREFIX.sub("", match.group().strip())
        if not re.fullmatch(r"(?:刚才|之前|上次)?(?:这|那|该|本|同一|哪|当前|我们|上个|原来)?[个支家]?的?车队", name):
            names.append(name)
    if len(names) > 1:
        raise ValueError("请一次指定一个车队，并用引号标明完整名称。")
    return names[0] if names else None


def _number(token):
    if token.isdigit():
        return int(token)
    token = token.replace("两", "二")
    return _CN.index(token) if token in _CN else 0


def _year(token, today):
    if token in ("今年", "去年", "前年"):
        return today.year - ("今年", "去年", "前年").index(token)
    return int(token[:-1]) + (2000 if len(token) == 3 else 0)


def _months(text, today, year_hint):
    # 月份用 year * 12 + month - 1 编号，跨年无需特殊分支。
    current = today.year * 12 + today.month - 1
    if "本月" in text or "这个月" in text:
        raise ValueError("仅支持已结束的自然月，请重新指定年月。")
    recent = _RECENT.search(text)
    if recent:
        n = _number(recent["n"])
        if not 1 <= n <= _LIMIT or _MONTH.search(text):
            raise ValueError("请指定最近 1 至 24 个已结束月份，或列出具体年月。")
        return list(range(current - n, current))
    # “上个月”相对今天，“比上个月”相对所选基准月，留给 _select_months 计算。
    if re.search(r"上个?月", text) and not _MONTH.search(text) and not _COMPARE_PREV.search(text):
        return [current - 1]
    months = set()
    previous = None
    end = 0
    for match in _MONTH.finditer(text):
        if compact := match["compact"]:
            year_hint, month = int(compact[:4]), int(compact[4:])
        else:
            if match["year"]:
                year_hint = _year(match["year"], today)
            month = _number(match["month"])
        if year_hint is None:
            raise ValueError("请补充查询年份，例如 2026 年。")
        value = year_hint * 12 + month - 1
        if not 1 <= month <= 12 or year_hint < 1 or value >= current:
            raise ValueError("请指定有效且已结束的自然月，格式为 YYYYMM。")
        if previous is not None and re.fullmatch(r"(?:至|到|[-—~～])", text[end:match.start()]):
            if value < previous:
                raise ValueError("结束月早于开始月，跨年时请写明两个年份。")
            if value - previous >= _LIMIT:
                raise ValueError("一次最多查询 24 个月，请缩短月份范围。")
            months.update(range(previous, value + 1))
        months.add(value)
        previous, end = value, match.end()
    if len(months) > _LIMIT:
        raise ValueError("一次最多查询 24 个月，请缩短月份范围。")
    return sorted(months)


def _relative(text):
    """返回相对月份请求的偏移量及是否同时保留基准期。单问环比不扩月。"""
    if _SAME_TIME.search(text):
        return 12, bool(_COMPARE_YEAR.search(text))
    if _COMPARE_PREV.search(text):
        return 1, True
    return None


def _select_months(text, today, year, prior, relative):
    selected = set(_months(text, today, year))
    if relative:
        offset, compare = relative
        if not selected:
            selected.update(prior)
        if not selected or (offset == 1 and len(selected) != 1):
            raise ValueError("请指定一个基准月份，例如 2026 年 9 月。")
        shifted = {m - offset for m in selected}
        if min(shifted) < 12:
            raise ValueError("比较月份超出有效范围，请重新指定年月。")
        selected = selected | shifted if compare else shifted
    elif _APPEND.search(text):
        selected.update(prior)
    if len(selected) > _LIMIT:
        raise ValueError("一次最多查询 24 个月，请缩短月份范围。")
    return sorted(selected)


def parse(messages: list[str], today: date, *, previous=None) -> tuple[dict | None, str]:
    """messages 仅含用户消息，允许下一轮补充车队名、月份或年份。"""
    if not messages or not messages[-1].strip():
        return None, "请提供完整车队名称和查询月份。"
    team, months, year, pending = None, [], None, ""
    comparison = None
    if previous:
        team = previous["team_name"]
        prior_months = previous["monthList"]
        months = _months(prior_months if isinstance(prior_months, str) else ",".join(prior_months), today, None)
        years = {m // 12 for m in months}
        year = next(iter(years)) if len(years) == 1 else None
    for index, message in enumerate(messages):
        text = re.sub(r"(?<=[0-9]{6})\s+(?=[0-9]{6})", ",", message)
        text = re.sub(r"\s+", "", text)
        text = re.sub(r"(?<![0-9])([0-9]{4})[-/]([0-9]{2})(?![0-9])", r"\1\2", text)
        try:
            name = _team(message)
            if name:
                team = name
            if re.fullmatch(_YEAR, text) or re.fullmatch(r"[0-9]{4}", text):
                year = _year(text + "年" if text.isdigit() else text, today)
                text = pending
            if _MONTH.search(text) or _RECENT.search(text) or re.search(r"上个?月|本月|这个月", text) or _SAME_TIME.search(text):
                previous_months, months, pending = months, [], text
                comparison = _relative(text) or comparison
                months = _select_months(text, today, year, previous_months, comparison)
                years = {m // 12 for m in months}
                year = next(iter(years)) if len(years) == 1 else None
                pending = ""
                comparison = None
            elif not name and index == len(messages) - 1:
                if not any(p.search(text) for p in (_NETWORK, _REPORT, _ALL, _DIAGNOSIS, *_METRICS.values())):
                    return None, "请指定车队全名和月份，例如“联调测试一车队 2026 年 9 月至 11 月”。"
        except ValueError as exc:
            if index == len(messages) - 1:
                return None, str(exc)
    if not team:
        return None, "请提供完整车队名称，可用引号标明。"
    if not months:
        return None, "请指定查询年月，例如 2026 年 9 月至 11 月。"
    return {"team_name": team, "monthList": [f"{m // 12:04d}{m % 12 + 1:02d}" for m in months]}, ""
