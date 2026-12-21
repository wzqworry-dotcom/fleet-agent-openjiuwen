(() => {
  'use strict';
  // 等距圆柱投影，按车队中心纬度修正经度比例。无外部瓦片、反查或第三方脚本。
  const base = window.FleetGeography;
  const clamp = (v,low,high) => Math.max(low,Math.min(high,v));
  const num = v=>typeof v==='number'||(typeof v==='string'&&v.trim())?Number(v):NaN;
  const label = v=>String(v??'').trim().slice(0,80);
  function node(parent,name,cls,content) {
    const el=document.createElement(name);
    if (cls) el.className=cls;
    if (content!==undefined) el.textContent=content;
    parent.append(el);
    return el;
  }
  function svg(parent,name,attrs,content) {
    const el=document.createElementNS('http://www.w3.org/2000/svg',name);
    for(const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
    if(content!==undefined)el.textContent=content;
    parent.append(el);
    return el;
  }
  function button(parent,title,path,action) {
    const b=node(parent,'button');
    b.type='button';b.title=title;b.setAttribute('aria-label',title);
    const icon=svg(b,'svg',{viewBox:'0 0 24 24','aria-hidden':true});
    svg(icon,'path',{d:path,fill:'none',stroke:'currentColor','stroke-linecap':'round','stroke-linejoin':'round','stroke-width':1.9});
    b.onclick=action;
    return b;
  }
  function coordinate(row) {
    const p=row.position??row;
    const lat=num(p.lat),lon=num(p.lon??p.lng);
    if(!(Math.abs(lat)<=90&&Math.abs(lon)<=180)||(Math.abs(lat)<1&&Math.abs(lon)<1))return null;
    return {id:row.id,lat,lon,city:label(p.city),time:label(p.time),flag:Boolean(row.alert??(row.alerts>0))};
  }
  function stepFor(value) {
    const unit=10**Math.floor(Math.log10(value));
    return [1,2,5,10].find(v=>v*unit>=value)*unit;
  }
  function clusters(points,project,width,height,selected) {
    const buckets=new Map(),groups=[],size=39;
    for(const p of points) {
      const [x,y]=project(p.lon,p.lat);
      if(x<0||y<0||x>width||y>height)continue;
      const i=Math.floor(x/size),j=Math.floor(y/size);
      let match;
      for(let a=i-1;a<=i+1&&!match;a++)for(let b=j-1;b<=j+1&&!match;b++){
        match=buckets.get(a+':'+b)?.find(g=>Math.hypot(g.x-x,g.y-y)<size);
      }
      if(!match){
        match={x,y,items:[],flag:false,active:false};
        const key=i+':'+j;
        if(!buckets.has(key))buckets.set(key,[]);
        buckets.get(key).push(match);
        groups.push(match);
      }
      match.items.push(p);
      match.flag ||= p.flag;
      match.active ||= p.id===selected;
    }
    return groups;
  }
  function mount(el,rows,onSelect=()=>{}) {
    el.replaceChildren();
    const root=node(el,'div','fgm');
    const stage=node(root,'div','fgm-stage');
    const points=(rows||[]).map(coordinate).filter(Boolean);
    const missing=(rows||[]).length-points.length;
    if(!points.length){
      const empty=node(stage,'div','fgm-empty');
      const icon=svg(empty,'svg',{viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':1.65});
      svg(icon,'path',{d:'M19 10c0 5-7 12-7 12S5 15 5 10a7 7 0 1 1 14 0Z'});
      svg(icon,'circle',{cx:12,cy:10,r:2.5});
      node(empty,'strong','',missing?'暂无可标注的末次位置':'暂无车辆位置');
      node(empty,'span','',missing?`${missing} 台车缺少有效坐标，未以城市中心代替。`:'查询车辆末次位置后，可在这里查看分布。');
      stage.style.cursor='default';
      return {select:()=>{},destroy:()=>root.remove()};
    }
    stage.tabIndex=0;
    stage.setAttribute('role','region');
    stage.setAttribute('aria-label','末次位置分布，可用方向键平移，加减键缩放，Home 键复位');
    const canvas=svg(stage,'svg',{width:'100%',height:'100%'});
    const layer=svg(canvas,'g',{class:'fgm-base'});
    const dynamic=svg(canvas,'g',{});
    if(base) {
      svg(layer,'rect',{class:'fgm-water',x:68,y:11,width:74,height:48});
      for(const type of ['land','river','lake']){
        const path=base[type].map(points=>'M'+points.join(' ')+(type==='river'?'':'Z')).join('');
        svg(layer,'path',{d:path,class:'fgm-'+type,'vector-effect':'non-scaling-stroke','fill-rule':'evenodd'});
      }
    }
    const status=node(root,'div','fgm-stat');
    const caption=node(status,'span');
    const warning=node(status,'em');
    const tools=node(root,'div','fgm-tools');
    button(tools,'查看全部车辆','M3 9V4h5m8 0h5v5m0 6v5h-5m-8 0H3v-5M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',fit);
    const zooms=node(root,'div','fgm-zoom');
    const zoomIn=button(zooms,'放大','M5 12h14m-7-7v14',()=>zoom(1.65));
    const zoomOut=button(zooms,'缩小','M5 12h14',()=>zoom(1/1.65));
    const footer=node(root,'div','fgm-footer');
    const key=node(footer,'span');
    node(key,'i');node(key,'span','','末次位置');
    node(key,'i','flag');node(key,'span','','有提醒');
    node(footer,'span','origin',base?'GCJ-02 位置示意 · Natural Earth 底图可能有偏移':'GCJ-02 位置示意');

    let west=180,east=-180,north=-90,south=90;
    const byID=new Map();
    for(const p of points){
      west=Math.min(west,p.lon);east=Math.max(east,p.lon);
      south=Math.min(south,p.lat);north=Math.max(north,p.lat);
      byID.set(p.id,p);
    }
    const cosLat=Math.max(.1,Math.cos((north+south)/2*Math.PI/180));
    let cx,cy,k,fitK,width,height,popup=null,selected=null,frame=0,drag,live=true,moved=false;
    const xy=(lon,lat)=>[width/2+(lon-cx)*cosLat*k,height/2+(cy-lat)*k];
    function fit(){
      cx=(west+east)/2;cy=(north+south)/2;k=fitK;
      draw();
    }
    function resize(){
      const w=stage.clientWidth,h=stage.clientHeight;
      if(!w||!h||!live)return;
      const fitted=k===fitK;
      width=w;height=h;
      canvas.setAttribute('viewBox',`0 0 ${width} ${height}`);
      fitK=Math.min(Math.max(width*.5,width-148)/Math.max(.8,(east-west)*cosLat),
                    Math.max(height*.45,height-112)/Math.max(.55,north-south));
      if(fitted)fit();else{k=Math.max(fitK/3,k);draw()}
    }
    function zoom(factor,x=width/2,y=height/2){
      const next=clamp(k*factor,fitK/3,Math.max(70000,fitK*2));
      cx+=(x-width/2)*(1/k-1/next)/cosLat;cy-=(y-height/2)*(1/k-1/next);
      k=next;draw();
    }
    function queueDraw(){
      if(!frame)frame=requestAnimationFrame(()=>{frame=0;if(live)draw()});
    }
    function select(id,notify=false){
      if(!live)return;
      selected=id??null;
      const p=byID.get(selected);
      if(p&&k){
        const [x,y]=xy(p.lon,p.lat);
        if(x<42||x>width-68||y<49||y>height-42){cx=p.lon;cy=p.lat}
      }
      draw();
      if(notify&&p)onSelect(p.id);
    }
    function detail(group,p){
      popup=node(root,'div','fgm-pop');
      const head=node(popup,'div','fgm-pop-head');
      node(head,'strong',p.flag?'flag':'',label(p.id)+(p.flag?' · 有提醒':''));
      button(head,'关闭车辆位置详情','M6 6l12 12M18 6 6 18',()=>select(null));
      node(popup,'div','',p.city||'城市未返回');
      node(popup,'small','',`经度 ${p.lon.toFixed(3)}° · 纬度 ${p.lat.toFixed(3)}°`);
      node(popup,'small','',p.time||'时间未返回');
      const list=group.items;
      if(list.length>1){
        const index=list.indexOf(p);
        const pages=node(popup,'div','fgm-pop-pages');
        const choose=offset=>select(list[(index+offset+list.length)%list.length].id,true);
        button(pages,'上一台相邻车辆','M15 5l-7 7 7 7',()=>choose(-1));
        node(pages,'span','',`邻近点 ${index+1} / ${list.length}`);
        button(pages,'下一台相邻车辆','M9 5l7 7-7 7',()=>choose(1));
      }
      const [x,y]=xy(p.lon,p.lat);
      const pw=popup.offsetWidth,ph=popup.offsetHeight;
      const left=x>width/2?x-24-pw:x+24;
      popup.style.left=clamp(left,8,width-pw-8)+'px';
      popup.style.top=clamp(y-ph/2,8,height-ph-8)+'px';
    }
    function marker(g){
      const n=g.items.length;
      const [x,y]=g.active?xy(byID.get(selected).lon,byID.get(selected).lat):[g.x,g.y];
      const id=g.active?selected:g.items[0].id;
      const title=n===1?[id,g.items[0].city,g.items[0].time].filter(Boolean).join(' · '):`${n} 台相邻车辆，点击逐台查看`;
      const pin=svg(dynamic,'g',{class:'fgm-point'+(g.flag?' flag':'')+(g.active?' active':''),
        transform:`translate(${x},${y})`,tabindex:0,role:'button','aria-label':title,'aria-pressed':g.active});
      svg(pin,'title',{},title);
      const radius=n>1?Math.max(14,String(n).length*4+5):g.active?14:10;
      svg(pin,'circle',{r:radius+6,class:'halo'});
      svg(pin,'circle',{r:radius,class:'mark'});
      if(n>1)svg(pin,'text',{'text-anchor':'middle',y:4,class:'count'},n);
      else svg(pin,'circle',{r:g.active?4.5:3,fill:'white'});
      pin.onclick=()=>{if(!moved)select(id,true)};
      pin.onkeydown=e=>{
        if(e.key==='Enter'||e.key===' '){
          e.preventDefault();e.stopPropagation();select(id,true);
          popup?.querySelector('button')?.focus({preventScroll:true});
        }
      };
    }
    function grid(){
      const panel=svg(dynamic,'g',{class:'fgm-base'});
      const drawAxis=(center,extent,pixels,axis)=>{
        const spacing=stepFor((axis==='x'?105:73)/pixels);
        const min=center-extent/(2*pixels);
        const max=center+extent/(2*pixels);
        for(let i=Math.ceil(min/spacing);i<=Math.floor(max/spacing);i++){
          const value=i*spacing;
          if(Math.abs(value)>(axis==='x'?180:90))continue;
          const [x,y]=xy(value,value);
          const coordinate=`${Math.abs(+value.toFixed(5))}°`+(axis==='x'?(value<0?'W':'E'):(value<0?'S':'N'));
          if(axis==='x'){
            svg(panel,'path',{class:'fgm-grid',d:`M${x},0V${height}`});
            if(x>102&&x<width-35)svg(panel,'text',{x,y:height-9,'text-anchor':'middle',class:'fgm-grid-label'},coordinate);
          }else{
            svg(panel,'path',{class:'fgm-grid',d:`M0,${y}H${width}`});
            if(y>58&&y<height-42)svg(panel,'text',{x:8,y:y-4,class:'fgm-grid-label'},coordinate);
          }
        }
      };
      drawAxis(cx,width,k*cosLat,'x');drawAxis(cy,height,k,'y');
      const kmPerPixel=111.195*Math.cos(clamp(cy,-89,89)*Math.PI/180)/(k*cosLat);
      const km=stepFor(33*kmPerPixel);
      const distance=km<1?`${Math.round(km*1000)} 米`:`${km} 公里`;
      svg(panel,'path',{d:`M14,${height-14}v5h${km/kmPerPixel}v-5`,stroke:'#567870','stroke-width':1.5,fill:'none'});
      svg(panel,'text',{x:14,y:height-17,class:'fgm-grid-label'},'约 '+distance);
    }
    function labels(groups){
      const taken=[[0,0,225,48],[width-51,0,width,125],[0,height-39,105,height],[0,height-21,width,height]];
      for(const g of groups)taken.push([g.x-18,g.y-18,g.x+18,g.y+18]);
      const names=new Set();
      function place(name,x,y,ref){
        name=name.replace(/市$/,'');
        if(!name||names.has(name))return;
        const w=name.length*(ref?11:12)+8;
        const offset=ref?5:18;
        const choices=ref?[[x+offset,y],[x-w-offset,y]]:[[x-w/2,y+27],[x-w/2,y-27],[x+offset,y],[x-w-offset,y]];
        for(const [left,mid] of choices){
          const right=left+w,top=mid-9,bottom=mid+9;
          if(left<5||top<4||right>width-4||bottom>height-4)continue;
          if(taken.some(([l,t,r,b])=>left<r&&right>l&&bottom>t&&top<b))continue;
          if(ref)svg(dynamic,'circle',{cx:x,cy:y,r:2.3,fill:'#869d94',stroke:'#fff','stroke-width':1});
          svg(dynamic,'text',{x:left+w/2,y:mid+4,class:'fgm-city'+(ref?' ref':''),'text-anchor':'middle','font-weight':ref?400:600},name);
          taken.push([left-(ref?11:2),top-(ref?7:2),right+(ref?11:2),bottom+(ref?7:2)]);
          names.add(name);return;
        }
      }
      for(const g of groups){
        const cities=new Set(g.items.map(p=>p.city).filter(Boolean));
        if(cities.size===1)place([...cities][0],g.x,g.y,false);
      }
      const refCount=names.size+Math.floor(width*height/10200);
      for(const [lon,lat,name] of base?.cities||[]){
        if(names.size>=refCount)break;
        const [x,y]=xy(lon,lat);
        if(x<43||y<18||x>width-12||y>height-34)continue;
        if(taken.some(([l,t,r,b])=>x>=l&&x<=r&&y>=t&&y<=b))continue;
        place(name,x,y,true);
      }
    }
    function draw(){
      if(!k||!live)return;
      cx=clamp(cx,-180,180);cy=clamp(cy,-90,90);
      layer.setAttribute('transform',`matrix(${k*cosLat} 0 0 ${-k} ${width/2-cx*k*cosLat} ${height/2+cy*k})`);
      dynamic.replaceChildren();
      popup?.remove();popup=null;
      grid();
      const groups=clusters(points,xy,width,height,selected);
      const visible=groups.reduce((n,g)=>n+g.items.length,0);
      caption.textContent=visible===points.length?`已标注 ${visible} 台`:`视野内 ${visible} / ${points.length} 台`;
      warning.textContent=selected!==null&&!byID.has(selected)?'所选车辆无坐标':missing?`缺坐标 ${missing} 台`:'';
      zoomIn.disabled=k>=Math.max(70000,fitK*2);
      zoomOut.disabled=k<=fitK/3;
      labels(groups);
      for(const g of groups)if(!g.active)marker(g);
      const current=groups.find(g=>g.active);
      if(current){
        marker(current);
        if(!drag)detail(current,byID.get(selected));
      }
    }
    stage.addEventListener('pointerdown',e=>{
      if(e.button!==0||!e.isPrimary)return;
      moved=false;
      drag={x:e.clientX,y:e.clientY,cx,cy};
    });
    stage.addEventListener('pointermove',e=>{
      if(!drag||!e.isPrimary)return;
      const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
      if(!moved&&Math.hypot(dx,dy)<4)return;
      if(!moved){
        stage.setPointerCapture(e.pointerId);stage.classList.add('dragging');moved=true;
      }
      cx=drag.cx-dx/(k*cosLat);cy=drag.cy+dy/k;queueDraw();
    });
    function endDrag(e){
      if(!drag||!e.isPrimary)return;
      drag=null;stage.classList.remove('dragging');
      if(moved)queueDraw();
    }
    stage.addEventListener('pointerup',endDrag);
    stage.addEventListener('pointercancel',endDrag);
    stage.addEventListener('pointerleave',e=>{if(!stage.hasPointerCapture(e.pointerId))endDrag(e)});
    stage.addEventListener('click',e=>{
      if(!moved&&selected!=null&&!e.target.closest('.fgm-point'))select(null);
    });
    stage.addEventListener('wheel',e=>{
      if(!stage.contains(document.activeElement)&&!e.ctrlKey)return;
      e.preventDefault();
      const bounds=stage.getBoundingClientRect();
      zoom(e.deltaY<0?1.22:1/1.22,e.clientX-bounds.left,e.clientY-bounds.top);
    },{passive:false});
    stage.addEventListener('keydown',e=>{
      if(e.key==='Home')fit();
      else if(e.key==='+'||e.key==='=')zoom(1.65);
      else if(e.key==='-')zoom(1/1.65);
      else if(e.key==='Escape')select(null);
      else if(e.key.startsWith('Arrow')){
        cx+=((e.key==='ArrowRight')-(e.key==='ArrowLeft'))*64/(k*cosLat);
        cy+=((e.key==='ArrowUp')-(e.key==='ArrowDown'))*64/k;
        queueDraw();
      }else return;
      e.preventDefault();e.stopPropagation();
    });
    const observer=new ResizeObserver(resize);
    observer.observe(stage);resize();
    return {
      select:id=>select(id),
      destroy(){
        live=false;observer.disconnect();cancelAnimationFrame(frame);root.remove();
      }
    };
  }
  window.FleetMap={mount};
})();
