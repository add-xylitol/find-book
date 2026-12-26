/* The end frame of each idle action is the first pose of the next one.
   Travel films share the shelf contact frame, including the two decision branches. */
(() => {
  const el=id=>document.getElementById(id);
  const stage=el('stage'), action=el('action'), query=el('query'), pet=el('pet');
  const resting=action.firstElementChild;
  const main=document.querySelector('main'), screen=el('screen');
  const frame=el('frame'), skip=el('skip');
  const audio=window.librarySound||{play(){}}, reduce=matchMedia('(prefers-reduced-motion: reduce)');
  const media=new URL('nocturne/',document.currentScript.src);
  const imageURL=key=>new URL(key+'.webp',media).href;
  const economy=navigator.connection?.saveData||['slow-2g','2g','3g'].includes(navigator.connection?.effectiveType);
  const compact=economy || matchMedia('(max-width: 760px)').matches;
  const shuffle=list=>{
    const bag=[...list];
    for(let i=bag.length-1;i>0;--i){
      const j=Math.floor(Math.random()*(i+1));
      [bag[i],bag[j]]=[bag[j],bag[i]];
    }
    return bag;
  };

  // A route includes the physical location, the binding, and the camera direction.
  // Re-choosing an author must not switch shelves underneath the cat.
  const bays={
    fern:{name:'绿植书架',side:'left',bounds:4},
    luna:{name:'月光书架',side:'right',bounds:5},
    atlas:{name:'星图书架',side:'left',bounds:6},
    iris:{name:'花廊书架',side:'right',bounds:7}
  };
  const storage='afternoon.bays.v3';
  let current='',queue=[];
  try{
    const saved=JSON.parse(localStorage.getItem(storage));
    if(saved && Object.hasOwn(bays,saved.current) && Array.isArray(saved.queue)){
      current=saved.current;
      queue=[...new Set(saved.queue.filter(k=>Object.hasOwn(bays,k)&&k!==current))];
    }
  }catch{}
  function nextBay(){
    if(!queue.length){
      const left=shuffle(['fern','atlas']), right=shuffle(['luna','iris']);
      const [first,second]=bays[current]?.side==='left'?[right,left]:[left,right];
      queue=[first[0],second[0],first[1],second[1]];
    }
    return queue[0];
  }
  function chooseBay(){
    current=nextBay();queue.shift();
    try{localStorage.setItem(storage,JSON.stringify({current,queue}))}catch{}
  }
  let session=null;
  const frames={breathe:108,scratch:80,scratchLeft:86,listen:98,pat:80,wash:117,doze:139};
  // Take a real rest between gestures. Give the opposite ear its own
  // performance, separated by at least two unrelated activities.
  const scratching=name=>name==='scratch'||name==='scratchLeft';
  function deck(first=false){
    const sides=first?['scratch','scratchLeft']:shuffle(['scratch','scratchLeft']);
    const free=shuffle(['listen','pat','wash','doze']);
    const gap=2+Math.floor(Math.random()*2);
    const bag=[sides[0],...free.splice(0,gap),sides[1],...free];
    if(!first && (scratching(lastAct)||Math.random()<.5))bag.unshift(bag.pop());
    return bag;
  }
  let idleDeck=deck(true);
  let readPending=false, idleID=0, pending='', lastAct='', idleTimer, busy=false;
  const online=!window.bookFilm&&/^https?:$/.test(location.protocol);
  const clipURL=name=>imageURL(name).replace(/\.webp$/,'.mp4');
  let idleFetch=new AbortController(),portrait,failedVideo=false;
  let began=0,clockFrame=null;
  const dispose=url=>{if(url?.startsWith('blob:'))URL.revokeObjectURL(url)};
  function replaceAction(next){
    const old=action.firstElementChild;
    if(old===next)return;
    action.replaceChildren(next);
    dispose(old?.src);
  }
  function cancelIdle(){
    ++idleID;clearTimeout(idleTimer);portrait?.stop();clockFrame=null;
    idleFetch.abort();idleFetch=new AbortController();
    busy=false;pending='';
  }
  function stopIdle(){
    flushLook();cancelIdle();portrait?.release();readPending=false;clearPlates();
  }
  function choice(){
    if(!idleDeck.length)idleDeck=deck();
    if(idleDeck.length>1 && (idleDeck[0]===lastAct||scratching(lastAct)&&scratching(idleDeck[0]))){
      idleDeck.push(idleDeck.shift());
    }
    return idleDeck.shift();
  }
  // WebP remains available for file://, blocked autoplay and devices without WebGL.
  async function stillSequence(name,id,start,done,cues){
    let src=imageURL(name);
    const next=new Image();next.alt='';next.decoding='async';
    try{
      if(online||window.bookFilm){
        const r=await fetch(src,{priority:'low',signal:idleFetch.signal});
        if(!r.ok)throw Error(name);
        src=URL.createObjectURL(await r.blob());
      }
      if(id!==idleID){dispose(src);return}
      next.src=src;await next.decode();
    }catch{
      dispose(src);
      if(id===idleID){
        busy=false;replaceAction(resting);stage.dataset.clip='rest';
        idleTimer=setTimeout(done,2600);
      }
      return;
    }
    if(id!==idleID){dispose(src);return}
    start(next);
    for(const f of cues)setTimeout(()=>{
      if(id===idleID&&!document.hidden)audio.play(scratching(name)?'scratch':'step');
    },f*33);
    idleTimer=setTimeout(done,frames[name]*33);
  }
  function idle(name){
    if(session||document.hidden||watching)return;
    cancelIdle();
    const id=idleID;
    if(reduce.matches || (economy && name==='breathe')){
      replaceAction(resting);stage.dataset.clip='rest';return;
    }
    const cues={scratch:[23,28.3,33.3,39,47],scratchLeft:[24.2,29.5,34.5,42.8,48.1,53.5],pat:[40,67],wash:[105]}[name]||[];
    let started=false,cue=0;
    // A tap should survive small pointer movements while the first frame loads.
    busy=name!=='breathe';
    function start(node){
      replaceAction(node);
      stage.dataset.clip=name;began=performance.now();started=true;
      busy=name!=='breathe';
      if(busy)lastAct=name;
    }
    function done(){
      if(id!==idleID)return;
      busy=false;
      if(readPending&&document.activeElement===query&&brush){
        readPending=false;pending='';readLine();return;
      }
      const again=name==='breathe'&&lastAct&&Math.random()<.2;
      idle(pending||(name!=='breathe'||again?'breathe':choice()));
    }
    function fallback(){
      if(id!==idleID)return;
      failedVideo=true;clockFrame=null;
      if(started){replaceAction(resting);done();return}
      stillSequence(name,id,start,done,cues);
    }
    if(online&&!failedVideo){
      try{
        if(portrait===undefined)portrait=window.bookPortrait?.()||null;
        if(portrait){
          portrait.play(clipURL(name),(surface,time)=>{
            if(id!==idleID)return;
            if(!started)start(surface);
            clockFrame=time*30;
            while(cue<cues.length&&clockFrame>=cues[cue]){
              if(clockFrame-cues[cue++]<2.5&&!document.hidden)audio.play(scratching(name)?'scratch':'step');
            }
          },done,fallback,name==='breathe'&&!economy&&idleDeck[0]?clipURL(idleDeck[0]):'');
          return;
        }
      }catch{portrait?.stop();failedVideo=true}
    }
    stillSequence(name,id,start,done,cues);
  }
  function react(name){
    if(session||reduce.matches||document.hidden)return;
    if(busy){if(name!==lastAct)pending=name;return}
    idle(name);
  }
  // Each cell is an independent camera render. Keep the neutral pose shared
  // and page in only the next four angles along the actual line of sight.
  const gaze=document.createElement('canvas');
  gaze.width=768;gaze.height=640;
  const brush=gaze.getContext('2d'), plates=new Map(), requests=new Map();
  let arc='follow',position=0,velocity=0,goal=0,requested='follow',destination=0;
  let gazeRAF=0,quiet,epoch=0,watching=false,lastTime=0,afterLook='',painted='',release;
  let settling=false,composing=false,paged=online;
  function clearPlates(){
    clearTimeout(release);
    for(const c of requests.values())c.abort();
    requests.clear();
    for(const sheet of plates.values())sheet.close?.();
    plates.clear();
  }
  function wakeGaze(){
    if(watching&&!gazeRAF)gazeRAF=requestAnimationFrame(advance);
  }
  function sheetKey(mode,index){
    if(!index)return '';
    if(!paged)return mode==='read'?'reading':index<0?'left':'right';
    return 'poses/'+(mode==='read'?'d':index<0?'l':'r')+Math.floor((Math.abs(index)-1)/4);
  }
  function touch(key){
    const image=plates.get(key);
    if(image){plates.delete(key);plates.set(key,image)}
    return image;
  }
  async function loadPlate(key){
    if(!key||plates.has(key)||requests.has(key)||requests.size>=2)return;
    const ticket=new AbortController();
    requests.set(key,ticket);
    try{
      let image;
      if(online){
        const response=await fetch(imageURL(key),{signal:ticket.signal});
        if(!response.ok)throw Error(key);
        const blob=await response.blob();
        if(window.createImageBitmap)image=await createImageBitmap(blob);
        else{
          const url=URL.createObjectURL(blob);
          try{image=new Image();image.src=url;await image.decode()}
          finally{dispose(url)}
        }
      }else{
        image=new Image();image.src=imageURL(key);await image.decode();
      }
      if(ticket.signal.aborted){image.close?.();return}
      plates.set(key,image);
      while(plates.size>(paged?6:2)){
        const oldest=plates.keys().next().value;
        plates.get(oldest).close?.();plates.delete(oldest);
      }
    }catch{
      if(ticket.signal.aborted)return;
      // Older deployments and intercepted image requests can still use
      // the original sheets. An unavailable sheet must never block input.
      if(paged){paged=false;clearPlates()}
      else if(watching){flushLook();idle('breathe')}
    }finally{
      if(requests.get(key)===ticket)requests.delete(key);
      if(!document.hidden)wakeGaze();
    }
  }
  function flushLook(){
    ++epoch;clearTimeout(quiet);cancelAnimationFrame(gazeRAF);
    for(const c of requests.values())c.abort();
    requests.clear();
    gazeRAF=0;watching=false;goal=position=velocity=destination=0;
    afterLook='';lastTime=0;painted='';settling=false;
    stage.classList.remove('typing');
    clearTimeout(release);release=setTimeout(clearPlates,9000);
  }
  function drawPose(index){
    const key=arc+index;
    if(painted===key)return;
    if(!index){
      if(!painted)return;
      replaceAction(resting);
    }else{
      const sheet=touch(sheetKey(arc,index));
      if(!sheet)return;
      brush.clearRect(0,0,768,640);
      if(paged){
        const n=(Math.abs(index)-1)%4;
        brush.drawImage(sheet,n%2*560,Math.floor(n/2)*520,560,520,80,88,560,520);
      }else{
        const n=arc==='read'?index:index<0?24+index:index-1;
        brush.drawImage(sheet,n%5*768,Math.floor(n/5)*640,768,640,0,0,768,640);
      }
      replaceAction(gaze);
    }
    if(stage.dataset.clip!==arc)stage.dataset.clip=arc;
    painted=key;
  }
  function advance(now){
    gazeRAF=0;
    if(!watching||session||document.hidden||reduce.matches)return;
    const dt=Math.max(.001,Math.min(.048,(now-(lastTime||now-16))*.001));lastTime=now;
    if(position===0&&velocity===0)arc=requested;
    const target=arc===requested?destination:0;
    const here=Math.round(position),to=Math.round(target),step=Math.sign(to-here);
    touch(sheetKey(arc,here));
    goal=target;
    // Move through available angles in order, never jump to a distant pose
    // because a later request happened to finish earlier. Sleep while stalled.
    for(let i=here;i!==to;){
      i+=step;
      const key=sheetKey(arc,i);
      if(key&&!plates.has(key)){
        loadPlate(key);goal=i-step;break;
      }
    }
    const speed=arc!==requested?21:arc==='read'?16:14;
    const distance=position-goal,slope=velocity+speed*distance,decay=Math.exp(-speed*dt);
    const next=goal+(distance+slope*dt)*decay;
    position=Math.min(arc==='read'?32:24,Math.max(arc==='read'?0:-24,next));
    velocity=position!==next?0:(velocity-speed*slope*dt)*decay;
    if(Math.abs(goal-position)<.27 && Math.abs(velocity)<6){position=goal;velocity=0}
    drawPose(Math.round(position));
    if(position!==goal||velocity!==0||arc!==requested&&position===0)wakeGaze();
    else if(destination===0&&settling&&position===0){
      const next=afterLook||'breathe';flushLook();idle(next);
    }
  }
  function easeBack(){
    if(!watching||requested!=='follow'||settling)return;
    // On a cold link, let the cat finish looking before it turns back.
    if(requests.size&&performance.now()<returnBy){
      quiet=setTimeout(easeBack,260);return;
    }
    center();
  }
  let returnBy=0;
  function center(next=''){
    if(!watching)return;
    ++epoch;clearTimeout(quiet);destination=0;settling=true;
    afterLook=next;requested=arc;wakeGaze();
  }
  function look(type,value){
    if(!brush||session||reduce.matches||document.hidden||el('history').open)return;
    if(busy){
      if(type==='read'){readPending=true;loadPlate(sheetKey('read',1))}
      return;
    }
    if(!watching&&stage.dataset.clip==='breathe'){
      const frame=clockFrame??((performance.now()-began)/33)%frames.breathe;
      if(frame>50&&frame<60){
        const wake=++epoch;
        setTimeout(()=>{if(wake===epoch)look(type,value)},(61-frame)*33);return;
      }
    }
    if(afterLook&&type==='follow')return;
    const ticket=++epoch;
    if(!watching){
      cancelIdle();watching=true;arc=type;position=velocity=lastTime=0;
      clearTimeout(release);
    }
    clearTimeout(quiet);settling=false;afterLook='';
    requested=type;destination=value;
    wakeGaze();
    if(type==='follow'){
      returnBy=performance.now()+3100;quiet=setTimeout(easeBack,1170);
    }else if(!composing){
      // Leave time to choose characters. On a pause, read back a couple
      // of characters and only then look up. Each keystroke renews the hold.
      quiet=setTimeout(()=>{
        if(ticket!==epoch||composing||!watching)return;
        if(value>16){
          destination=value-Math.min(3,(value-12)*.3);
          if(!gazeRAF)gazeRAF=requestAnimationFrame(advance);
        }
        quiet=setTimeout(()=>{if(ticket===epoch&&!composing)center()},1560);
      },1880);
    }
  }
  function readLine(){
    if(session||reduce.matches||document.activeElement!==query)return;
    stage.classList.add('typing');
    const prefix=query.value.slice(0,query.selectionStart??query.value.length);
    if(!brush)return;
    const css=getComputedStyle(query);
    brush.font=css.fontWeight+' '+css.fontSize+' '+css.fontFamily;
    const characters=Array.from(prefix).length;
    const px=Math.max(0,brush.measureText(prefix).width-query.scrollLeft);
    const ratio=Math.min(1,Math.max(px/query.clientWidth,Math.min(.83,characters*.092)));
    look('read',12+20*ratio);
  }
  const entrance=new Image();
  query.addEventListener('focus',()=>{
    if(session||reduce.matches)return;
    // The first shot weighs much less than the film. Prioritise it on a cold cache.
    entrance.fetchPriority='high';
    entrance.src=imageURL(nextBay()+'-051');
    readLine();
    warmAisle();
  });
  query.addEventListener('compositionstart',()=>{composing=true;clearTimeout(quiet);readLine()});
  query.addEventListener('compositionend',()=>{composing=false;readLine()});
  query.addEventListener('input',readLine);
  query.addEventListener('click',readLine);
  query.addEventListener('keyup',e=>{if(['Home','End','ArrowLeft','ArrowRight'].includes(e.key))readLine()});
  query.addEventListener('blur',()=>{
    composing=false;readPending=false;
    stage.classList.remove('typing');
    if(watching)center();else ++epoch;
  });
  let oldX=-1;
  document.addEventListener('pointermove',e=>{
    if(session||reduce.matches||e.target.closest('header,dialog')||e.pointerType!=='mouse'||document.activeElement===query||Math.abs(e.clientX-oldX)<3)return;
    oldX=e.clientX;
    const r=pet.getBoundingClientRect();
    const delta=(e.clientX-r.left-r.width/2)/(r.width*.91);
    look('follow',24*Math.tanh(delta));
  },{passive:true});
  document.documentElement.addEventListener('pointerleave',()=>{if(watching&&requested==='follow'&&!afterLook)center()});
  let nextEar='scratch';
  pet.onclick=()=>{
    audio.play('purr');
    const clip=scratching(lastAct)?'wash':nextEar;
    if(scratching(clip))nextEar=clip==='scratch'?'scratchLeft':'scratch';
    if(watching)center(clip);
    else {++epoch;react(clip)}
  };
  document.addEventListener('visibilitychange',()=>{
    if(session)return;
    if(document.hidden)stopIdle();else idle('breathe');
  });
  const clips=new Map();
  let warmer;
  function warmAisle(){
    clearTimeout(warmer);
    if(economy)return;
    warmer=setTimeout(()=>{
      if(!session&&!document.hidden&&!reduce.matches&&document.activeElement===query)film(nextBay(),'track');
    },900);
  }
  function film(bay,name){
    const key=bay+'-'+name;
    if(!clips.has(key)){
      const v=document.createElement('video');
      v.muted=true;v.defaultMuted=true;v.playsInline=true;
      v.preload='auto';v.disablePictureInPicture=true;
      v.src=new URL((compact?'mobile/':'')+key+'.mp4',media).href;
      v.setAttribute('aria-hidden','true');
      clips.set(key,v);screen.append(v);
    }
    return clips.get(key);
  }
  // Light from the actual shot fills the area outside the 16:9 gate.
  // Sample at small size, only on displays with space beyond the picture.
  const spill=document.createElement('canvas');
  spill.width=96;spill.height=54;spill.id='spill';
  const ambient=spill.getContext('2d',{alpha:false});
  screen.before(spill);
  const smallGate=matchMedia('(max-aspect-ratio:5/4)');
  const outer=matchMedia('(max-aspect-ratio:5/4), (min-aspect-ratio:182/100)');
  function sampleLight(source){
    if(!ambient||!outer.matches||reduce.matches||document.hidden)return;
    ambient.drawImage(source,0,0,96,54);
    spill.classList.add('lit');
  }
  frame.addEventListener('load',()=>{
    if(session && frame.naturalWidth)main.classList.remove('between-scenes');
    if(!screen.querySelector('video.on'))sampleLight(frame);
  });
  function stillFrame(num){
    const wide=num==='169'||num==='377';
    screen.style.setProperty('--pan',wide?(bays[current].side==='left'?'44%':'56%'):'50%');
    screen.style.setProperty('--gate',wide?'78vw':'106vw');
    frame.fetchPriority='high';
    frame.src=imageURL(current+'-'+num);
    el('ambient').src=frame.src;
    for(const v of clips.values()){v.pause();v.classList.remove('on')}
    screen.dataset.shot=num;
  }
  function beats(name){
    if(name==='carry')return [[9,'jump'],[22,'step'],[26,'step'],[34,'step'],[46,'paper'],[54,'step'],[61,'step'],[67,'step'],[73,'step'],[79,'jump'],[92,'land'],[98,'step'],[103,'step'],[110,'step'],[118,'step'],[124,'step']];
    if(name!=='track')return [];
    const canter={
      fern:[36,44,52,59,66,73,81],
      luna:[35,41,47,54,59,65,71,77,83],
      atlas:[34,40,45,50,55,60,64,69,74,79,85],
      iris:[33,38,43,47,52,56,60,64,68,72,77,81,86]
    };
    return [9,14,19,24,29,...canter[current],92,95,100,103,108,111].map(t=>[t,'step']);
  }
  // Track the presentation clock, so buffering never causes an early landing sound.
  // 'reach' stops at the shelf, BEFORE the bite. Only a validated response
  // may continue the same clip with the book in the cat's mouth.
  function play(shot,job){
    const reach=shot==='reach', name=reach?'carry':shot;
    if(job.aborted || job.skipped)return Promise.resolve();
    const v=film(current,name), cues=beats(name);
    return new Promise(resolve=>{
      const offset=shot==='carry' && job.atShelf ? job.atShelf : 0;
      let raf,check,videoFrame,cueIndex=0,finished=false,started=false,touched=performance.now(),last=-1,lightAt=-1;
      while(cueIndex<cues.length && cues[cueIndex][0]<offset*30)cueIndex++;
      const end=()=>{
        if(finished)return;
        finished=true;clearInterval(check);cancelAnimationFrame(raf);
        if(videoFrame!=null)v.cancelVideoFrameCallback(videoFrame);
        v.pause();
        v.removeEventListener('ended',end);v.removeEventListener('error',fail);
        job.stop=null;resolve();
      };
      function fail(){
        if(finished)return;
        job.skipped=true;end();skip.hidden=true;
        if(session===job&&!job.aborted)stillFrame(job.ready?(job.success?'299':'377'):'169');
      }
      job.stop=end;
      // Keep the stall watchdog independent of the display refresh rate.
      check=setInterval(()=>{if(performance.now()-touched>4200)fail()},600);
      function tick(now,metadata){
        if(finished)return;
        const t=metadata?.mediaTime??v.currentTime;
        if(t!==last){last=t;touched=now}
        if(now-touched>4200){fail();return}
        if(v.readyState>=2&&!v.seeking){
          if(!started){
            started=true;
            for(const other of clips.values())other.classList.toggle('on',other===v);
            main.classList.remove('between-scenes');
            screen.dataset.shot=shot;
          }
          if(t-lightAt>=.083){sampleLight(v);lightAt=t}
          const f=t*30;
          while(cueIndex<cues.length&&cues[cueIndex][0]<=f){
            const [at,fx]=cues[cueIndex++];
            if(f-at<3&&!document.hidden)audio.play(fx);
          }
          // The mobile crop anticipates take-off, holds the spine through
          // the bite, then leads the cat back to the middle of the aisle.
          const ramp=(a,b)=>{const u=Math.max(0,Math.min(1,(f-a)/(b-a)));return u*u*(3-2*u)};
          const side=bays[current].side==='left'?-1:1;
          // Widen in time to reveal the book before the cat crouches.
          // After the leap, settle on the jaw and pull back to the midline.
          let aim=6,wide=1;
          if(name==='track'){
            wide=ramp(75,113);
            aim=7*ramp(2,11)*(1-ramp(13,29))-9*ramp(67,94)+15*ramp(94,115);
          }else if(name==='carry'){
            wide=1-ramp(10,34);
            aim=6+10*ramp(10,32)-16*ramp(64,96);
          }else if(name==='glance'){wide=0;aim=0}
          const gate=(106-28*wide).toFixed(2)+'vw',pan=(50+side*aim).toFixed(2)+'%';
          if(smallGate.matches&&screen.style.getPropertyValue('--gate')!==gate)screen.style.setProperty('--gate',gate);
          if(screen.style.getPropertyValue('--pan')!==pan)screen.style.setProperty('--pan',pan);
          if(reach && f>=29){
            job.atShelf=Math.min(1.05,t);
            end();
            return;
          }
        }
        if(started&&v.requestVideoFrameCallback)videoFrame=v.requestVideoFrameCallback(tick);
        else raf=requestAnimationFrame(tick);
      }
      v.addEventListener('ended',end);v.addEventListener('error',fail);
      if(v.error){fail();return}
      v.playbackRate=shot==='look' ? (job.motion==='inspect'?0.72:1) : 1;
      v.currentTime=offset;
      v.play().catch(fail);raf=requestAnimationFrame(tick);
    });
  }
  function skipMotion(){
    if(!session || session.aborted)return;
    session.skipped=true;session.wake?.();session.stop?.();skip.hidden=true;
    stillFrame(session.ready?(session.success?'299':'377'):'169');
  }
  skip.onclick=skipMotion;
  async function travel(job,resume){
    if(!job.skipped&&!resume){
      film(current,'track');
      await new Promise(done=>setTimeout(done,160));
      if(job.aborted||job.skipped)return;
      await play('track',job);
    }
    if(job.aborted || job.skipped)return;
    // Do not predict the outcome from elapsed time. The cat checks the shelf
    // until the server moves on; a fallback can reopen the search at any time.
    while(!job.ready&&!job.aborted&&!job.skipped){
      if(job.motion==='reach'){
        await play('reach',job);
        if(!job.ready&&!job.aborted&&!job.skipped&&job.motion==='reach'){
          await new Promise(resolve=>{job.wake=resolve});
          job.wake=null;
        }
      }else{
        job.atShelf=0;
        await play('look',job);
      }
    }
  }
  // A short breath, an ear flick and a slow blink, tied to the same
  // jaw contact as the delivery shot. Keep the receipt usable throughout.
  function keepCompany(job,delay=900){
    if(job.aborted||job.skipped||session!==job||reduce.matches)return;
    const timer=setTimeout(async()=>{
      if(session!==job||job.aborted||reduce.matches)return;
      if(!document.hidden)await play('glance',job);
      keepCompany(job,2700+Math.random()*3500);
    },delay);
    job.stop=()=>{clearTimeout(timer);job.stop=null};
  }
  window.puppet={
    search(resume=false,restore=false){
      if(session){session.aborted=true;session.wake?.();session.stop?.()}
      stopIdle();
      if(!resume||!current)chooseBay();
      spill.classList.remove('lit');
      screen.dataset.side=bays[current].side;
      screen.dataset.bay=current;
      // Keep the desk and cat visible while the first frame is still on the wire.
      if(!main.classList.contains('in-gallery'))main.classList.add('between-scenes');
      // Keep decoders for the current bay only.
      for(const [key,v] of clips)if(!key.startsWith(current+'-')){
        v.pause();v.removeAttribute('src');v.load();v.remove();clips.delete(key);
      }
      const job=session={ready:false,skipped:reduce.matches||restore,aborted:false,motion:'seek',atShelf:0};
      if(!restore)audio.play('tap');skip.hidden=job.skipped;
      el('proscenium').inert=true;main.classList.add('in-gallery');stillFrame(resume?'169':'051');
      pet.disabled=true;document.getElementById('pick').disabled=true;
      if(job.skipped)stillFrame('169');
      job.approach=travel(job,resume).catch(()=>{if(session===job)skipMotion()});
    },
    progress(motion){
      const job=session;
      if(!job || job.ready || job.motion===motion)return;
      job.motion=motion;
      if(motion!=='reach')job.wake?.();
      if(job.skipped || job.aborted)return;
      if(motion==='reach'){
        film(current,'carry');
        if(screen.dataset.shot==='look')job.stop?.();
      }else if(screen.dataset.shot==='reach'){
        job.stop?.();
      }
    },
    async finish(success){
      const job=session;
      if(!job || job.aborted || job.ready)return;
      job.ready=true;job.success=success;job.wake?.();
      if(!job.skipped)film(current,success?'carry':'question');
      if(screen.dataset.shot==='look'||(!success && screen.dataset.shot==='reach'))job.stop?.();
      await job.approach;
      if(job.aborted)return;
      await play(success?'carry':'question',job);
      if(job.aborted)return;
      job.settled=true;
      if(job.skipped)stillFrame(success?'299':'377');
      if(success){audio.play('found');keepCompany(job)}
    },
    delivered(){
      const job=session;
      if(!job?.settled || !job.success || job.skipped || screen.dataset.shot==='glance' && !film(current,'glance').paused)return;
      job.stop?.();keepCompany(job,0);
    },
    reset(){
      if(session){session.aborted=true;session.wake?.();session.stop?.();session=null}
      for(const v of clips.values())v.pause();
      el('proscenium').inert=false;main.classList.remove('in-gallery','between-scenes');

      pet.disabled=false;document.getElementById('pick').disabled=false;
      idle('breathe');
    }
  };
  // Start the idle loop after the entrance has painted. A direct search
  // or a visitor already typing can use that bandwidth for their own action.
  idleTimer=setTimeout(()=>{
    if(!session&&!busy&&!watching)idle('breathe');
  },180);
  // A suspended animation frame must never run past the shelf while the tab is hidden.
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden && session && !session.settled)skipMotion();
  });
  function syncMotion(){
    if(session){
      if(reduce.matches){
        skipMotion();
      }
    }
    else {stopIdle();idle('breathe')}
  }
  reduce.addEventListener('change',syncMotion);
  el('history').addEventListener('close',()=>{
    // Recheck the preference on the first paint after closing the modal.
    requestAnimationFrame(()=>{
      if(!session&&reduce.matches&&stage.dataset.clip!=='rest')syncMotion();
    });
  });
  for(let n=0;n<49;n++){
    const item=document.createElement('i'),r=Math.random()*2.2+.45;
    item.style.cssText='width:'+r+'px;height:'+r+'px;top:'+Math.random()*70+'%;left:'+(100-75*Math.random()**1.22)+'%;animation-delay:-'+Math.random()*14+'s;animation-duration:'+(7+Math.random()*8)+'s';
    document.querySelector('#dust').append(item);
  }
})();
