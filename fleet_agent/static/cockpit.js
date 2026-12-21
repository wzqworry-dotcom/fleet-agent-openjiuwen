(() => {
  'use strict';
  const page=$('cockpit'), board=$('board'), origin=$('origin'), state=$('dashState');
  const defaults=m=>m==='demo'?{mode:m,team:'示例一车队',months:['202509','202510','202511']}:
    {mode:m,team:'联调测试一车队',months:['202609','202610','202611']};
  const stampMonth=m=>m?m.slice(0,4)+'-'+m.slice(4):'';
  const fmt=(n,unit='')=>Number.isFinite(n)?String(+n.toFixed(2))+unit:'—';
  const coverage={ok:'有效',error:'查询失败',missing:'无记录',unqueried:'未查询'};
  const level={high:'优先核查',medium:'建议核查',info:'信息提示'};
  let geo,book,data,city='',selected='',returnTo;
  function clear(){
    geo?.destroy();geo=null;
    if(book)URL.revokeObjectURL(book);
    data=book=null;selected=city='';board.replaceChildren();
    $('dashSteps').hidden=true;$('dashSteps').querySelector('ul').replaceChildren();
    state.hidden=true;
  }
  function leave(){
    if(page.hidden)return;
    clear();page.hidden=$('dashTools').hidden=true;$('mode').hidden=false;
    $('reader').replaceChildren();$('dashNav').classList.remove('active');
    if(location.hash==='#cockpit')history.replaceState(null,'',location.pathname);
  }
  function setForm(p){
    origin.value=p.mode;$('fleetName').value=p.team;
    $('rangeFrom').value=stampMonth(p.months[0]);$('rangeTo').value=stampMonth(p.months.at(-1));
  }
  function open(params){
    if(locked())return;
    if(!page.hidden)return closeSide();
    returnTo=current;
    const prior=active()?.turns.findLast(t=>t.team);
    const p=params||(prior?{team:prior.team,months:prior.months,mode:isDemo(mode)?'demo':'local'}:defaults('demo'));
    closeSide();hideReport();library=false;current=null;navigation();
    $('talk').hidden=$('reports').hidden=$('mode').hidden=true;
    page.hidden=$('dashTools').hidden=false;
    $('dashNav').classList.add('active');$('pageTitle').textContent='车队经营驾驶舱';
    origin.querySelector('[value=local]').disabled=!modes.local;
    history.replaceState(null,'','#cockpit');
    setForm(p.team?p:defaults(p.mode));load(p);
  }
  function route(q){
    const query=q.normalize('NFKC');
    if(!/驾驶舱|异常诊断|诊断异常|常跑|常去城市|末次|定位|位置|地理分布|车辆分布|车辆在哪|地图|车架号|车辆识别代[号码]|[A-Za-z0-9]{17}|\bVINs?\b/i.test(query))return false;
    const t=active()?.turns.findLast(t=>t.team);
    input.value='';input.style.height='';
    open({mode:isDemo(mode)?'demo':'local',query,previous:t?{team:t.team,months:t.months}:null});
    return true;
  }
  window.Cockpit={open,leave,route};
  $('dashNav').onclick=()=>open();
  $('goBack').onclick=()=>returnTo&&chats.some(c=>c.id===returnTo)?showChat(returnTo):start();
  origin.onchange=()=>{
    clear();setForm(defaults(origin.value));
    if(origin.value==='demo')return load(defaults('demo'));
    notice('已切换到联调数据。请确认查询范围，或按 VIN 查询已获授权的车辆。');
  };
  $('scope').onsubmit=e=>{
    e.preventDefault();
    const a=$('rangeFrom').value,b=$('rangeTo').value;
    if(a>b)return toast('结束月份不能早于开始月份。');
    const months=[];
    let [yr,mo]=a.split('-').map(Number);
    while(months.length<=24){
      const m=String(yr).padStart(4,'0')+String(mo).padStart(2,'0');
      months.push(m);if(m===b.replace('-',''))break;
      if(++mo===13){mo=1;yr++}
    }
    if(months.length>24)return toast('请将查询范围缩短到 24 个月内。');
    load({mode:origin.value,team:$('fleetName').value.trim(),months});
  };
  $('vinEntry').onclick=()=>{
    const demo=origin.value==='demo';
    modal('按 VIN 查询',`<form id="lookup" autocomplete="off">
      <p>${demo?'示例数据仅支持下方编号 001 至 006，常跑城市覆盖 2025 年 9 至 11 月。':'联调数据将通过业务接口查询。请仅输入有权查询的车辆。'}查询在本机编排，车辆按输入顺序去重编号。</p>
      <label>车辆识别代号 VIN<textarea id="vinList" required rows="3" maxlength="2200" spellcheck="false" placeholder="每行一个 17 位 VIN，最多 100 台">${demo?'TSTFLEET000000001\nTSTFLEET000000002':''}</textarea></label>
      <div class="row"><label>查询内容<select id="geoKind"><option value="all">位置与常跑城市</option><option value="positions">仅末次位置</option><option value="cities">仅常跑城市</option></select></label>
      <label>常跑城市月份<input type="month" id="geoMonth" required value="${esc($('rangeTo').value)}"></label></div>
      <div class="buttons"><button class="primary">查询车辆</button></div></form>`);
    $('geoKind').onchange=()=>$('geoMonth').disabled=$('geoKind').value==='positions';
    $('lookup').onsubmit=e=>{
      e.preventDefault();
      const request={mode:origin.value,kind:$('geoKind').value,vins:$('vinList').value,months:[$('geoMonth').value.replace('-','')]};
      $('vinList').value='';$('modal').close();load(request);
    };
    $('modal').addEventListener('close',()=>{if($('vinList'))$('vinList').value=''},{once:true});
  };
  function notice(text,cls=''){
    state.className=cls;state.hidden=false;state.textContent=text;
  }
  function lock(on){
    pending=on;
    for(const el of [...$('scope').elements,$('vinEntry'),$('goBack')])el.disabled=on;
  }
  async function load(params){
    if(locked())return;
    clear();lock(true);page.scrollTop=0;
    notice('正在加载 openJiuwen 工作流…','working');
    const steps=$('dashSteps'),list=steps.querySelector('ul');
    steps.open=false;steps.hidden=false;steps.querySelector('summary').textContent='查看工作流记录';
    try{
      const response=await fetch('/api/cockpit',{method:'POST',headers:{'X-Fleet':'web','Content-Type':'application/json'},body:JSON.stringify(params)});
      if(!response.ok){
        const reason=await response.json().catch(()=>({}));
        throw Error(reason.error||'当前会话已失效，请刷新页面。');
      }
      const stream=response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer='',result;
      for(;;){
        const {value,done}=await stream.read();if(done)break;
        buffer+=value;
        const lines=buffer.split('\n');buffer=lines.pop();
        for(const line of lines){
          const event=JSON.parse(line);
          if(event.type==='trace'){
            notice(traceLabel(event),'working');
            if(event.event!=='geo_progress')list.insertAdjacentHTML('beforeend',traceRow(event));
          }
          if(event.type==='result')result=event;
        }
      }
      if(!result||result.error)throw Error(result?.error||'查询中断，请重试。');
      data=result.board;
      verifyPoints(data);
      if(!data.direct)setForm({...data,mode:params.mode});
      if(result.excel){
        const bytes=Uint8Array.from(atob(result.excel),ch=>ch.charCodeAt(0));
        book=URL.createObjectURL(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));
      }
      state.hidden=true;
      steps.querySelector('summary').textContent='查看工作流记录 · '+seconds(result.ms);
      render(result.html);
    }catch(e){notice(e.message||'驾驶舱查询未完成，请检查本机连接。','failed')}
    finally{lock(false)}
  }
  function metric(symbol,label,value,unit,caption,cls=''){
    return `<div class="dc-metric ${cls}"><div><i>${icon(symbol)}</i>${label}</div><strong>${fmt(value)}</strong><span>${unit}</span><small>${esc(caption)}</small></div>`;
  }
  const brief=(key)=>{
    if(data.kind!=='all'&&key!==data.kind)return '本次未查询';
    const c=data.coverage[key];
    return `${c.ok} 台有效${c.missing?' · '+c.missing+' 台无记录':''}${c.error?' · '+c.error+' 台失败':''}`;
  };
  function dual(v){
    return v.position.status==='ok'&&v.cityStatus==='ok'&&v.cities.length>0;
  }
  function comparable(v){
    const p=v.position;
    return dual(v)&&v.route==='固定路线'&&p.city&&p.time?.slice(0,7).replace('-','')===v.month;
  }
  function overlap(d){
    if(d.kind!=='all'||!d.fleet.length)return '';
    const matched=d.fleet.filter(dual).length,eligible=d.fleet.filter(comparable).length;
    const note=matched===0?'位置和城市数据未匹配到同一辆车，不能据此判断车辆偏航。':
      '同月、固定路线且有定位城市的车辆可做城市比对。';
    return `<div class="dc-overlap"><span>两项都有数据 <strong>${matched} / ${d.fleet.length} 台</strong></span>
      <span>可比对城市 <strong>${eligible} 台</strong></span><small>${note}</small>
      <button id="pairedCars">查看匹配车辆 ${icon('next')}</button></div>`;
  }
  function verifyPoints(d){
    // 已启动的旧版 Worker 可能把接近原点的占位坐标作为有效点返回。
    const invalid=new Set();
    for(const v of d.fleet){
      const p=v.position;
      if(p.status!=='ok'||Math.abs(p.lng)>=1||Math.abs(p.lat)>=1)continue;
      invalid.add(v.id);
      v.position={status:'error',lat:null,lng:null,time:null,city:null};
    }
    if(!invalid.size)return;
    const c=d.coverage.positions;
    c.ok-=invalid.size;c.error+=invalid.size;
    c.reasons.INVALID_COORDINATES=(c.reasons.INVALID_COORDINATES||0)+invalid.size;
    d.alerts=d.alerts.filter(a=>!(invalid.has(a.id)&&['check_city','stale_position'].includes(a.code)));
    for(const v of d.fleet)if(invalid.has(v.id))v.alerts=d.alerts.filter(a=>a.id===v.id).length;
  }
  function indicators(){
    const d=data,m=d.monthly.find(x=>x.month===d.month),total=d.fleet.length;
    const n=d.alerts.filter(a=>a.level==='high').length;
    const before=d.monthly[d.monthly.indexOf(m)-1];
    function diff(k,u){
      if(!before||!Number.isFinite(before[k])||!Number.isFinite(m[k]))return '按有效样本计算';
      const change=m[k]-before[k];
      return `较 ${stampMonth(before.month)} ${change>0?'+':''}${fmt(change,u)}`;
    }
    const first=metric('truck',d.direct?'查询车辆':'当月车辆',total,'台',d.direct?'按输入顺序去重':`区间去重 ${d.vehicles} 台 · ${d.records} 条月记录`,'lead');
    const last=metric('alert','核查提示',d.alerts.length,'条',`优先核查 ${n} 条 · 其他 ${d.alerts.length-n} 条`,'warm');
    const middle=d.direct?
      metric('pin','有效定位',d.kind==='cities'?null:d.coverage.positions.ok,'台',brief('positions'))+
      metric('globe','有常跑城市',d.kind==='positions'?null:d.coverage.cities.ok,'台',brief('cities'),'blueish'):
      metric('road','车均日均里程',m.dailyKm,'公里',diff('dailyKm',' 公里'))+
      metric('calendar','车均运营天数',m.days,'天',diff('days',' 天'),'blueish');
    return `<div class="dc-metrics">${first+middle+last}</div>`;
  }
  function render(html){
    const d=data,m=stampMonth(d.month);
    const top=`<div class="dc-title"><div class="dc-name"><h2>${esc(d.direct?'车辆查询结果':d.team)}</h2>
       <span class="dc-badge">${d.demo?'合成示例':'业务联调'}</span>
       ${d.direct?(m?`<b>${m}</b>`:''):`<label>聚焦月<select id="focusMonth">${d.months.map(a=>`<option value="${a}" ${a===d.month?'selected':''}>${stampMonth(a)}</option>`).join('')}</select></label>`}
       </div><div class="dc-actions">
       <button id="viewSteps" title="查看调用过程">${icon('clock')}工作流</button>
       ${html?`<button id="dcReport">${icon('files')}综合报告</button>`:''}
       ${book?`<a class="action" download="fleet-${d.month}-cockpit.xlsx" href="${esc(book)}">${icon('download')}下载 Excel</a>`:''}</div></div>`;
    const hints=[];
    if(!d.direct&&!d.fleet.length)hints.push('聚焦月没有运营记录，请检查车队全名和月份。此时无法确定车辆清单。');
    if(!d.direct&&d.records&&!book)hints.push('Excel 生成失败，综合报告仍可查看。');
    for(const k of ['positions','cities']){
      const c=d.coverage[k];
      const invalid=k==='positions'?(c.reasons.INVALID_COORDINATES||0):0;
      if(invalid)hints.push('有 '+invalid+' 台车的坐标无效或疑似占位，已从地图排除。请核对终端上报内容和坐标单位。');
      if(c.error>invalid)hints.push((k==='cities'?'常跑城市':'末次位置')+'查询失败 '+(c.error-invalid)+' 台（'+Object.keys(c.reasons).filter(v=>v!=='INVALID_COORDINATES').join('、')+'），不据此判断车辆状态。');
    }
    const middle=`<div class="dc-split" id="geography">
      <div class="dc-panel dc-map"><div class="dc-heading"><h3>${icon('pin')}车辆地理分布</h3><small>${brief('positions')}</small></div>
      <div id="mapArea"></div></div><div class="dc-panel" id="rank"></div></div>`;
    const checks=`<div class="dc-panel" id="checks">
      <div class="dc-heading"><h3>${icon('spark')}智能异常诊断</h3><div class="dc-actions"><select id="severity" aria-label="筛选提示级别"><option value="">全部级别</option>${Object.entries(level).map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}</select><button id="rules">${icon('help')}诊断依据</button></div></div>
      ${overlap(d)}<div id="dcAlerts"></div></div>`;
    const table=`<div class="dc-panel"><div class="dc-heading"><h3>${icon('truck')}车辆明细</h3><div class="dc-actions"><button id="resetCity" hidden></button><select id="filterCars" aria-label="筛选车辆"><option value="">全部车辆</option><option value="alerts">有核查提示</option><option value="located">有末次位置</option><option value="routes">有常跑城市</option>${d.kind==='all'?'<option value="dual">两项都有数据</option>':''}</select></div></div><div id="dcList"></div></div>`;
    board.innerHTML=top+hints.map(h=>`<div class="dc-note">${esc(h)}</div>`).join('')+indicators()+middle+
      `<div class="dc-caption">末次位置取最新上报点，常跑城市按所选月份统计。${d.direct?'车辆按输入顺序去重编号。':'车辆代号仅在本次查询内有效。'}<span>本地分析 · ${esc(d.updated)} 北京时间</span></div>`+
      checks+(d.direct?'':trends())+table;
    $('viewSteps').onclick=()=>{$('dashSteps').open=true;$('dashSteps').scrollIntoView({block:'start'})};
    if($('dcReport'))$('dcReport').onclick=()=>read({...d,cockpit:d.demo?'demo':'local',html,download:book,tool:'fleet_diagnosis'});
    if($('focusMonth'))$('focusMonth').onchange=e=>load({mode:origin.value,months:d.months,team:d.team,kind:d.kind,focus:e.target.value});
    $('severity').onchange=showAlerts;
    if($('pairedCars'))$('pairedCars').onclick=()=>{
      if(city)filterCity('');
      $('filterCars').value='dual';showRows();
      $('dcList').parentElement.scrollIntoView({block:'nearest'});
    };
    $('rules').onclick=()=>modal('诊断依据',d.rules.map(rule=>`<p>${esc(rule)}</p>`).join(''));
    $('filterCars').onchange=showRows;$('resetCity').onclick=()=>filterCity('');
    drawMap();ranking();showAlerts();showRows();
    if(d.direct&&d.fleet.length===1)choose(d.fleet[0].id,false);
  }
  function filtered(){return data.fleet.filter(v=>!city||v.cities.includes(city))}
  function drawMap(){
    geo?.destroy();
    if(data.kind==='cities'){
      geo=null;
      $('mapArea').innerHTML='<p class="dc-blank">本次仅查询常跑城市，没有请求车辆坐标。</p>';return;
    }
    geo=FleetMap.mount($('mapArea'),filtered(),id=>choose(id,false));
  }
  function filterCity(name){
    city=name;selected='';drawMap();ranking();showRows();
  }
  function ranking(){
    const counts=new Map(),box=$('rank');
    for(const v of data.fleet)for(const name of v.cities)counts.set(name,(counts.get(name)||0)+1);
    const pairs=[...counts].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0],'zh'));
    box.innerHTML=`<div class="dc-heading"><h3>${icon('globe')}常跑城市</h3><small>${brief('cities')}</small></div>
      ${pairs.length?`<div class="dc-ranks">${pairs.map(([name,n],i)=>`<button data-city="${esc(name)}" aria-pressed="${city===name}" title="按${esc(name)}筛选车辆">
        <em>${String(i+1).padStart(2,'0')}</em><span class="cut">${esc(name)}</span><i><b style="width:${n/pairs[0][1]*100}%"></b></i><strong>${n} 台</strong></button>`).join('')}</div>
        <div class="dc-hint">${city?`<button id="clearCity">${esc(city)} · 清除筛选 ${icon('close')}</button>`:'每城按车辆去重，点击城市筛选地图和明细'}</div>`:
        `<p class="dc-blank">${data.kind==='positions'?'本次仅查询末次位置':data.coverage.cities.error?'暂未取得有效城市数据':'所选月份暂无常跑城市记录'}</p>`}`;
    box.querySelectorAll('[data-city]').forEach(b=>b.onclick=()=>filterCity(city===b.dataset.city?'':b.dataset.city));
    if($('clearCity'))$('clearCity').onclick=()=>filterCity('');
  }
  function choose(id,jump=true){
    const v=data.fleet.find(x=>x.id===id);if(!v)return;
    if(city&&!v.cities.includes(city))filterCity('');
    selected=id;
    if(jump)geo?.select(id);
    const p=v.position,box=$('rank');
    const area=[...new Set([p.province,p.city,p.district].filter(Boolean))].join(' ');
    box.innerHTML=`<div class="dc-heading"><h3>${icon('truck')}${esc(id)}</h3><button id="backRank">常跑城市排行 ${icon('next')}</button></div>
      <div class="dc-detail">
      <small>末次上报 · 北京时间</small>
      <strong>${esc(p.status==='ok'?area||'地址未解析':coverage[p.status])}</strong>
      ${p.status==='ok'?`<p>${esc(p.time||'时间未返回')} ${p.acc===null?'':' · ACC '+(p.acc?'开启':'关闭')}</p>`:''}
      ${data.direct?'':`<small>运营指标 · ${stampMonth(v.month)}</small><p>${esc(v.car)} / ${esc(v.energy)} · 日均 ${fmt(v.dailyKm,' 公里')} · 运营 ${fmt(v.days,' 天')}</p>`}
      <small>常跑城市 · ${esc(v.route||coverage[v.cityStatus])}</small>
      <div>${v.cityStays.map(s=>`<span>${esc(s.city)}${s.stayDurationSeconds===null?'':' · '+fmt(s.stayDurationSeconds/3600,' h')}</span>`).join('')}</div>
      ${data.alerts.filter(a=>a.id===id).map(a=>`<p class="dc-warn">${esc(a.title)}</p>`).join('')}</div>`;
    $('backRank').onclick=()=>{selected='';geo?.select(null);ranking();showRows()};
    showRows();
    if(jump||narrow())$('geography').scrollIntoView({block:'nearest'});
  }
  function linkRows(container){
    container.querySelectorAll('[data-vehicle]').forEach(b=>b.onclick=()=>choose(b.dataset.vehicle));
  }
  function showAlerts(){
    const box=$('dcAlerts'),filter=$('severity').value;
    const items=data.alerts.filter(a=>!filter||a.level===filter);
    box.innerHTML=items.map(a=>`<div class="dc-issue">
      <span class="dc-level ${a.level}">${level[a.level]}</span>
      <div><strong>${esc(a.title)}</strong><p>${esc(a.evidence)}</p><p>${esc(a.advice)}</p></div>
      ${a.id?`<button data-vehicle="${esc(a.id)}">${esc(a.id)} ${icon('next')}</button>`:`<span>${esc(a.car)} · ${esc(a.energy)}</span>`}</div>`).join('')||
      '<p class="dc-muted">当前数据范围内没有匹配的提示。缺失指标不参与对应判断。</p>';
    linkRows(box);
  }
  function showRows(){
    const box=$('dcList'),filter=$('filterCars').value;
    const items=filtered().filter(v=>!filter||({dual:dual(v),alerts:v.alerts>0,located:v.position.status==='ok',routes:v.cityStatus==='ok'})[filter]);
    $('resetCity').hidden=!city;$('resetCity').textContent=city+' ×';
    box.innerHTML=`<table><thead><tr><th>车辆代号</th>${data.direct?'':'<th>车型 / 能源</th><th>日均里程</th><th>运营天数</th>'}<th>末次位置</th><th>上报时间</th><th>路线类型</th><th>常跑城市</th><th>提示</th></tr></thead><tbody>
      ${items.map(v=>`<tr class="${v.id===selected?'chosen':''}"><td><button data-vehicle="${esc(v.id)}">${esc(v.id)} ${icon('next')}</button></td>
        ${data.direct?'':`<td>${esc(v.car)} / ${esc(v.energy)}</td><td>${fmt(v.dailyKm,' 公里')}</td><td>${fmt(v.days,' 天')}</td>`}
        <td>${esc(v.position.city|| (v.position.status==='ok'?'地址未解析':coverage[v.position.status]))}</td><td>${esc(v.position.time||'—')}</td>
        <td>${esc(v.route||coverage[v.cityStatus])}</td><td>${esc(v.cities.join('、')||'—')}</td><td>${v.alerts}</td></tr>`).join('')}
      </tbody></table>${items.length?'':'<p class="dc-muted">当前筛选范围内没有车辆。</p>'}`;
    linkRows(box);
  }
  function trends(){
    const d=data,values=d.monthly.map(m=>m.dailyKm),max=Math.max(...values,1);
    const groups=d.groups.filter(g=>g.month===d.month);
    return `<div class="dc-trends"><div class="dc-panel"><div class="dc-heading"><h3>${icon('chart')}日均里程趋势</h3><small>公里 / 车</small></div>
      <div class="dc-months">${d.monthly.map(m=>`<div class="${m.month===d.month?'focus':''}">${stampMonth(m.month)}<i>
      ${m.dailyKm===null?'':`<b style="width:${Math.max(m.dailyKm/max*100,0)}%"></b>`}</i><strong>${fmt(m.dailyKm)}</strong></div>`).join('')}</div></div>
      <div class="dc-panel"><div class="dc-heading"><h3>${icon('globe')}全网对标</h3><small>车队 / 全网</small></div>
      <div class="dc-scroll"><table><thead><tr><th>车型 · 能源</th><th>日均里程</th><th>运营天数</th><th>百公里能耗</th><th>低运营占比</th></tr></thead><tbody>
      ${groups.map(g=>`<tr><td>${esc(g.car)} · ${esc(g.energy)}</td>${['dailyKm','days','energy1m','lowPct'].map(k=>{
        const a=g.metrics[k],u=k==='lowPct'?'%':'';
        return `<td>${fmt(a.fleet,u)}<span> / ${fmt(a.network,u)}</span></td>`;
      }).join('')}</tr>`).join('')}</tbody></table>${groups.length?'':'<p class="dc-muted">所选月份暂无可比较的分组。</p>'}</div></div></div>`;
  }
})();
