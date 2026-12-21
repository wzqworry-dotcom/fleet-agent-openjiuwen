"""移植钉钉 fleet-direct 1.6.2 原生 Excel 模板，可附驾驶舱核查与匿名城市分布。"""
import re
from collections import Counter

import xlsxwriter

from .benchmark import METRICS as NETWORK_METRICS
from .diagnosis import conclusions
from .skill_analysis import AVERAGES, METRICS


def unit_name(unit):
    return {'km':'公里', 'km（源口径）':'公里', 'pp':'百分点', '源单位':'原单位'}.get(unit, unit)

ISSUE_NAMES = {
    'MISSING_GROUP_KEY':'分组资料不全', 'NO_GROUP_MONTH_ROWS':'分组当月无记录',
    'INVALID_METRIC':'指标值异常', 'CONFLICTING_TEAM_METRIC':'同组数值不一致',
    'PARTIAL_NULL':'部分记录缺失', 'ALL_NULL':'指标缺失', 'NO_MONTH_ROWS':'整月无记录'
}

def issue_description(issue):
    code, message = issue['code'], issue.get('message', '')
    if code == 'INVALID_METRIC':
        count = message.split(' ', 1)[0]
        return f'{count} 条记录的数值无效或占比超出范围。该组当月的这项指标留空。'
    return {
        'MISSING_GROUP_KEY':'车队、车型或能源类型资料不全。该条记录不纳入车队分组统计。',
        'NO_GROUP_MONTH_ROWS':'该分组当月没有车辆记录，指标留空。',
        'NO_MONTH_ROWS':'本月没有车辆记录，无法判断车队是否停运。',
        'ALL_NULL':'该分组当月的这项指标没有数值。'
    }.get(code, message)


SHEETS = ['01-运营总览', '02-里程分析', '03-运营效率', '04-能耗分析',
          '05-环比分析', '06-低运营分析', '07-全网对标', '08-诊断建议', '09-统计口径']
COCKPIT_SHEETS = ['10-经营异常核查', '11-车辆城市分布']
PCT = {k for k, v in METRICS.items() if v[1] == '%'}
PP = {'teamLowOperationChangePp'}
DARK, TEAL, BLUE, GOLD, LIGHT = '#17354C', '#18877E', '#367BB3', '#BC7A22', '#E9F2F5'

# Each detail sheet: columns include optional monthly arithmetic mean reference series.
DETAILS = {
    1: [('teamAvgMileage1d', False), ('teamAvgMileage1d', True), ('teamAvgMileage12m', False)],
    2: [('teamOperationDayAvg1m', False), ('teamOperationDayAvg1m', True)],
    3: [('teamEnergy100km1m', False), ('teamEnergy100km1m', True), ('teamEnergy100km12m', False)],
    4: [('teamMileageMomPct', False), ('teamOperationDaysMomPct', False)],
    5: [('teamLowOperationRatioPct', False), ('teamLowOperationRatioPct', True), ('teamLowOperationChangePp', False)]
}
CHARTS = {
    1: [('日均里程趋势', '公里', 'line', [0,1]), ('近12个月平均里程趋势', '公里', 'line', [2])],
    2: [('车均运营天数对比', '天', 'combo', [0,1])],
    3: [('当月与近12个月百公里能耗', '原单位', 'line', [0,2,1])],
    4: [('里程与运营天数环比变化', '%', 'column', [0,1])],
    5: [('低运营车辆占比趋势', '%', 'line', [0,1]), ('低运营占比变化', '百分点', 'column', [2])]
}

def make_formats(w):
    fmt = {}
    fmt['title'] = w.add_format({'font_name':'微软雅黑','font_size':21,'bold':True,'font_color':'white','bg_color':DARK,'valign':'vcenter'})
    fmt['subtitle'] = w.add_format({'font_name':'微软雅黑','font_size':10,'font_color':'#456477','bg_color':'#F1F6F8','text_wrap':True,'valign':'vcenter'})
    fmt['group'] = w.add_format({'font_name':'微软雅黑','bold':True,'font_color':'white','bg_color':TEAL,'valign':'vcenter','font_size':12})
    fmt['header'] = w.add_format({'font_name':'微软雅黑','bold':True,'font_color':'white','bg_color':DARK,'text_wrap':True,'valign':'vcenter','border':0})
    fmt['note'] = w.add_format({'font_name':'微软雅黑','font_color':'#456477','font_size':10,'text_wrap':True,'valign':'vcenter','bg_color':'#F1F6F8'})
    fmt['warn'] = w.add_format({'font_name':'微软雅黑','font_color':'#925519','bg_color':'#FFF1DC','text_wrap':True,'valign':'vcenter'})
    fmt['label'] = w.add_format({'font_name':'微软雅黑','bold':True,'font_color':DARK,'bg_color':LIGHT,'valign':'vcenter'})
    for stripe, bg in enumerate(('#FFFFFF','#F4F8FA')):
        for kind, num in [('text','@'),('num','0.00;[Red]-0.00;0.00'),('pct','0.00%;[Red]-0.00%;0.00%'),('pp','0.00" 个百分点";[Red]-0.00" 个百分点";0.00" 个百分点"'),('int','0')]:
            fmt[(kind,stripe)] = w.add_format({'font_name':'微软雅黑','font_size':10,'font_color':DARK,'bg_color':bg,'num_format':num,'valign':'vcenter'})
    for kind, num in [('num','0.00;[Red]-0.00;0.00'),('pct','0.00%;[Red]-0.00%;0.00%'),('pp','0.00" 个百分点";[Red]-0.00" 个百分点";0.00" 个百分点"')]:
        fmt[('mean',kind)] = w.add_format({'font_name':'微软雅黑','bold':True,'font_color':TEAL,'bg_color':LIGHT,'num_format':num,'valign':'vcenter'})
    for stripe, bg in enumerate(('#FFFFFF', '#F4F8FA')):
        fmt['gap', stripe] = w.add_format({
            'font_name': '微软雅黑', 'font_size': 10, 'font_color': DARK,
            'bg_color': bg, 'valign': 'vcenter', 'num_format': '0.00##;[Red]-0.00##;0.00',
        })
    return fmt

def kind(field):
    return 'pct' if field in PCT else 'pp' if field in PP else 'num'

def excel_value(field, v):
    return v/100 if v is not None and field in PCT else v

def text(ws,r,c,v,style):
    # Prevent formula injection from backend strings and keep month labels as text.
    if v is None or v == '':
        ws.write_blank(r,c,None,style)
    else:
        ws.write_string(r,c,str(v)[:32767],style)

def num(ws,r,c,v,style):
    if v is None:
        ws.write_blank(r,c,None,style)
    else:
        ws.write_number(r,c,v,style)

def title(ws,f,name,subtitle,last=7):
    ws.hide_gridlines(2)
    ws.set_zoom(85)
    ws.set_default_row(18)
    ws.merge_range(0,0,0,last,name,f['title']); ws.set_row(0,34)
    ws.merge_range(1,0,1,last,subtitle,f['subtitle']); ws.set_row(1,32)

def group_label(g):
    return f"{g['teamId']}  |  {g['carType']} / {g['energyType']}"

def add_chart(w, ws, meta, spec, anchor_r, anchor_c, width=570, height=278):
    label, unit, typ, indexes = spec
    ds, g, top, bottom, cols = meta['sheet'], meta['group'], meta['top'], meta['bottom'], meta['cols']
    if not any(any(row[cols[i][0]] is not None for row in g['monthly']) for i in indexes):
        return False
    chart = w.add_chart({'type':'column' if typ in ('column','combo') else 'line'})
    line = w.add_chart({'type':'line'}) if typ=='combo' else None
    real_index = 0
    for i in indexes:
        field, is_avg = cols[i]
        if is_avg and g['stats'][field]['monthlyArithmeticMean'] is None:
            continue
        if not is_avg and not any(row[field] is not None for row in g['monthly']):
            continue
        color = GOLD if is_avg else (BLUE if real_index==0 else TEAL)
        if not is_avg:
            real_index += 1
        opts = {'name': '区间月均参考线' if is_avg else METRICS[field][0],
                'categories':[ds,top,0,bottom,0], 'values':[ds,top,i+2,bottom,i+2]}
        target = line if typ=='combo' and is_avg else chart
        if typ=='line' or (typ=='combo' and is_avg):
            opts['line']={'color':color,'width':2.0, **({'dash_type':'dash'} if is_avg else {})}
            if not is_avg:
                opts['marker']={'type':'circle','size':5,'border':{'color':color},'fill':{'color':color}}
        else:
            opts['fill']={'color':color}; opts['border']={'none':True}
        target.add_series(opts)
    if line is not None and line.series:
        chart.combine(line)
    # Use source-group name/energy, not a mixed-energy metric.
    if unit=='原单位':
        unit=f"原单位（{g['energyType']}）"
    chart.set_title({'name':label,'name_font':{'name':'微软雅黑','size':13,'bold':True}})
    chart.set_x_axis({'name':'统计月份','num_font':{'name':'微软雅黑','size':9},'name_font':{'name':'微软雅黑','size':10},'label_position':'low'})
    axis={'name':unit,'name_font':{'name':'微软雅黑','size':10},'num_font':{'name':'微软雅黑','size':9},
          'major_gridlines':{'visible':True,'line':{'color':'#E3EBEE'}}}
    if unit=='%': axis['num_format']='0.0%'
    elif unit=='百分点': axis['num_format']='0.0'
    else: axis['num_format']='0.0'
    if label=='低运营车辆占比趋势': axis.update({'min':0,'max':1})
    elif typ in ('column','combo'):
        observed=[excel_value(cols[i][0], row[cols[i][0]]) for i in indexes if not cols[i][1] for row in g['monthly'] if row[cols[i][0]] is not None]
        if observed and min(observed) >= 0: axis['min']=0
        elif observed and max(observed) <= 0: axis['max']=0
    chart.set_y_axis(axis)
    chart.set_legend({'position':'bottom','font':{'name':'微软雅黑','size':9}})
    chart.set_chartarea({'border':{'color':'#D5E2E8'},'fill':{'color':'#FFFFFF'}})
    chart.set_plotarea({'border':{'none':True},'fill':{'color':'#FFFFFF'}})
    chart.show_blanks_as('gap')
    chart.set_size({'width':width,'height':height})
    ws.insert_chart(anchor_r,anchor_c,chart,{'x_offset':4,'y_offset':2,'object_position':1})
    return True

def write_detail(w, ws, f, summary, idx, avg_cells):
    specs, charts = DETAILS[idx], CHARTS[idx]
    title(ws,f,SHEETS[idx][3:],f"{summary['teamName']}  |  按车队、车型和能源类型分别统计。空白表示没有可用的指标值。",last=13)
    ws.set_column(0,0,16); ws.set_column(1,1,15); ws.set_column(2,2+len(specs)-1,23); ws.set_column(2+len(specs),13,12)
    ws.freeze_panes(3,2)
    row=3
    for gi,g in enumerate(summary['groups']):
        ws.merge_range(row,0,row,13,group_label(g),f['group']); ws.set_row(row,24)
        hr=row+1; ws.set_row(hr,35)
        headers=['月份','有记录车辆数']+[('区间月均参考线' if a else METRICS[k][0])+f"（{unit_name(METRICS[k][1])}）" for k,a in specs]
        for c,h in enumerate(headers): text(ws,hr,c,h,f['header'])
        top=hr+1; bottom=top+len(g['monthly'])-1; avgrow=bottom+1; cover=bottom+2
        text(ws,avgrow,0,'区间月均值',f['label']); text(ws,cover,0,'有效月/查询月',f['label'])
        for j,m in enumerate(g['monthly']):
            rr=top+j; stripe=j%2
            text(ws,rr,0,m['mt'],f[('text',stripe)])
            num(ws,rr,1,m['returnedVehicleCount'],f[('int',stripe)])
            for i,(field,is_avg) in enumerate(specs):
                if not is_avg:
                    num(ws,rr,i+2,excel_value(field,m[field]),f[(kind(field),stripe)])
        for i,(field,is_avg) in enumerate(specs):
            col=i+2; st=g['stats'][field]; k=kind(field)
            if not is_avg:
                text(ws,cover,col,f"{st['validMonths']}/{st['requestedMonths']}",f['note'])
            if not is_avg and field in AVERAGES:
                cell_range=xlsxwriter.utility.xl_range(top,col,bottom,col)
                target=xlsxwriter.utility.xl_rowcol_to_cell(avgrow,col,True,True)
                mv=excel_value(field,st['monthlyArithmeticMean'])
                if mv is None:
                    ws.write_blank(avgrow,col,None,f[('mean',k)])
                else:
                    ws.write_formula(avgrow,col,f'=IF(COUNT({cell_range})=0,"",AVERAGE({cell_range}))',f[('mean',k)],mv)
                avg_cells[(gi,field)]=(ws.name,target)
                # Reference line is a formula and does not turn missing source values into 0.
                for ai,(af,ar) in enumerate(specs):
                    if af==field and ar:
                        for rr in range(top,bottom+1):
                            if mv is None:
                                ws.write_blank(rr,ai+2,None,f[(k,(rr-top)%2)])
                            else:
                                ws.write_formula(rr,ai+2,f'=IF(ISNUMBER({target}),{target},"")',f[(k,(rr-top)%2)],mv)
            elif not is_avg:
                text(ws,avgrow,col,'不计算',f['note'])
        meta={'sheet':ws.name,'group':g,'top':top,'bottom':bottom,'cols':specs}
        for j,spec in enumerate(charts):
            add_chart(w,ws,meta,spec,hr+j*13,6,width=570,height=278)
        row=max(cover+3,hr+13*len(charts)+1)
    if not summary['groups']:
        ws.merge_range(row,0,row+1,8,'暂无可统计的分组，详见「09-统计口径」。',f['warn'])

def write_overview(ws, f, s, avg_cells, include_cockpit=False):
    title(ws,f,'车队运营分析报告',f"{s['teamName']}  |  查询月份 {'、'.join(s['monthList'])}  |  共 {s['totalRecords']} 条车辆月记录  |  {s['groupCount']} 个统计分组",last=13)
    widths=[14,28,12,12,13,16,11,16,11,18,11,17,11,14]
    for c,width in enumerate(widths): ws.set_column(c,c,width)
    quality = (f"有 {s['issueCount']} 条数据提示，详见「09-统计口径」。" if s['issueCount'] else
               "每辆车每月计一条记录。同一辆车在不同月份会分别计数。")
    if s['unassignedRows']:
        quality += f" 其中 {s['unassignedRows']} 条明细因分组资料不全，未计入汇总。"
    if s['missingMonths']:
        quality += ' '+'、'.join(s['missingMonths'])+' 没有车辆记录。'
    ws.merge_range(2,0,2,13,quality,f['warn'] if s['issueCount'] else f['note']); ws.set_row(2,30)
    ws.merge_range(3,0,3,13,'总览及各专题采用接口提供的车队分组指标，按有效月份等权平均。有效月份列同时列出有效月数和查询月数。全网对标另按查询样本计算。',f['note']);ws.set_row(3,28)
    headers=['车队分组','车队名称','车型','能源类型','有记录月份']
    for field in AVERAGES: headers += [METRICS[field][0]+'（'+unit_name(METRICS[field][1])+'）','有效月份']
    headers += ['车辆月记录数']
    for c,h in enumerate(headers):text(ws,4,c,h,f['header'])
    ws.set_row(4,40); ws.freeze_panes(5,4)
    for gi,g in enumerate(s['groups']):
        r=5+gi; st=gi%2
        for c,v in enumerate([g['teamId'],s['teamName'],g['carType'],g['energyType'],f"{g['monthsWithRows']}/{len(s['monthList'])}"]): text(ws,r,c,v,f[('text',st)])
        for j,field in enumerate(AVERAGES):
            c=5+2*j; stat=g['stats'][field]; val=excel_value(field,stat['monthlyArithmeticMean']); fmt=f[('mean',kind(field))]
            sn,addr=avg_cells[(gi,field)]
            if val is not None: ws.write_formula(r,c,f"""=IF(ISNUMBER('{sn}'!{addr}),'{sn}'!{addr},"")""",fmt,val)
            else: ws.write_blank(r,c,None,fmt)
            text(ws,r,c+1,f"{stat['validMonths']}/{stat['requestedMonths']}",f[('text',st)])
        num(ws,r,13,g['returnedRows'],f[('int',st)])
    if s['groups']:
        ws.autofilter(4,0,4+len(s['groups']),13)
    else:
        ws.merge_range(5,0,6,13,'暂无可统计的分组，详见「09-统计口径」。',f['warn'])
    row=max(8,7+len(s['groups']))
    ws.merge_range(row, 0, row, 13, '报表导航    点击下方条目查看详情', f['group'])
    ws.set_row(row, 25)
    descriptions = (
        '日均里程、近 12 个月平均里程',
        '车均运营天数、区间月均线',
        '当月及近 12 个月百公里能耗',
        '里程、运营天数环比',
        '低运营占比及百分点变化',
        '查询样本与全网基准的差距',
        '优先核查事项与下一步行动',
        '指标解释和数据提示',
    )
    sheet_names = SHEETS
    if include_cockpit:
        descriptions += ('聚焦月车队与车辆核查依据和建议', '末次定位城市、常跑城市与单车运营指标')
        sheet_names = SHEETS + COCKPIT_SHEETS
    for idx, label in enumerate(descriptions, 1):
        rr = row + idx
        ws.merge_range(rr, 0, rr, 8, '', f['note'])
        ws.set_row(rr, 24)
        ws.write_url(rr, 0, f"internal:'{sheet_names[idx]}'!A1", f['label'], f"{sheet_names[idx]}   ·   {label}")


def write_network(ws, f, data):
    title(ws, f, '全网对标',
          '同月、同车型、同能源比较。里程、天数、能耗取有效样本均值，台数为有效台数。低运营占比取车队基准，台数仅指命中车辆。差值为车队减全网。',
          last=8)
    for col, width in enumerate([13, 13, 13, 26, 10, 15, 15, 22, 38]):
        ws.set_column(col, col, width)
    headers = ['月份', '车型', '能源', '指标', '台数', '车队', '全网', '差值', '数据提示']
    for col, header in enumerate(headers):
        text(ws, 3, col, header, f['header'])
    ws.set_row(3, 25)
    ws.freeze_panes(4, 3)
    row = 4
    for g in data['groups']:
        for key, values in g['metrics'].items():
            label, unit, _ = NETWORK_METRICS[key]
            rate = key == 'lowPct'
            label += '（%）' if rate else f'（{unit or "原单位"}）'
            stripe = row % 2
            for col, value in enumerate((g['mt'], g['carType'], g['energyType'], label)):
                text(ws, row, col, value, f['text', stripe])
            count = g['vinCount'] if rate else values['validN']
            num(ws, row, 4, count, f['int', stripe])
            for col, side in enumerate(('fleet', 'network'), 5):
                value = values[side]
                if rate and value is not None:
                    value /= 100
                num(ws, row, col, value, f['pct' if rate else 'gap', stripe])
            style = f['pp' if rate else 'gap', stripe]
            if values['gap'] is not None:
                r = row + 1
                factor = '*100' if rate else ''
                ws.write_formula(row, 7, f'=IF(COUNT(F{r}:G{r})=2,ROUND((F{r}-G{r}){factor},4),"")',
                                 style, values['gap'])
            else:
                ws.write_blank(row, 7, None, style)
            text(ws, row, 8, values.get('issue'), f['warn'] if values.get('issue') else f['text', stripe])
            ws.set_row(row, 34 if values.get('issue') else 22)
            row += 1
    if row > 4:
        ws.autofilter(3, 0, row - 1, 8)
    covered = {g['mt'] for g in data['groups']}
    absent = [mt for mt in data['monthList'] if mt not in covered]
    if absent:
        ws.merge_range(row + 1, 0, row + 2, 8, '、'.join(absent) + ' 未查到可对标分组。', f['warn'])


def write_actions(ws, f, network, actions, sample):
    title(ws, f, '诊断建议', '以下建议仅用于排查。经营原因需要结合调度、运单、维保和能耗记录核实。', last=1)
    ws.set_column(0, 0, 10)
    ws.set_column(1, 1, 108)
    ws.freeze_panes(3, 0)
    facts, _ = conclusions(network, sample)
    row = 3
    for label, items in [('全网对标与运营表现', facts), ('建议核查事项', actions)]:
        ws.merge_range(row, 0, row, 1, label, f['group'])
        ws.set_row(row, 25)
        row += 1
        for i, item in enumerate(items or ['暂无可确认的优先事项，请结合统计口径检查数据完整性。'], 1):
            num(ws, row, 0, i, f['label'])
            text(ws, row, 1, item.replace('**', ''), f['note'])
            lines = sum(1 + len(part) // 45 for part in item.splitlines())
            ws.set_row(row, min(400, max(34, 18 * lines + 9)))
            row += 1
        row += 1


def write_rules(ws,f,s):
    title(ws,f,'统计口径与数据提示','同一辆车可在不同月份出现。请按车型和能源类型分别比较各月表现，结合下方的数据提示解读变化。',last=6)
    for c,width in enumerate([27,14,23,16,17,29,65]):ws.set_column(c,c,width)
    rules=[
        ('车辆月记录','每辆车每月只计一次。同一辆车连续 3 个月有记录，共计 3 条车辆月记录。'),
        ('有记录车辆数','统计该分组当月有记录的车辆。不能据此确定车队总车数或计算低运营车辆占比。'),
        ('统计分组','按车队编号、车型和能源类型分组。同名车队分开统计，仅展示本地分组代称。同一分组当月重复的指标值只计一次。'),
        ('指标缺失与冲突','同组同月的某项指标若有多个不同数值或数值无效，汇总时留空。仅部分记录缺失且其余数值一致时，取该值并提示。'),
        ('月度平均值','日均里程、车均运营天数、当月百公里能耗和低运营车辆占比按有效月份等权平均。空白值不参与计算，零值参与。'),
        ('逐月展示的指标','近 12 个月的滚动指标、环比变化率和低运营占比变化只做逐月对比，不计算多月平均值。'),
        ('百公里能耗','能耗保留原记录的计量单位。不同能源类型分开比较。若要计算整个期间的综合百公里能耗，还需同期总能耗和总里程。'),
        ('百分比与百分点','例如低运营车辆占比从 15% 降至 10%，下降了 5 个百分点。'),
        ('无记录的月份','没有记录的月份保留在表中，运营指标留空。单凭记录缺失无法判断车辆是否停运。'),
        ('环比与跨月比较','环比以该月和前一个自然月为比较对象。查询月份不连续时，相邻两行的差值不能当作环比。'),
        ('全网对标','里程、运营天数和能耗取查询样本均值，可能与车队分组指标不同。低运营占比仅使用可唯一确认的车队基准。'),
    ]
    row=3
    for label,value in rules:
        text(ws,row,0,label,f['label']);ws.merge_range(row,1,row,6,value,f['note']);ws.set_row(row,30);row+=1
    row+=1
    ws.merge_range(row,0,row,6,'九项车队运营指标',f['group']);ws.set_row(row,24);row+=1
    for c,h in enumerate(['指标名称','单位','计算多月平均值']):text(ws,row,c,h,f['header'])
    ws.set_row(row,24);row+=1
    for i,(label,unit,avg) in enumerate(METRICS.values()):
        for col,value in enumerate([label,unit_name(unit),'是' if avg else '否']):
            text(ws,row,col,value,f[('text',i%2)])
        ws.set_row(row,22);row+=1
    row+=1
    counts=Counter(ISSUE_NAMES.get(x['code'],'其他') for x in s['qualityIssues'])
    issue_title = ('数据提示    共 '+str(len(s['qualityIssues']))+' 条    '+'  /  '.join(f'{k} {v} 条' for k,v in sorted(counts.items()))
                   if counts else '数据提示    暂无需要核对的事项')
    ws.merge_range(row,0,row,6,issue_title,f['group']);ws.set_row(row,32);row+=1
    if counts:
        for c,h in enumerate(['问题类型','月份','车队分组','车型','能源类型','指标','说明']):text(ws,row,c,h,f['header'])
        ws.set_row(row,24);row+=1
    for x in s['qualityIssues']:
        values = [ISSUE_NAMES.get(x['code'],'其他'), x['mt'], x['teamId'], x['carType'], x['energyType'],
                  METRICS[x['field']][0] if x['field'] in METRICS else '', issue_description(x)]
        for c,v in enumerate(values):
            text(ws,row,c,v,f['warn'] if c in (0,6) else f['note'])
        ws.set_row(row,48);row+=1
    ws.freeze_panes(3,0)


def _headers(ws, f, row, headers):
    ws.set_row(row, 34)
    for col, label in enumerate(headers):
        text(ws, row, col, label, f['header'])


def _vehicle_label(value):
    return value if re.fullmatch(r'车辆[0-9]{3,}', value or '') else None


def _city_label(value):
    # 只允许城市名称。地址、坐标或时间误填在城市字段时按未知处理。
    if (isinstance(value, str) and value and value[0].isalpha()
            and all(c.isalpha() or c in ' ·-' for c in value)
            and not re.search(r'[A-Za-z]{17}|[路街巷弄号楼栋室]', value)):
        return value
    return None


def write_checks(ws, f, cockpit):
    alerts = cockpit['alerts']
    title(ws, f, '经营异常核查',
          f"{cockpit['month']}  |  共 {len(alerts)} 条提示。按本地规则筛选，核查后再判断原因。车辆代号仅在本次查询中有效。")
    for col, width in enumerate([16, 12, 15, 17, 15, 26, 54, 44]):
        ws.set_column(col, col, width)
    ws.freeze_panes(4, 3)
    _headers(ws, f, 3, ['核查等级', '范围', '车辆代号', '车型', '能源类型', '核查项目', '触发依据', '核查建议'])
    levels = {'high':'优先核查', 'medium':'建议核查', 'info':'信息提示'}
    # 地理核查原文含定位时间和地点，只导出与规则对应的结论。
    geo_evidence = {'stale_position':'末次定位距查询时超过 24 小时。',
                    'check_city':'同月末次定位城市未在该车固定路线的常跑城市中出现。'}
    for row, alert in enumerate(alerts, 4):
        scope = '单车' if alert['scope'] == 'vehicle' else '车队'
        evidence = geo_evidence.get(alert['code'], alert['evidence'])
        values = [levels[alert['level']], scope, _vehicle_label(alert['id']), alert['car'], alert['energy'],
                  alert['title'], evidence, alert['advice']]
        for col, value in enumerate(values):
            style = f['note'] if col >= 5 else f['text', row % 2]
            if col == 0 and alert['level'] == 'high':
                style = f['warn']
            text(ws, row, col, value, style)
        ws.set_row(row, 76)
    if alerts:
        ws.autofilter(3, 0, 3 + len(alerts), 7)
    else:
        note = '本月未触发核查条件。' if cockpit['fleet'] else '本月没有车辆记录，无法判断运营情况。'
        ws.merge_range(4, 0, 4, 7, note, f['note'])
    start = 5 + max(1, len(alerts))
    ws.merge_range(start, 0, start, 7, '核查口径', f['group'])
    ws.set_row(start, 24)
    for row, rule in enumerate(cockpit['rules'], start + 1):
        ws.merge_range(row, 0, row, 7, rule, f['note'])
        ws.set_row(row, 34)


def write_cities(ws, f, cockpit):
    title(ws, f, '车辆城市分布',
          f"{cockpit['month']}  |  末次定位反映查询时可得的最后位置，可能不在统计月内。常跑城市按统计月内的车辆和城市去重，一辆车可计入多个城市。",
          last=9)
    for col, width in enumerate([24, 19, 19, 21, 16, 40, 15, 17, 18, 13]):
        ws.set_column(col, col, width)
    ws.freeze_panes(2, 1)
    statuses = {'ok':'城市未知', 'missing':'暂无数据', 'error':'查询失败', 'unqueried':'未查询'}
    locations, routes, details = Counter(), Counter(), []
    for vehicle in cockpit['fleet']:
        position = vehicle['position']
        city = _city_label(position['city']) if position['status'] == 'ok' else None
        cities = []
        if vehicle['cityStatus'] == 'ok':
            cities = list(dict.fromkeys(name for name in vehicle['cities'] if _city_label(name)))
        if city:
            locations[city] += 1
        routes.update(cities)
        details.append((vehicle, city or statuses[position['status']],
                        '、'.join(cities) or statuses[vehicle['cityStatus']]))

    _headers(ws, f, 3, ['城市', '末次定位车辆数', '常跑车辆数'])
    names = sorted(locations.keys() | routes.keys(), key=lambda c: (-locations[c], -routes[c], c))
    for row, city in enumerate(names, 4):
        text(ws, row, 0, city, f['text', row % 2])
        num(ws, row, 1, locations[city] if locations else None, f['int', row % 2])
        num(ws, row, 2, routes[city] if routes else None, f['int', row % 2])
        ws.set_row(row, 22)
    if not names:
        ws.merge_range(4, 0, 4, 9, '暂无可统计的城市。未查询或查询失败的车辆不计入城市分布。', f['note'])
    else:
        ws.merge_range(3, 3, 3, 9, '仅统计有城市信息的车辆。整列空白表示本次没有该类城市数据。', f['note'])

    start = 5 + max(1, len(names))
    ws.merge_range(start, 0, start, 9, '匿名车辆明细    运营指标空白表示缺失，百公里能耗按原单位展示。', f['group'])
    ws.set_row(start, 24)
    _headers(ws, f, start + 1, ['车辆代号', '车型', '能源类型', '末次定位城市', '路线类型', '常跑城市',
                                 '运营天数', '日均里程（公里）', '百公里能耗', '单车提示数'])
    for row, (vehicle, city, cities) in enumerate(details, start + 2):
        values = [_vehicle_label(vehicle['id']), vehicle['car'], vehicle['energy'], city, vehicle['route'], cities]
        for col, value in enumerate(values):
            text(ws, row, col, value, f['note'] if col == 5 else f['text', row % 2])
        for col, key in enumerate(['days', 'dailyKm', 'energy1m', 'alerts'], 6):
            num(ws, row, col, vehicle[key], f['int' if col in (6, 9) else 'num', row % 2])
        ws.set_row(row, min(400, 21 * (1 + len(cities) // 18)))
    if details:
        ws.autofilter(start + 1, 0, start + 1 + len(details), 9)
    else:
        ws.merge_range(start + 2, 0, start + 2, 9, '本月没有车辆记录。', f['note'])


def create_report(path, analysis: dict, network: dict, actions: list[str], sample=None, *, cockpit=None):
    """将同一查询的各项结果写入路径或二进制流，所有图表均引用工作簿内部数据。"""
    if (not analysis['complete'] or not analysis['monthList']
            or analysis['monthList'] != network['monthList'] or network['metric'] != 'all'
            or (sample and (sample['monthList'] != analysis['monthList']
                            or sample['processedRecords'] != analysis['totalRecords']))):
        raise ValueError('请提供相同月份的完整车队分析和全网综合对标。')
    if cockpit is not None and (cockpit['months'] != analysis['monthList']
                                or cockpit['month'] not in analysis['monthList']
                                or cockpit['records'] != analysis['totalRecords']):
        raise ValueError('驾驶舱与运营报告的月份或车辆月记录数不一致。')
    aliases = {}

    def safe_group(g):
        team = g.get('teamId') or ''
        if team and not re.fullmatch(r'分?组[0-9]+', team):
            team = aliases.setdefault(team, f'分组{len(aliases) + 1:02d}')
        return {**g, 'teamId': team}

    analysis = {**analysis, 'groups': [safe_group(g) for g in analysis['groups']],
                'qualityIssues': [safe_group(q) for q in analysis['qualityIssues']]}
    options = {'strings_to_formulas': False, 'strings_to_urls': False, 'in_memory': True}
    with xlsxwriter.Workbook(path, options) as workbook:
        workbook.set_properties({'title': '车队运营分析报告', 'subject': '车队月度运营表现与趋势'})
        formats = make_formats(workbook)
        sheets = [workbook.add_worksheet(name) for name in SHEETS]
        avg_cells = {}
        for idx in DETAILS:
            write_detail(workbook, sheets[idx], formats, analysis, idx, avg_cells)
        write_overview(sheets[0], formats, analysis, avg_cells, cockpit is not None)
        write_network(sheets[6], formats, network)
        write_actions(sheets[7], formats, network, actions, sample)
        write_rules(sheets[8], formats, analysis)
        if cockpit is not None:
            write_checks(workbook.add_worksheet(COCKPIT_SHEETS[0]), formats, cockpit)
            write_cities(workbook.add_worksheet(COCKPIT_SHEETS[1]), formats, cockpit)
    return path
