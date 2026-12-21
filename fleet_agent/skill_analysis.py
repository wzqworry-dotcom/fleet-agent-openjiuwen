"""移植自钉钉 fleet-direct 1.6.2 scripts/analysis.py，按有效月份等权计算。"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import re

METRICS = {
    'teamAvgMileage1d': ('日均里程', 'km', True),
    'teamAvgMileage12m': ('近12个月平均里程', 'km（源口径）', False),
    'teamOperationDayAvg1m': ('车均运营天数', '天', True),
    'teamEnergy100km1m': ('当月百公里能耗', '源单位', True),
    'teamEnergy100km12m': ('近12个月百公里能耗', '源单位', False),
    'teamMileageMomPct': ('里程环比变化率', '%', False),
    'teamOperationDaysMomPct': ('运营天数环比变化率', '%', False),
    'teamLowOperationRatioPct': ('低运营车辆占比', '%', True),
    'teamLowOperationChangePp': ('低运营占比变化', 'pp', False),
}
AVERAGES = [k for k, v in METRICS.items() if v[2]]
IDENTITY = ['mt', 'vin', 'teamId', 'teamName', 'carType', 'energyType']
MONTH = re.compile(r'^[0-9]{4}(0[1-9]|1[0-2])$')

def clean_text(v):
    if v is None or isinstance(v, (dict, list, bool)):
        return ''
    return str(v).strip()

def number(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return 'null', None
    if isinstance(v, (bool, dict, list)):
        return 'invalid', None
    # Most team* values repeat for many VINs. Cache conversion of their
    # scalar representation, including failures, with bounded memory.
    return _parse_number(str(v).strip())

@lru_cache(maxsize=4096)
def _parse_number(text):
    try:
        d = Decimal(text)
        if not d.is_finite() or not -Decimal('1e100') < d < Decimal('1e100'):
            return 'invalid', None
        return 'valid', d
    except (InvalidOperation, ValueError):
        return 'invalid', None

def numeric_output(d):
    return float(d) if d is not None else None

def analyze(payload, team_name=None, month_list=None):
    name, months, total = payload["teamName"], payload["monthList"], payload["totalRecords"]
    rows = sorted(payload["rows"], key=lambda r: (r["mt"],r["vin"]))
    if (not payload["complete"] or total != len(rows) or total != payload["expectedCount"]
            or total != payload["actualCount"] or team_name != name or month_list != months):
        raise ValueError("不完整的分页结果")
    bins = defaultdict(lambda: defaultdict(list))
    issues = []
    unassigned = 0
    def issue(code, mt, key, field, message):
        issues.append({'code': code, 'mt': mt, 'teamId': key[0], 'carType': key[1],
                       'energyType': key[2], 'field': field, 'message': message})
    for row in rows:
        mt = clean_text(row['mt'])
        key = tuple(clean_text(row.get(k)) for k in ('teamId', 'carType', 'energyType'))
        if not all(key):
            unassigned += 1
            issue('MISSING_GROUP_KEY', mt, key, '', '缺少分组维度，明细保留但不纳入车队指标统计。')
            continue
        bins[key][mt].append(row)
    groups = []
    for key, by_month in sorted(bins.items()):
        monthly = []
        for mt in months:
            source = by_month.get(mt, [])
            values = {}
            if not source:
                issue('NO_GROUP_MONTH_ROWS', mt, key, '', '该分组本月没有返回记录，指标留空')
            for field in METRICS:
                states = [number(row.get(field)) for row in source]
                if field == 'teamLowOperationRatioPct':
                    states = [('invalid', None) if status == 'valid' and not Decimal(0) <= v <= Decimal(100) else (status, v) for status, v in states]
                distinct = {v for status, v in states if status == 'valid'}
                bad = sum(status == 'invalid' for status, _ in states)
                nulls = sum(status == 'null' for status, _ in states)
                value = None
                if bad:
                    issue('INVALID_METRIC', mt, key, field, f'{bad} 条非法数值（含非有限数或越界占比）；该组月指标留空')
                if len(distinct) > 1:
                    # Never select first value or average conflicting aggregates.
                    vals = ', '.join(str(v) for v in sorted(distinct)[:8])
                    issue('CONFLICTING_TEAM_METRIC', mt, key, field, f'同组同月有 {len(distinct)} 个不同值（最多展示8个），包括 {vals}。该项留空待核实。')
                if not bad and len(distinct) == 1:
                    value = next(iter(distinct))
                    if nulls:
                        issue('PARTIAL_NULL', mt, key, field, f'{nulls}/{len(source)} 条为空，使用唯一非空值')
                elif source and not distinct and not bad:
                    issue('ALL_NULL', mt, key, field, '本组本月指标全部为空')
                values[field] = numeric_output(value)
            monthly.append({'mt': mt, 'returnedVehicleCount': len(source), **values})
        stats = statistics(monthly, months)
        groups.append({'teamId': key[0], 'teamName': name, 'carType': key[1], 'energyType': key[2],
                       'monthsWithRows': sum(m['returnedVehicleCount'] > 0 for m in monthly),
                       'returnedRows': sum(m['returnedVehicleCount'] for m in monthly),
                       'monthly': monthly, 'stats': stats})
    observed_months = {clean_text(r['mt']) for r in rows}
    missing = [m for m in months if m not in observed_months]
    for mt in missing:
        issue('NO_MONTH_ROWS', mt, ('','',''), '', '该请求月份没有任何返回记录；不能解释为零运营')
    summary = {'schemaVersion': '1.0', 'teamName': name, 'monthList': months, 'totalRecords': total,
               'complete': True, 'groupCount': len(groups), 'unassignedRows': unassigned,
               'missingMonths': missing, 'issueCount': len(issues), 'groups': groups,
               'qualityIssues': issues,
               'scope': 'team* only; grouped by mt + teamId + carType + energyType; monthly arithmetic means of valid months'}
    return summary, rows


def statistics(monthly, months):
    stats = {}
    for field in METRICS:
        valid = [(r['mt'], Decimal(str(r[field]))) for r in monthly if r[field] is not None]
        s = {'validMonths': len(valid), 'requestedMonths': len(months),
             'latestMonth': months[-1], 'latestValue': monthly[-1][field],
             'firstMonth': months[0], 'firstValue': monthly[0][field],
             'minValue': None, 'minMonths': [], 'maxValue': None, 'maxMonths': [],
             'firstLastDelta': None}
        if field in AVERAGES:
            s['monthlyArithmeticMean'] = None
        if valid:
            lo, hi = min(v for _, v in valid), max(v for _, v in valid)
            s.update(minValue=float(lo), minMonths=[m for m, v in valid if v == lo],
                     maxValue=float(hi), maxMonths=[m for m, v in valid if v == hi])
            if field in AVERAGES:
                s['monthlyArithmeticMean'] = float(sum(v for _, v in valid) / len(valid))
            if s['firstValue'] is not None and s['latestValue'] is not None and len(months) > 1:
                s['firstLastDelta'] = float(Decimal(str(s['latestValue'])) - Decimal(str(s['firstValue'])))
        stats[field] = s
    return stats
