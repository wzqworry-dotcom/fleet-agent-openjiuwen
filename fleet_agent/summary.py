"""移植自钉钉「查询车队多月运营数据对比」第 11 步。只接收完整分页数据。"""
import calendar
import math
from collections import defaultdict

from .source import FleetError

# 输出简称、单车列后缀、群体列名（全网用原名，车队、经销商加前缀）
MEASURES = (
    ('dailyKm', 'AvgMileage1d', 'avgMileage1d'),
    ('monthlyKm12m', 'AvgMileage12m', 'avgMileage12m'),
    ('days', 'OperationDayCnt1m', 'operationDayAvg1m'),
    ('energy1m', 'Energy100km1m', 'energy100km1m'),
    ('energy12m', 'Energy100km12m', 'energy100km12m'),
)
BENCH = [(k, col) for k, _, col in MEASURES] + [
    ('dailyKmMomPct', 'mileageMomPct'), ('daysMomPct', 'operationDaysMomPct'),
    ('lowPct', 'lowOperationRatioPct'), ('lowChangePp', 'lowOperationChangePp')
]


def identifier(x):
    if x is None:
        return ''
    if not isinstance(x, str):
        raise FleetError('INVALID_ID', '标识符和分类字段必须为文本。')
    return x.strip()


def number(row, key):
    x = row.get(key)
    if x is None or x == '':
        return None
    try:
        if not isinstance(x, bool) and math.isfinite(value := float(x)):
            return value
    except (TypeError, ValueError, OverflowError):
        pass
    raise FleetError('INVALID_VALUE', '数值无效：' + key)


def previous(mt):
    y, m = int(mt[:4]), int(mt[4:])
    return '%04d12' % (y - 1) if m == 1 else '%04d%02d' % (y, m - 1)


def benchmark(rows, prefix):
    # 同组群体值重复时只引用一次，冲突时保留冲突标识，不能平均。
    result, conflicts = {}, []
    for k, col in BENCH:
        key = prefix + col[0].upper() + col[1:] if prefix else col
        try:
            values = {number(row, key) for row in rows}
        except FleetError:
            # 与 fleet-direct 的独立指标校验一致，坏的车队基准不能污染其他有效项。
            if prefix != 'team':
                raise
            conflicts.append(k)
            continue
        values.discard(None)
        if len(values) == 1:
            result[k] = values.pop()
        elif values:
            conflicts.append(k)
    result['conflicts'] = ','.join(conflicts)
    return result


def coverage(rows):
    days = [number(r, 'vehicleOperationDayCnt1m') for r in rows]
    ids = [identifier(r.get('teamId')) for r in rows]
    return {
        'vinCount': len(rows), 'teamIdCount': len(set(ids) - {''}),
        'unmappedVins': ids.count(''), 'zeroDays': days.count(0),
        'days1to9': sum(d is not None and 1 <= d < 10 for d in days),
        'days10Plus': sum(d is not None and d >= 10 for d in days),
        'unknownDays': days.count(None)
    }


def sample_means(rows):
    means, valid = {}, {}
    for k, suffix, _ in MEASURES:
        values = [number(r, 'vehicle' + suffix) for r in rows]
        values = [v for v in values if v is not None]
        valid[k] = len(values)
        if values:
            means[k] = math.fsum(values) / len(values)
    return means, valid


def summarize(payload: dict, dealer_code: str = '') -> dict:
    rows, months = payload['rows'], payload['monthList']
    if (payload.get('complete') is not True or payload.get('hasNext', False) is not False
            or any(payload.get(k) != len(rows) for k in ('expectedCount', 'actualCount', 'totalRecords'))):
        raise FleetError('INCOMPLETE_RESULT', '分页未完成或处理数与明细条数不符。')

    dealer = identifier(dealer_code)
    by_month = {m: [] for m in months}
    segments, teams, dealers = defaultdict(list), defaultdict(list), defaultdict(list)
    vins, seen = set(), set()
    for row in rows:
        mt, vin = row['mt'], identifier(row.get('vin'))
        car, energy = identifier(row.get('carType')), identifier(row.get('energyType'))
        if mt not in by_month or not vin or not car or not energy:
            raise FleetError('INVALID_ROW', '明细月份、VIN、车型或能源分类无效。')
        if (mt, vin) in seen:
            raise FleetError('DUPLICATE_ROW', '同月同 VIN 重复，请检查分页。')
        seen.add((mt, vin))
        vins.add(vin)
        days = number(row, 'vehicleOperationDayCnt1m')
        if days is not None:
            if not days.is_integer() or not 0 <= days <= calendar.monthrange(int(mt[:4]), int(mt[4:]))[1]:
                raise FleetError('INVALID_DAYS', mt + ' 运营天数异常。')
            if days == 0 and number(row, 'vehicleAvgMileage1d') is not None:
                raise FleetError('ZERO_DAY_MILEAGE', mt + ' 零运营日的日均运营里程应为空。')
        key = (mt, car, energy)
        by_month[mt].append(row)
        segments[key].append(row)
        team = identifier(row.get('teamId'))
        if team:
            teams[key + (team,)].append(row)
        if dealer and identifier(row.get('dealerCode')) == dealer:
            dealers[key].append(row)

    monthly = [dict(mt=m, previousMt=previous(m), **coverage(by_month[m])) for m in months]
    groups, raw = [], {}
    for (mt, car, energy), part in sorted(segments.items()):
        means, n = sample_means(part)
        raw[mt, car, energy] = means
        prior = raw.get((previous(mt), car, energy), {})
        # 使用未舍入的样本均值，严格对比自然上月，不推算官方环比百分数。
        change = {k: round(v - prior[k], 4) for k, v in means.items() if k in prior}
        groups.append({
            'mt': mt, 'carType': car, 'energyType': energy, **coverage(part),
            'sampleMean': {k: round(v, 4) for k, v in means.items()},
            'validN': n, 'sampleDeltaVsPrevious': change,
            'network': benchmark(part, '')
        })

    team_refs = [
        dict(mt=mt, carType=car, energyType=energy, teamId=team,
             matchedVins=len(part), metrics=benchmark(part, 'team'))
        for (mt, car, energy, team), part in sorted(teams.items())
    ]
    dealer_refs = [
        dict(mt=mt, carType=car, energyType=energy, dealerCode=dealer,
             matchedVins=len(part), metrics=benchmark(part, 'dealer'))
        for (mt, car, energy), part in sorted(dealers.items())
    ]
    count = sum(g['vinCount'] for g in groups)
    if count != len(rows) or sum(m['vinCount'] for m in monthly) != count:
        raise FleetError('COUNT_MISMATCH', '分组汇总条数不符。')
    return {
        'teamName': payload['teamName'], 'monthList': months,
        'complete': True, 'expectedRecords': payload['expectedCount'],
        'processedRecords': count, 'distinctVins': len(vins),
        'monthly': monthly, 'groups': groups,
        'teamBenchmarks': team_refs, 'dealerCodeRequested': dealer, 'dealerBenchmarks': dealer_refs,
        'groupCount': len(groups), 'teamBenchmarkCount': len(team_refs),
        'dealerBenchmarkCount': len(dealer_refs),
        'notes': '仅统计查询命中明细。各指标按 validN 独立平均。sampleDeltaVsPrevious 是上月到本月的样本均值差。network 为全网。群体环比和低运营占比仅引用上游，缺失或冲突不推算。'
    }
