"use strict";
const $ = id=>document.getElementById(id);
const icons={
  dashboard:'M3 3h7v9H3zM14 3h7v5h-7zM3 16h7v5H3zM14 12h7v9h-7z',
  pin:'M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Zm-5 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  alert:'M12 3 1.8 21h20.4ZM12 9v5m0 3v.4',
  road:'M8 3 3 21M16 3l5 18M12 4v3m0 4v3m0 4v3',
  truck:'M2 17V5h13v12H8m7-9h4l3 5v4h-1M8 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm12 0a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  panel:'M4 3h16a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM9 3v18',
  plus:'M12 4v16M4 12h16',files:'M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10l-7-7Zm0 1v6h6M8 14h8m-8 3h5',
  next:'m9 6 6 6-6 6',down:'m6 9 6 6 6-6',up:'M12 20V4m-7 7 7-7 7 7',close:'m6 6 12 12M6 18 18 6',arrow:'M6 18 18 6M7 6h11v11',
  library:'M4 3v18m5-18v18m5-16 5 15',book:'M12 6C9 4 6 4 2 5v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-4-1-7-1-10 1Zm0 0v14',
  cpu:'M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Zm3 4h6v6H9ZM9 5V2m6 3V2M9 22v-3m6 3v-3M5 9H2m3 6H2m20-6h-3m3 6h-3',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM9 9a3 3 0 1 1 4.5 2.6Q12 12.5 12 14m0 3v.1',
  calendar:'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Zm-2 5h18M8 3v4m8-4v4M8 14h1m3 0h1m3 0h1m-9 3h1m3 0h1',
  spark:'M10 3Q10 12 2 12q8 0 8 9 1-9 9-9-8 0-9-9Zm9-2v6m-3-3h6',
  chart:'M4 3v17h17M8 16v-4m5 4V9m5 7V6',globe:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM2 12h20M12 2C6 7 6 17 12 22c6-5 6-15 0-20Z',
  rotate:'M3 10a9 9 0 0 1 15-4l2 2m0-5v5h-5m6 6a9 9 0 0 1-15 4l-2-2m0 5v-5h5',
  chat:'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2Z',
  bin:'M3 6h18m-16 0 1 14h12l1-14M9 6V3h6v3m-5 4v6m4-6v6',download:'M12 2v13m-5-5 5 5 5-5M4 15v5h16v-5',
  expand:'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',reduce:'M9 3v6H3m12-6v6h6m0 6h-6v6M9 21v-6H3',
  check:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM7.5 12l3 3 6-6',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2'
};
const icon=name=>`<svg class="icon" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
const esc = s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const isDemo=m=>m.startsWith('demo'), online=m=>m.includes('deepseek');
const model=m=>online(m)?'DeepSeek':'本地规则', source=m=>isDemo(m)?'示例数据':'联调数据';
const labels={fleet_monthly_comparison:'运营分析',fleet_network_benchmark:'全网对标',fleet_diagnosis:'综合诊断'};
const title=t=>t.tool==='fleet_monthly_comparison'?(t.months.length===1?'单月运营分析':'多月运营对比'):labels[t.tool];
const period=t=>(t.months||[]).map(m=>m.slice(0,4)+'.'+m.slice(4)).join('、');
const stamp=t=>new Date(t.at).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
const seconds=ms=>(ms/1000).toFixed(2)+' 秒';
let modes={},chats=[],current=null,mode='local',pending=false,library=false,second=false,toastTimer;
const accepted=new Set();
const active=()=>chats.find(c=>c.id===current);
const allReports=()=>chats.flatMap(c=>c.turns.filter(t=>t.html).map(t=>({c,t}))).sort((a,b)=>b.t.at-a.t.at);
const narrow=()=>matchMedia('(max-width:960px)').matches;
const closeSide=()=>$('shell').classList.remove('opened');
const scrollEnd=()=>$('messages').scrollTop=$('messages').scrollHeight;
const locked=()=>{if(pending){toast('本轮正在分析，请等待完成。');return true}return false};
const input=$('query');
function toast(message){
  $('toast').textContent=message;$('toast').hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,3800);
}
function modal(title,html){
  $('dialogBody').innerHTML=`<div class="row"><h2>${esc(title)}</h2><button id="dismiss" class="iconbtn" aria-label="关闭">${icon('close')}</button></div>${html}`;
  $('dismiss').onclick=()=>$('modal').close();
  if(!$('modal').open)$('modal').showModal();
}
$('modal').onclick=e=>{if(e.target===$('modal'))$('modal').close()};
function confirmChoice(heading,text,ok,fn){
  modal(heading,`<p>${esc(text)}</p><div class="buttons"><button class="light" id="cancel">取消</button><button class="primary" id="ok">${ok}</button></div>`);
  $('cancel').onclick=()=>$('modal').close();
  $('ok').onclick=()=>{$('modal').close();fn()};
}
function allowOnline(next,fn){
  if(!online(next)||accepted.has(next))return fn();
  confirmChoice('使用 DeepSeek 在线分析',`本次选择${source(next)}。提问、车队名称、上下文、工具参数及脱敏的分组指标或诊断状态会发送至 api.deepseek.com，调用将产生模型费用。请确认你有权发送这些信息。不要输入 VIN、身份证号或密钥。`,'同意并继续',()=>{accepted.add(next);fn()});
}
function updateMode(){
  $('modelLabel').textContent=model(mode);$('dataLabel').textContent=source(mode);
  $('notice').textContent=(online(mode)?'在线模型将接收提问和脱敏汇总':'本地规则模式不调用在线模型')+' · 结果仅供参考';
}
$('mode').onclick=()=>{
  if(locked())return;
  modal('模型与数据源',`<p>更换模式会新建对话，当前记录仍可从侧栏查看。</p><div class="choices">${
    ['local','deepseek','demo','demo-deepseek'].map(m=>`<button data-mode="${m}" class="${m===mode?'chosen':''}" ${modes[m]?'':'disabled'}>${icon(online(m)?'spark':'cpu')}${model(m)} · ${source(m)}<small>${!modes[m]?'未配置':m===mode?'使用中':online(m)?'在线推理':'本地解析'}</small></button>`).join('')
  }</div><p>示例数据只覆盖 2025 年 9 至 11 月。使用联调数据时，请输入有权查询的车队全名。</p>`);
  $('dialogBody').querySelectorAll('[data-mode]').forEach(el=>el.onclick=()=>{
    const next=el.dataset.mode;$('modal').close();
    if(next!==mode)allowOnline(next,()=>{mode=next;start()});
  });
};
$('help').onclick=$('guide').onclick=()=>modal('使用指南',`<h3>01　说明车队和月份</h3><p>直接输入问题，或选择「车队与月份」。查询范围为已结束的自然月。示例问题点击后会填入输入框，确认后再发送。</p>
<h3>02　跟进运营表现</h3><p>可以追问“跟全网比呢？”“只看 10 月”“加上 11 月一起比”。展开每轮的工具记录，可查看选用的工作流、分页核验和数据复用情况。</p>
<h3>03　获取综合分析报告</h3><p>发送“生成综合诊断报告和 Excel”。有数据时，报告会同时提供 Excel 下载。普通月报和全网对标可直接预览。</p>
<h3>经营驾驶舱</h3><p>从报告进入驾驶舱，或追问“查看车辆分布和常跑城市”。车队查询按聚焦月取车辆清单。直接查车可用「按 VIN 查询」。地理查询固定在本地编排，联调时请求业务接口。地图仅示意末次上报点位。</p>
<h3>04　保存与隐私</h3><p>本地规则适合固定问法，复杂表达可切换 DeepSeek。对话与文件保留在本机服务内存，当前浏览器可回看 20 个对话，每个最多 30 轮。空闲约两小时或服务重启后清除，请及时下载需要的 Excel。</p>`);
function exampleData(){
  return isDemo(mode)?['示例一车队','2025']:['联调测试一车队','2026'];
}
function examples(){
  const [team,year]=exampleData(), range=team+year+'年9月至11月';
  const rows=second?[
    ['calendar','','单月查询',`查询${team}${year}年10月的运营情况`],
    ['chart','blue','跨月对比',`分析${team}${year}年11月比上月的运营变化`],
    ['pin','orange','车辆分布',`查看${range}的车辆分布和常跑城市`]
  ]:[
    ['chart','','多月运营对比',`分析${range}的运营情况`],
    ['globe','blue','全网对标',`${range}和全网相比表现如何？`],
    ['files','orange','综合诊断报告',`诊断${range}的运营情况，生成综合报告和 Excel`]
  ];
  $('examples').innerHTML=rows.map(([name,cls,title,q])=>`<button class="example"><span class="row"><i class="tile ${cls}">${icon(name)}</i>${title}<i class="arrow">${icon('arrow')}</i></span><small>${esc(q)}</small></button>`).join('');
  [...$('examples').children].forEach((el,i)=>el.onclick=()=>fill(rows[i][3]));
}
$('rotate').onclick=()=>{second=!second;examples()};
function fill(text){
  input.value=text;input.focus();input.dispatchEvent(new Event('input'));
}
input.oninput=()=>{input.style.height='';if(input.scrollHeight>input.clientHeight) input.style.height=Math.min(160,input.scrollHeight)+'px'};
$('params').onclick=()=>{
  const t=active()?.turns.findLast(t=>t.team),[team,year]=exampleData();
  const month=v=>v.slice(0,4)+'-'+v.slice(4);
  const limit=new Date(new Date().toLocaleString('en-US',{timeZone:'Asia/Shanghai'}));
  limit.setDate(1);limit.setMonth(limit.getMonth()-1);
  const max=limit.getFullYear()+'-'+String(limit.getMonth()+1).padStart(2,'0');
  modal('车队与月份',`<form id="dates"><label>车队全名<input id="team" required maxlength="100" value="${esc(t?.team||team)}"></label>
  <div class="row"><label>开始月份<input id="from" type="month" required max="${max}" value="${t?month(t.months[0]):year+'-09'}"></label>
  <label>结束月份<input id="to" type="month" max="${max}" value="${t?month(t.months.at(-1)):year+'-11'}"></label></div>
  <p>只查单月可将结束月份留空。区间包含起止月份。</p><label>分析内容<select id="intent"><option>运营情况</option><option>全网对标</option><option>综合诊断报告和 Excel</option></select></label>
  <div class="buttons"><button class="primary">填入问题</button></div></form>`);
  $('dates').onsubmit=e=>{
    e.preventDefault();const a=$('from').value,b=$('to').value,name=$('team').value.trim();
    if(!name||/[“”]/.test(name)){return $('team').focus()}
    if(b&&a>b){$('to').setCustomValidity('结束月份不能早于开始月份');$('to').reportValidity();$('to').oninput=()=>$('to').setCustomValidity('');return}
    const fmt=m=>m.replace('-','年')+'月';
    $('modal').close();fill('分析“'+name+'”'+fmt(a)+(b&&b!==a?'至'+fmt(b):'')+'的'+$('intent').value);
  };
};
function navigation(){
  const records=allReports();$('count').textContent=records.length;
  $('library').classList.toggle('active',library);
  const items=[...chats].sort((a,b)=>(b.turns.at(-1)?.at||0)-(a.turns.at(-1)?.at||0));
  $('history').innerHTML=items.map(c=>{
    const t=c.turns.find(t=>t.team),name=t?t.team+' · '+title(t):c.turns[0]?.query||'正在分析';
    return `<div class="history-row ${c.id===current&&!library?'active':''}"><button class="nav" title="${esc(name)}" data-chat="${c.id}">${icon('chat')}<span>${esc(name)}</span></button><button class="delete" aria-label="删除对话" title="删除对话" data-delete="${c.id}">${icon('bin')}</button></div>`;
  }).join('')||'<div class="blank">暂无对话记录</div>';
}
$('fold').onclick=()=>{closeSide();if(!narrow())$('shell').classList.add('folded')};
$('unfold').onclick=()=>{if(narrow())$('shell').classList.add('opened');else $('shell').classList.remove('folded')};
$('shade').onclick=closeSide;
$('history').onclick=e=>{
  const data=e.target.closest('button')?.dataset;if(!data||locked())return;
  if(data.chat)return showChat(data.chat);
  confirmChoice('删除这段对话？','该对话下的报告和下载链接也会移除。已下载的文件不受影响。','删除对话',async()=>{
    try{
      const r=await fetch('/api/chat/'+data.delete,{method:'DELETE',headers:{'X-Fleet':'web'}});
      if(!r.ok)throw Error('无法删除对话，请刷新重试。');
      chats=chats.filter(c=>c.id!==data.delete);
      if(library)showLibrary();else if(current===data.delete)start();else navigation();
    }catch(e){toast(e.message)}
  });
};
function base(){
  window.Cockpit?.leave();
  closeSide();hideReport();$('talk').hidden=library;$('reports').hidden=!library;
  $('talk').classList.toggle('chatting',!!current);
  $('intro').hidden=$('starters').hidden=!!current;$('messages').hidden=!current;
  $('suggest').hidden=true;
  $('pageTitle').textContent=library?'报告中心':active()?.turns.findLast(t=>t.team)?.team||'智能对话';
  updateMode();navigation();
}
function start(){
  if(locked())return;
  current=null;library=false;second=false;input.value='';input.style.height='';base();examples();
  $('messages').replaceChildren();$('talk').scrollTop=0;
}
$('new').onclick=start;
function showChat(id,report){
  const c=chats.find(c=>c.id===id);if(!c||locked())return;
  current=id;mode=c.mode;library=false;input.value='';input.style.height='';base();
  $('messages').replaceChildren();
  c.turns.forEach(t=>exchange(t));
  const last=c.turns.at(-1);
  if(c.busy){
    $('messages').insertAdjacentHTML('beforeend','<div class="blank">分析仍在执行，完成后将自动显示。</div>');
    setTimeout(async()=>{
      if(current!==id||pending||library)return;
      const r=await fetch('/api/state');if(!r.ok)return;
      const state=await r.json();
      if(current===id&&!pending&&!library){chats=state.chats;showChat(id)}
    },2200);
  }
  suggestions(last);
  if(report||(!narrow()&&last?.html))read(report||last);
  scrollEnd();
}
function suggestions(t){
  if(!t?.tool||!t.records)return $('suggest').hidden=true;
  const options=[
    t.tool==='fleet_network_benchmark'?'只看日均里程和全网的差距':'跟全网比呢？',
    t.tool==='fleet_diagnosis'?'生成普通月报':'生成综合诊断报告和 Excel',
    t.months.length===1?'跟上月比呢？':'只看'+t.months.at(-1).slice(0,4)+'年'+Number(t.months.at(-1).slice(4))+'月'
  ];
  $('suggest').hidden=false;$('suggest').replaceChildren();
  options.forEach(q=>{const b=document.createElement('button');b.textContent=q;b.onclick=()=>submit(q);$('suggest').append(b)});
}
function traceLabel({event,data:d}){
  const geo=d.name==='vehicle_last_positions'?'末次位置':'常跑城市';
  switch(event){
    case 'geo_workflow':return geo+' · 开始查询 '+d.requested+' 台车';
    case 'geo_progress':return geo+' · 已处理 '+d.completed+' / '+d.requested+' 台';
    case 'geo_result':return geo+' · 有效 '+d.ok+' 台，无记录 '+d.missing+' 台，失败 '+d.error+' 台';
    case 'alerts':return '规则诊断 · 共 '+d.count+' 条核查提示';
    case 'skill':return '技能就绪 · '+d.name;
    case 'agent':return 'ReActAgent · '+(d.model==='local-rules'?'本地规则':d.model);
    case 'tool':return '选择工具 · '+(labels[d.name]||'分析')+' · '+d.name;
    case 'normalize':return `校验月份 · ${d.months} 个月`;
    case 'cache':return d.status==='hit'?'复用已核验数据，跳过取数':'需要查询新数据';
    case 'single_month':return `单月协议 · ${d.month} · 每页 ${d.pageSize} 条`;
    case 'workflow':return '运营查询工作流 · '+d.months;
    case 'page':return `第 ${d.number} 页 · 收到 ${d.received} 条，共 ${d.expected} 条`;
    case 'reconcile':return `完整性核验通过 · ${d.records} 条`;
    case 'aggregate':return `汇总完成 · ${d.distinctVins} 台车，${d.groups} 个月度分组`;
    case 'component':return `全网对标 · ${d.groups} 个月度分组`;
    case 'diagnosis':return `综合诊断 · ${d.groups} 个车队分组，${d.actions} 条建议`;
    case 'excel':return {building:'生成 Excel 报表',ready:'Excel 已生成',failed:'Excel 生成失败'}[d.status];
    case 'context':return '本轮未完成，已清空当前查询上下文';
    default:return '分析中';
  }
}
function traceRow(item){
  return `<li>${esc(traceLabel(item))}<small>${seconds(item.ms)}</small></li>`;
}
function exchange(t,live=false){
  const el=document.createElement('article');el.className='exchange';
  el.innerHTML=`<div class="user">${esc(t.query)}</div><div class="speaker row"><img src="/static/mark.svg" alt="">租赁小宝<small>${esc(stamp(t))}</small></div>
  <details ${live?'open class="loading"':''}><summary><i class="pulse"></i><span>正在连接分析服务…</span><i class="tail">${icon('down')}</i></summary><ul class="trace"></ul></details><div class="reply"></div>`;
  $('messages').append(el);if(!live)finish(el,t);
  return el;
}
function finish(el,t){
  const box=el.querySelector('details'), reply=el.querySelector('.reply');
  box.removeAttribute('class');box.open=false;
  box.querySelector('summary').innerHTML=`${icon(t.error?'help':'check')}${t.error?'执行未完成':t.tool?esc(title(t))+' · 工具调用过程':'查询条件检查'} · ${seconds(t.ms)}<i class="tail">${icon('down')}</i>`;
  box.querySelector('ul').innerHTML=t.trace.map(traceRow).join('');
  if(!t.trace.length)box.hidden=true;
  if(t.error){
    reply.classList.add('error');reply.textContent=t.error;
    const retry=document.createElement('button');retry.className='light';retry.textContent='重新编辑';retry.onclick=()=>fill(t.query);
    el.append(retry);return;
  }
  if(!t.html){
    reply.textContent=t.answer.replace(/^# .*\n+.*\n+/,'');return;
  }
  const lines=t.answer.split('\n').filter(l=>l.startsWith('- ')).slice(0,2).map(l=>l.slice(2).replaceAll('**',''));
  const desc=document.createElement('div');
  desc.textContent=`${t.team} · ${period(t)}，查询到 ${t.records} 条车辆月记录，覆盖 ${t.vehicles} 台车。`;
  reply.append(desc);
  if(lines.length){
    const list=document.createElement('ul');list.style.cssText='margin:8px 0 0;padding-left:20px';
    for(const l of lines){const item=document.createElement('li');item.textContent=l;list.append(item)}
    reply.append(list);
  }
  reply.append(reportCard(t,()=>read(t)));
}
function reportCard(t,open,collection=false,m=mode){
  const row=document.createElement('div');row.className='row filecard';
  const name=collection?t.team+' · '+title(t):'查看'+title(t)+(t.tool==='fleet_diagnosis'?'报告':'详情');
  row.innerHTML=`<button class="row"><i class="tile">${icon('files')}</i><span class="cut"><strong>${esc(name)}</strong><small>${esc(collection?period(t)+' · '+model(m)+' · '+source(m)+' · '+stamp(t):t.download?'分析报告 · Excel 工作簿':'分析报告 · 在线预览')}</small></span>${icon('next')}</button>`+
    (t.download?`<a class="download" href="${esc(t.download)}" download title="下载 Excel" aria-label="下载本轮 Excel">${icon('download')}</a>`:'');
  row.querySelector('button').onclick=open;
  return row;
}
function showLibrary(){
  if(locked())return;
  library=true;current=null;base();
  $('reports').innerHTML='<div class="list"><h2>报告中心</h2><p class="meta">查看最近生成的报告，或下载综合诊断的 Excel 工作簿。</p></div>';
  const list=$('reports').firstChild;
  const all=allReports();
  for(const {t,c} of all)list.append(reportCard(t,()=>showChat(c.id,t),true,c.mode));
  if(!all.length){
    list.insertAdjacentHTML('beforeend',`<div class="empty"><i>${icon('files')}</i><p>还没有报告，完成一次车队分析后即可查看。</p><button class="primary" id="begin">开始分析</button></div>`);
    $('begin').onclick=start;
  }
}
$('library').onclick=showLibrary;
function hideReport(){
  $('reader').hidden=true;$('workspace').classList.remove('full');
}
function read(t){
  const el=$('reader');el.hidden=false;
  el.innerHTML=`<div class="viewerbar"><strong class="cut">${esc(title(t))}</strong>
  ${t.cockpit?'':`<button id="reportDash" title="在驾驶舱查看" aria-label="在驾驶舱查看">${icon('dashboard')}驾驶舱</button>`}
  ${t.download?`<a class="primary action" download href="${esc(t.download)}">${icon('download')}下载 Excel</a>`:''}
  <button class="iconbtn" id="expand" title="展开报告" aria-label="展开报告">${icon('expand')}</button>
  <button class="iconbtn" id="hide" title="关闭报告" aria-label="关闭报告">${icon('close')}</button></div>
  <div id="paper"><div class="sheet"><h2>${esc(t.team)} · ${esc(title(t))}</h2>
  <p class="meta">${esc(period(t))}　|　${model(t.cockpit||mode)} · ${source(t.cockpit||mode)}</p>
  <div class="tags"><span>去重车辆 ${t.vehicles} 台</span><span>车辆月记录 ${t.records} 条</span><span>查询 ${t.months.length} 个月</span></div>
  <div id="chart"></div><div class="report-body"></div></div></div>`;
  // HTML 仅由服务器的受限 Markdown 渲染器生成，已禁用原始 HTML、图片及链接。
  el.querySelector('.report-body').innerHTML=t.html;
  if($('reportDash'))$('reportDash').onclick=()=>Cockpit.open({mode:isDemo(mode)?'demo':'local',team:t.team,months:t.months});
  if(t.cockpit)$('expand').hidden=true;
  $('expand').onclick=()=>{
    const big=$('workspace').classList.toggle('full');
    $('expand').innerHTML=icon(big?'reduce':'expand');$('expand').title=big?'还原双栏':'展开报告';
    $('expand').setAttribute('aria-label',$('expand').title);
  };
  $('hide').onclick=hideReport;
  showChart(t);
}
function showChart(t){
  if(!t.chart?.length)return;
  const selected=t.trace.find(item=>item.event==='tool')?.data.metric;
  if(selected && !['all','dailyKm'].includes(selected))return;
  const key=g=>JSON.stringify([g.car,g.energy]);
  const categories=[...new Map(t.chart.map(g=>[key(g),g.car+' · '+g.energy]))];
  const chart=$('chart');chart.className='plot';
  chart.innerHTML=`<div class="row"><b>日均里程 · 公里</b><select id="segment" aria-label="车型和能源">${categories.map(([,v],i)=>`<option value="${i}">${esc(v)}</option>`).join('')}</select></div><div id="plot"></div>`;
  function draw(){
    const groups=t.chart.filter(g=>key(g)===categories[Number($('segment').value)][0]);
    const data=t.months.map(m=>groups.find(g=>g.month===m)||{month:m});
    const keys=['dailyKm','network'].filter(k=>data.some(g=>Number.isFinite(g[k])));
    const values=data.flatMap(g=>keys.map(k=>g[k])).filter(Number.isFinite);
    if(!values.length){$('plot').textContent='暂无可用里程数据。';return}
    const width=480,low=Math.max(0,Math.floor((Math.min(...values)-5)/10)*10),high=Math.max(low+10,Math.ceil((Math.max(...values)+5)/10)*10);
    const y=v=>155-122*(v-low)/(high-low),x=i=>data.length===1?255:46+394*i/(data.length-1);
    let svg='<svg viewBox="0 0 480 196" role="img" aria-label="日均里程趋势图" font-size="12" fill="#6b7c75">';
    for(let i=0;i<=4;i++){
      const v=low+(high-low)*i/4;
      svg+=`<path d="M40 ${y(v)}H461" stroke="#e3ede9" stroke-dasharray="4 3"/><text text-anchor="end" x="32" y="${y(v)+4}">${+v.toFixed(1)}</text>`;
    }
    data.forEach((g,i)=>{
      if(i%Math.ceil(data.length/6)===0||i===data.length-1&&data.length<7)svg+=`<text text-anchor="middle" x="${x(i)}" y="185">${esc(g.month.slice(2,4)+'.'+g.month.slice(4))}</text>`;
    });
    const desc={dailyKm:'车队样本',network:'全网基准'};
    for(const k of keys){
      const color=k==='dailyKm'?'#138f74':'#df9c3e';
      let path='',dots='',last;
      data.forEach((g,i)=>{
        if(!Number.isFinite(g[k])){last=null;return}
        const cx=x(i),cy=y(g[k]);
        const ordinal=m=>Number(m.slice(0,4))*12+Number(m.slice(4));
        const adjacent=last&&ordinal(g.month)-ordinal(last)===1;
        path+=(adjacent?' L':' M')+cx+' '+cy;last=g.month;
        dots+=`<circle cx="${cx}" cy="${cy}" r="4.2" stroke="white" stroke-width="1.8" fill="${color}"><title>${esc(g.month)} ${desc[k]} ${g[k]} 公里</title></circle>`;
        if(data.length<=6){
          const above=k==='dailyKm'?(!Number.isFinite(g.network)||g[k]>=g.network):g[k]>g.dailyKm;
          dots+=`<text x="${cx}" y="${cy+(above?-10:17)}" fill="${color}" font-weight="600" text-anchor="middle">${+g[k].toFixed(2)}</text>`;
        }
      });
      svg+=`<path d="${path}" fill="none" stroke="${color}" stroke-width="2.5" ${k==='network'?'stroke-dasharray="6 4"':''}/>`+dots;
    }
    $('plot').innerHTML=svg+'</svg><div class="row legend">'+keys.map(k=>`<span class="${k}">${desc[k]}</span>`).join('')+'</div>';
  }
  $('segment').onchange=draw;draw();
}
async function submit(raw){
  const query=raw.trim();if(!query||locked())return;
  if(active()?.busy)return toast('上一轮仍在执行。');
  if(window.Cockpit?.route(query))return;
  if(online(mode)&&!accepted.has(mode))return allowOnline(mode,()=>submit(query));
  pending=true;
  const isNew=!current;
  if(isNew){current='waiting';base();$('messages').replaceChildren()}
  input.value='';input.style.height='';$('send').disabled=true;$('params').disabled=true;
  $('suggest').hidden=true;
  const el=exchange({query,at:Date.now()},true);scrollEnd();
  let finished=false;
  try{
    const response=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json','X-Fleet':'web'},
      body:JSON.stringify({mode,id:isNew?null:current,query,online:accepted.has(mode)})});
    if(!response.ok){
      if(response.status===401)throw Error('会话已失效，请刷新页面后重新开始。');
      const error=await response.json().catch(()=>({}));throw Error(error.error||'请求未完成，请检查连接。');
    }
    const stream=response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf='';
    while(true){
      const {done,value}=await stream.read();if(done)break;
      buf+=value;
      let pos;
      while((pos=buf.indexOf('\n'))>=0){
        const e=JSON.parse(buf.slice(0,pos));buf=buf.slice(pos+1);
        if(e.type==='start'){
          if(isNew){current=e.id;chats.push({id:e.id,mode,turns:[]});navigation()}
          el.querySelector('summary span').textContent='正在准备分析工具…';
        }else if(e.type==='trace'){
          el.querySelector('summary span').textContent=traceLabel(e);
          el.querySelector('ul').insertAdjacentHTML('beforeend',traceRow(e));scrollEnd();
        }else if(e.type==='result'){
          const t=e.turn;finished=true;active().turns.push(t);finish(el,t);navigation();suggestions(t);
          if(t.team)$('pageTitle').textContent=t.team;
          if(t.html&&!narrow())read(t);else hideReport();
          scrollEnd();
        }
      }
    }
    if(!finished)throw Error('连接中断，请刷新页面查看本轮进度。');
  }catch(e){
    if(current==='waiting'){current=null;base();examples()}
    else if(!finished){el.remove();hideReport()}
    fill(query);toast(e.message||'请检查本机服务是否正在运行。');
  }finally{
    pending=false;$('send').disabled=false;$('params').disabled=false;
    if(!narrow()&&!input.value)input.focus();
  }
}
$('composer').onsubmit=e=>{e.preventDefault();submit(input.value)};
input.onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
    e.preventDefault();submit(input.value);
  }
};
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!$('modal').open){closeSide();hideReport()}
});
async function boot(){
  $('send').disabled=true;
  try{
    const response=await fetch('/api/state');
    if(!response.ok)throw Error();
    const state=await response.json();modes=state.modes;chats=state.chats;
    const dashboard=location.hash==='#cockpit';
    mode=modes.local?'local':'demo';$('status').textContent='已连接';start();$('send').disabled=false;
    if(dashboard)Cockpit.open();
  }catch{
    $('status').textContent='连接失败';$('status').previousElementSibling.previousElementSibling.style.background='#bb6446';
    toast('无法连接本机服务，请确认服务已启动并刷新页面。');
  }
}
document.addEventListener('DOMContentLoaded',boot);
