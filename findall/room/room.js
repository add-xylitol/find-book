// Presentation only. All search/selection/replay decisions live in the site's flow.js.
(() => {
  "use strict";
  const el=id=>document.getElementById(id), main=document.querySelector('main');
  const query=el('query'), result=el('result'), list=el('list'), modal=el('history');
  const api=window.catalog, audio=window.librarySound, historyKey='afternoon.titles.public';
  const storeKey=k=>k==='last'?'find.site.last':'find.'+k;
  function get(key){try{return JSON.parse(localStorage.getItem(key))}catch{return null}}
  function put(key,value){try{localStorage.setItem(key,JSON.stringify(value))}catch{}}
  function node(parent,tag,text,cls=''){
    const child=document.createElement(tag);child.className=cls;
    child.textContent=text;parent.append(child);return child;
  }
  function button(parent,label,action,cls=''){
    const b=node(parent,'button',label,cls);b.type='button';b.onclick=action;return b;
  }
  // Presentation failures must never change a job's state or prevent a file transfer.
  function animate(action,...args){
    const fallback=()=>{
      main.classList.toggle('in-gallery',action!=='reset');
      el('proscenium').inert=action!=='reset';el('skip').hidden=true;
    };
    try{
      if(!window.puppet)return fallback();
      const promise=window.puppet[action](...args);
      promise?.catch?.(fallback);
    }catch{fallback()}
  }
  function cue(t={}){
    const phase=t.reconnecting?'reconnect':t.actual||t.phase||'queued';
    const mb=x=>(x/1e6).toFixed(1)+' MB';
    const volume=t.received?mb(t.received)+(t.total?' / '+mb(t.total):''):'';
    const labels={
      queued:'收到线索',model:'辨认书名和作者',plan:'整理线索',local:'翻查书目',
      wave:'查找书源',source:'查找书源',edition:'比对版本',verify:'核对书名和作者',confirm:'核对候选书目',
      acquire:'取回文件',receiving:'接收文件',compose:'核对正文与目录',upload:'同步文件',
      validated:'完成文件校验',file_missing:'核对可用版本',file_error:'继续查找其他版本',
      fallback:'换个书源继续找',reconnect:'正在重新连接'
    };
    const motion=['acquire','receiving','compose','upload','validated'].includes(phase)?'reach':
      ['edition','verify','confirm'].includes(phase)?'inspect':'seek';
    const detail=volume || (phase==='reconnect'?'保留了这次查找':phase==='fallback'&&t.attempt?'第 '+t.attempt+' 次尝试':'');
    return {phase,motion,label:labels[phase]||t.stages?.[t.step]||'查找中',detail};
  }
  function show(state){
    if(main.dataset.state===state)return;
    main.dataset.state=state;
    result.hidden=state!=='result';
    el('progress').hidden=state!=='busy';
    query.disabled=el('submit').disabled=state!=='idle';
  }

  const sound=el('sound');
  sound.onclick=()=>{
    const enabled=!!audio?.enable(sound.getAttribute('aria-pressed')!=='true');
    sound.setAttribute('aria-pressed',String(enabled));
    sound.title=enabled?'关闭声音':'开启声音';sound.setAttribute('aria-label',sound.title);
    if(enabled)audio.play('paper');
  };
  let entries=get(historyKey);
  entries=Array.isArray(entries)?entries.filter(q=>typeof q==='string').slice(0,8):[];
  function remember(qs){
    entries=[...new Set([...qs,...entries])].slice(0,8);put(historyKey,entries);
  }
  let drawn=[];
  function historyView(saved){
    el('historyTitle').textContent=saved?'我的清单':'最近查找';
    el('clear').hidden=saved||!entries.length;
    const box=el('historyList');box.replaceChildren();
    const go=q=>{modal.close();start(q)};
    if(saved){
      for(const [i,s] of snapshot.saved.entries()){
        const row=node(box,'div','','saved');
        const b=button(row,s.item.title||s.query,()=>go(s.item.title||s.query));
        if(s.item.author)node(b,'small',s.item.author);
        button(row,'移除',()=>{flow.drop(i);historyView(true)},'remove');
      }
      if(!snapshot.saved.length)node(box,'p','在查找结果中点「存到清单」，就能在这里看到。');
    }else{
      for(const q of entries)button(box,q,()=>go(q));
      if(!entries.length)node(box,'p','还没有查找记录。');
    }
    if(!modal.open)modal.showModal();
  }
  el('recent').onclick=()=>historyView(false);
  el('shelf').onclick=()=>historyView(true);
  el('close').onclick=()=>modal.close();
  el('clear').onclick=()=>{entries=[];put(historyKey,[]);modal.close()};

  let snapshot={rows:[],saved:[]},trip=null,restoring=false;
  function begin(resume=false,index=0,restore=false){
    trip={index,busy:true};
    animate('search',resume,restore);
  }
  function draft(text){
    query.value=text;
    el('form').classList.toggle('multiple',text.includes('\n'));
    el('error').hidden=true;
  }
  function reset(text='',row=-1){
    api.cancel();flow.clear();trip=null;animate('reset');
    show('idle');main.dataset.phase='idle';list.replaceChildren();
    draft(text);query.focus({preventScroll:true});
    if(row<0)query.select();
    else{
      const lines=text.split('\n'),start=lines.slice(0,row).reduce((n,q)=>n+q.length+1,0);
      query.setSelectionRange(start,start+lines[row].length);
    }
  }
  el('stop').onclick=()=>reset(query.value);
  el('again').onclick=()=>reset();
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&!modal.open&&trip)reset(query.value);
  });
  function start(text){
    let qs;
    try{qs=splitList(text)}catch(e){
      el('error').textContent=e.message;el('error').hidden=false;query.focus();return;
    }
    const same=qs.length===snapshot.rows.length && qs.every((q,i)=>snapshot.rows[i].q===q);
    if(same && snapshot.rows.some(r=>r.state==='loading'))return;
    api.cancel();
    draft(qs.join('\n'));query.blur();remember(qs);
    begin();flow.search(text);
  }
  // Reuse the selected aisle and the original prompt (including its opaque choice).
  function act(kind,i,j=0){
    if(kind==='edit')return reset(snapshot.rows.map(r=>r.q).join('\n'),i);
    if(kind==='save')return flow.save(i,j);
    begin(true,i,kind==='reset');
    flow[kind](i,j);
    draft(snapshot.rows.map(r=>r.q).join('\n'));
  }
  function fileButton(box,file){
    const b=button(box,'',()=>api.download(file,path=>flow.expire(path),path=>{
      if(!result.hidden && snapshot.rows.some(row=>row.items.some(t=>t.files?.some(f=>f.path===path))))
        animate('delivered');
    }),'file '+file.format.toLowerCase());
    b.dataset.path=file.path;b.dataset.bytes=String(file.bytes);b.dataset.format=file.format;
    b.title=[file.name,file.size].filter(Boolean).join(' · ');
    b.setAttribute('aria-label','下载 '+(file.name||file.format));
    node(b,'span','');api.paint(b);
  }
  function ready(r){
    return r.state==='download' && r.items.some(t=>t.files?.some(api.validFile));
  }
  function heading(r){
    if(ready(r))return '找到了';
    if(r.state==='confirm'){
      if(r.alternateFormat==='PDF')return '改为 PDF 吗？';
      return ({series:'你想读哪一册？',author:'你想读哪一本？',acquire:'确认这个版本？'})[r.intent]||'你找的是哪一本？';
    }
    if(r.state==='retry')return r.label||'请稍后重试';
    if(r.state==='clarify')return '再给一点线索';
    if(r.state==='missing')return '暂未找到可下载的版本';
    return r.label||'请检查书名';
  }
  function renderRow(r,i,batch){
    const article=document.createElement('article');
    article.dataset.state=r.state;
    if(batch)node(article,'h3',r.q+' · '+(r.state==='loading'?cue(r.trace).label:heading(r)));
    if(r.state==='loading')return article;
    const link=(box,kind,title,j=0)=>button(box,title,()=>act(kind,i,j));
    const prompt=r.state==='confirm'||r.state==='choose';
    const success=ready(r);
    if(!batch&&!success&&!prompt)node(article,'h3',[r.selected?.title||r.q,r.selected?.author].filter(Boolean).join(' · '));
    if(!success && r.message && !/个人账号|个人书库|额度/.test(r.message))node(article,'p',r.message,'note');
    for(const [j,item] of r.items.entries()){
      const files=success?(item.files||[]).filter(api.validFile):[];
      if(!files.length&&!prompt)continue;
      if(r.state==='confirm'&&!item.choice)continue;
      const row=node(article,'div','','item');
      const info=node(row,'div','');
      node(info,'strong',item.title||r.q);
      const detail=[item.author,...(item.note||'').split(' · '),item.year,item.edition,item.isbn?'ISBN '+item.isbn:'']
        .filter(x=>x && !['个人阅读','原有 EPUB，PDF 为重排版'].includes(x));
      if(detail.length)node(info,'p',[...new Set(detail.map(String))].join(' · '));
      const actions=node(row,'div','','actions');
      if(prompt){
        const label=r.alternateFormat==='PDF'?'改取 PDF':r.intent==='acquire'?'继续取书':
          r.intent==='series'?'选这册':item.ready?'查看下载':'选这本';
        link(actions,'select',label,j);
      }else{
        for(const f of files)fileButton(actions,f);
        link(node(row,'div','','links'),'save',item.saved?'从清单移除':'存到清单',j);
      }
    }
    const links=node(article,'div','','links');
    if(r.prompt||r.options)link(links,'reset',r.prompt?.intent==='series'?'换一册':'重新选择');
    if(r.tryFormat==='PDF'&&!r.selected)link(links,'changeFormat','改找 PDF');
    if(!success)link(links,'edit',prompt?'都不是，补充线索':'修改线索');
    if(r.canCheck && !r.tryFormat && !r.catalogOnly)link(links,'retry',r.retryLabel);
    return article;
  }
  function render(data){
    snapshot=data;
    const {rows,saved,finished,pending}=data;
    el('shelf').querySelector('span').textContent='我的清单'+(saved.length?' · '+saved.length:'');
    if(!rows.length)return;
    if(!trip)begin(true,0,restoring&&!rows.some(r=>r.state==='loading'));
    const batch=rows.length>1, focus=rows[trip.index]||rows[0];
    const loading=rows.find(r=>r.state==='loading');
    if(loading){
      const current=focus.state==='loading'?focus:loading;
      const step=cue(current.trace);
      main.dataset.phase=step.phase;
      el('status').textContent=step.label;
      el('detail').textContent=step.detail;
      el('searchTerm').textContent=current.selected?.title||current.q;
      animate('progress',step.motion);
      if(!finished&&!pending){show('busy');return}
    }else{
      const success=rows.some(ready);
      main.dataset.phase=success?'download':pending?'confirm':focus.state;
      if(trip.busy||trip.success!==success){
        if(!trip.busy)begin(true,0,true);
        trip.busy=false;trip.success=success;
        animate('finish',success);
      }
    }
    // Do not wait for an MP4, the end of the film or the slowest book in a list.
    const open=result.hidden;
    el('heading').textContent=batch?'书单 · '+finished+' / '+rows.length:heading(focus);
    result.dataset.bay=el('screen').dataset.bay||'fern';
    result.dataset.reply=batch?'batch':focus.state;
    const before=result.scrollTop;
    if(open||rows.length!==list.children.length||drawn.length!==rows.length)
      list.replaceChildren(...rows.map((r,i)=>renderRow(r,i,batch)));
    else rows.forEach((r,i)=>{
      if(r!==drawn[i] || saved.length!==trip.saved)
        list.children[i].replaceWith(renderRow(r,i,batch));
    });
    drawn=rows.slice();trip.saved=saved.length;
    show('result');
    result.scrollTop=open?0:before;
    if(open){
      audio?.play('paper');
      el('heading').focus({preventScroll:true});
    }
  }
  const old=get(storeKey('last'));
  const last=Array.isArray(old)?old.filter(r=>r?.q && typeof r.q==='string' && Array.isArray(r.items)).slice(0,10):[];
  // Retain saved books and running jobs. A closed tab's stale result must not
  // cover the entrance or spend quota by automatically searching again.
  const params=new URLSearchParams(location.search),hash=new URLSearchParams(location.hash.slice(1));
  let seed=(params.get('q')||hash.get('q')||'').trim().slice(0,180);
  if(location.hash)window.history.replaceState(null,'',location.pathname+location.search);
  const resume=last.some(r=>r.state==='loading'||r.state==='retry'&&(r.jobId||r.pendingRequest));
  if(resume && last.length===1 && last[0].q===seed)seed='';
  const recentChoice=Number(get('find.room.choiceUntil'))>Date.now() &&
    last.some(r=>r.state==='confirm' && r.items.some(t=>t?.choice));
  const displayLast=resume || last.some(r=>r.state==='download' && r.validUntil>Date.now()) || recentChoice;
  // Visitors from the old catalogue keep their unfinished query, without
  // restoring the obsolete result card or starting any work on their behalf.
  const oldDraft=last.length && last.every(r=>r.catalogOnly && r.state==='missing');
  const flow=makeFlow(api.send,render,{
    get:key=>key==='last'?(displayLast&&!seed?last:[]):get(storeKey(key)),
    set:(key,value)=>{
      if(key==='last' && !restoring && value.some(r=>r.state==='confirm'))
        put('find.room.choiceUntil',Date.now()+900000);
      put(storeKey(key),value);
    }
  });
  const offline=document.documentElement.dataset.offline==='true';
  if(offline) {
    const examples=['午后书廊','add-xylitol'];
    el('try').replaceChildren(...examples.map(title=>{
      const button=document.createElement('button');
      button.textContent=title;
      return button;
    }));
  }
  const shelf=offline?['午后书廊','The Reading Room']:['小王子','三体','红楼梦','西游记','傲慢与偏见','百年孤独','呐喊','朝花夕拾','道德经'];
  el('pick').onclick=()=>{
    const pool=shelf.filter(title=>!entries.slice(0,Math.min(shelf.length-1,4)).includes(title));
    if(!trip&&result.hidden)start(pool[Math.floor(Math.random()*pool.length)]);
  };
  // Safari can scroll the visual viewport as well as shrinking it. Measure
  // both effects and only move the desk when the soft keyboard covers it.
  const viewport=window.visualViewport, desk=el('desk');
  if(viewport) {
    function fitKeyboard(){
      const open=document.activeElement===query && innerHeight-viewport.height>100 && viewport.scale<=1.04;
      const occluded=innerHeight-viewport.height-viewport.offsetTop;
      const main=document.querySelector('main'),stage=el('stage'),header=document.querySelector('header');
      const landscape=innerWidth>innerHeight;
      const bar=desk.offsetTop+el('form').offsetTop-(landscape?desk.offsetHeight/2:0);
      const shift=landscape?bar-viewport.offsetTop-viewport.height/2+el('form').offsetHeight/2:
        Math.max(0,occluded+desk.offsetTop+desk.offsetHeight-innerHeight+10);
      // Anchor the toes above the input and leave space under the masthead.
      // Layout offsets ignore current animation transforms, so a second
      // viewport resize during keyboard travel cannot accumulate a shift.
      const y=landscape?viewport.offsetTop+.92*viewport.height:bar-shift-16;
      const headroom=landscape?viewport.offsetTop:Math.max(viewport.offsetTop,header.offsetTop+header.offsetHeight)+14;
      const scale=Math.min(1,Math.max(.18,(y-headroom)/(.76*stage.offsetHeight)));
      main.classList.toggle('texting',open);
      main.style.setProperty('--lift',(open?shift:0)+'px');
      main.style.setProperty('--rise',(open?stage.offsetTop-y:0)+'px');
      main.style.setProperty('--fit',open?scale:1);
    }
    for(const event of ['scroll','resize'])viewport.addEventListener(event,fitKeyboard,{passive:true});
    for(const event of ['focus','blur'])query.addEventListener(event,fitKeyboard);
  }
  query.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
      e.preventDefault();el('form').requestSubmit();
    }
  });
  query.addEventListener('input',()=>{
    el('error').hidden=true;
    el('form').classList.toggle('multiple',query.value.includes('\n'));
  });
  el('form').onsubmit=e=>{e.preventDefault();start(query.value)};
  document.querySelectorAll('#try button').forEach(b=>b.onclick=()=>start(b.textContent));
  restoring=true;
  flow.resume();
  restoring=false;
  draft(seed||(displayLast||oldDraft?last.map(r=>r.q).join('\n'):''));
  if(seed)start(seed);
})();
