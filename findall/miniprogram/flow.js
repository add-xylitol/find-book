// One task per distinct row. A failed upstream cannot erase finished rows.
const states = {
  loading: "查找中",
  download: "文件已就绪",
  confirm: "请确认是哪一本",
  clarify: "再给一点线索",
  missing: "未找到文件",
  choose: "请选择版本",
  catalog: "已确认纸书",
  candidate: "候选待核对",
  readable: "找到阅读入口",
  platform: "找到平台入口",
  format_missing: "指定格式未核实",
  unknown: "本地未匹配",
  empty: "暂无候选",
  invalid: "请检查输入",
  conflict: "条件需核对",
  retry: "可稍后重试",
};
const examples = [
  "暗时间\n真需求 PDF\n动手学深度学习 PDF",
  "刘未鹏写的，讲怎么利用零碎时间思考",
  "978-7-121-51116-5",
  "红楼梦",
  "刘慈欣写的那个有三个太阳的科幻小说",
  "Pride and Prejudice",
  "The Alignment Problem",
  "Exploring Digital Legal Landscapes",
  "道德经", "西游记", "The Great Gatsby",
];
function splitList(text) {
  const rows = text
    .replace(/(^|\n)\s*(?:[-•]|\d{1,2}[.、])\s*/g, "$1")
    // An unspaced ideographic comma can be part of one title or a clue.
    .replace(/》[ \t,，、]*《/g, "》\n《")
    .replace(/》、/g, "》\n").replace(/、《/g, "\n《")
    .replace(/[ \t]+、[ \t]*|、[ \t]+/g, "\n")
    .split(/[；;\n]+/)
    .map((q) => q.trim())
    .filter(Boolean);
  if (!rows.length) throw Error("输入书名、书号或一张书单再试。");
  if (rows.length > 10 || rows.some((q) => q.length > 180))
    throw Error("一次最多查 10 本，每行不超过 180 字。");
  return rows;
}
const stages = ["理解线索","检索书源","匹配版本","准备文件","核验交付"];
function stageNumber(stage) {
  if (["validated","file_missing","file_error","done","upload"].includes(stage)) return 4;
  if (["acquire","compose","receiving"].includes(stage)) return 3;
  if (["verify","edition","confirm"].includes(stage)) return 2;
  if (["local","wave","source"].includes(stage)) return 1;
  return 0;
}
function publicTrace(events) {
  const feed = [], providers = {};
  let stage = "已收到请求", plan = "", fallback = false, step=0, phase="queued", attempt=0;
  for (const event of events) {
    step=Math.max(step,stageNumber(event.stage));
    if (!["source","done"].includes(event.stage)) phase=event.stage;
    if (event.stage === "wave") {
      for (const label of event.names || []) providers[label] = { label, mark: "查询中", via: "wait" };
    }
    if (event.stage === "plan") plan = event.label;
    if (event.stage === "fallback") {
      fallback = true;
      if(Number.isInteger(event.attempt))attempt=event.attempt;
    }
    if (event.stage === "source") {
      const mark = ({busy:"正在处理其他任务",limited:"暂时受限",cooldown:"稍后重试",offline:"个人客户端离线",login:"需登录",timeout:"超时",error:"不可用",skip:"已停止等待"})[event.via] ||
        (event.count ? event.count+" 条" : "无匹配")+(({index:" · 索引",paired:" · 个人客户端",cache:" · 缓存",shared:" · 合并"})[event.via]||"") ;
      providers[event.label] = {label:event.label, mark, via:event.via, found:event.count>0};
    } else {
      stage = event.label;
      feed.push({label:event.label,time:(event.ms/1000).toFixed(1)});
    }
  }
  const switching=step<4 && events.some(e=>e.stage==="file_error" || (e.stage==="source" &&
    ["error","timeout","limited","offline","busy","invalid_file","cooldown","login","storage"].includes(e.via)));
  const tail=events[events.length-1];
  const received=["receiving","upload"].includes(tail?.stage) && Number.isSafeInteger(tail.received) &&
    tail.received>0 && tail.received<=181000000 ? tail.received : undefined;
  const total=received && tail.stage==="upload" && Number.isSafeInteger(tail.total) &&
    tail.total>=received && tail.total<=181000000 ? tail.total : undefined;
  return {feed,providers:Object.values(providers),stage,plan,fallback,step,stages,phase,switching,attempt,received,total,
    elapsed:events.length?(events[events.length-1].ms/1000).toFixed(1):"0.0"};
}
function requestKey() {
  if (typeof crypto==="undefined" || !crypto.getRandomValues) return undefined;
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n=>n.toString(16).padStart(2,"0")).join("");
}

const jobId = value=>typeof value==="string" && /^[0-9a-f]{32}$/.test(value);
const retryTitles={
  stalled:"文件传输中断",too_large:"文件过大",upload_failed:"文件同步中断",
  wrong_edition:"版本不符", scan_unclear:"扫描件未核实", wrong_language:"正文语言未核实",
  incomplete_file:"文件不完整", unsafe_file:"文件有安全风险",
  login:"书库需要登录", busy:"服务繁忙", limited:"取书暂时受限", timeout:"等待文件超时", offline:"取书服务离线",
  invalid_file:"文件未通过检查", storage:"暂时无法保存", connection:"连接中断", expired:"查找已过期",
  unavailable:"文件暂不可用", model:"线索尚未确认", catalog:"书目还没查完", interrupted:"查找中断"
};
function paused(reason,context={}){
  const message=({
    expired:"上次查找已过期，请重新查找。",
    busy:"现在请求较多，请稍后重试。",
    connection:context.jobId?"连接中断了。恢复网络后可以接着查看原任务。":"连接中断了，请检查网络后重试。",
  })[reason];
  return {state:"retry",items:[],reason,message,expired:reason==="expired",...context};
}
function jobTransport(api, pace=670, acquire=()=>false) {
  return async function send(q,online,progress,choice,resume,replay,once=false) {
    const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
    let job, failures=0;
    const previous=jobId(resume);
    const allow=!previous && once!=="preview" && (!!acquire() || (once===true && !!choice && !replay));
    // A replay is a continuation, never permission to spend under changed settings.
    // Expire it before the server's 30 minute deduplication window ends.
    if (!previous && replay && (!jobId(replay.requestId) || replay.acquire!==allow ||
        !Number.isFinite(replay.at) || Date.now()<replay.at || Date.now()-replay.at>25*60*1000))
      return paused("expired");
    const ticket=previous ? null : replay || {requestId:requestKey(),acquire:allow,at:Date.now()};
    const body=previous ? null : {q,choice,acquire:allow,requestId:ticket.requestId};
    const pending=previous ? {jobId:resume} : ticket.requestId ? {pendingRequest:ticket} : {};
    if(pending.pendingRequest && progress(publicTrace([]),undefined,ticket)===false)return;
    const started=Date.now(),until=started+850000;
    // Only repeat a POST that the server can deduplicate. Resume never creates a job.
    for (;;) {
      try {
        const resumeOnly=allow && (failures>0 || !!replay);
        job=previous?await api("GET","/jobs/"+resume):await api("POST","/jobs",resumeOnly?{...body,resumeOnly:true}:body);
        break;
      } catch(e) {
        if(e?.message==="expired")return paused("expired");
        if(e?.message==="busy")return paused("busy",previous||failures||replay?pending:{});
        if ((!previous && !body.requestId) || ++failures>2)return paused("connection",pending);
        await delay(350*failures);
      }
    }
    if(job?.expired)return paused("expired");
    const saved=jobId(job?.id)?{jobId:job.id}:pending;
    let shown=-1,step=-1,last=0;
    failures=0;
    while (job && job.id && Date.now()<until) {
      const events=job.events || [];
      const done=job.status==="done";
      if(shown!==events.length){
        shown=events.length;
        const visible=events.filter(e=>e.stage!=="done");
        const groups=[];
        for (const e of visible) {
          const n=stageNumber(e.stage);
          if(!groups[n])groups[n]=[];
          groups[n].push(e);
        }
        const partial=[];
        if (!groups.length && progress(publicTrace([]),job.id)===false)return;
        for(let n=0;n<groups.length;n++){
          if(!groups[n])continue;
          partial.push(...groups[n]);
          if(n<step || (n===step && n!==groups.length-1))continue;
          if(n!==step){
            const remaining=last+pace-Date.now();
            if(remaining>0 && !previous && !done)await delay(remaining);
            last=Date.now();
            step=n;
          }
          if(progress(publicTrace(partial),job.id)===false)return;
        }
      }
      if(done){
        if(!job.result || !states[job.result.state] || !Array.isArray(job.result.items))return paused("connection",saved);
        return {...job.result, trace:publicTrace(events)};
      }
      await delay(Math.min(3200,(Date.now()-started>12000?1350:420)*Math.pow(2,failures)));
      try{
        job=await api("GET","/jobs/"+job.id);
        if(job?.expired)return paused("expired");
        failures=0;
      } catch(e) {
        if(e?.message==="expired")return paused("expired");
        if(e?.message==="busy")return paused("busy",saved);
        if(++failures>=5)return paused("connection",saved);
        if(progress({...publicTrace(events),reconnecting:true},job.id)===false)return;
        shown=-1;
      }
    }
    return paused("connection",saved);
  };
}
// Incremental SHA-256 works on the private HTTP page and WeChat without WebCrypto.
// Only one unfinished 64-byte block is retained between network chunks.
function fileHash() {
  const k = [
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
  ];
  const state=new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
  const words=new Uint32Array(64), tail=new Uint8Array(64);
  let length=0;
  const rotate=(x,n)=>(x>>>n)|(x<<(32-n));
  function block(data,p) {
    for(let j=0;j<16;j++,p+=4) words[j]=(data[p]<<24)|(data[p+1]<<16)|(data[p+2]<<8)|data[p+3];
    for(let j=16;j<64;j++){
      const x=words[j-15],y=words[j-2];
      words[j]=words[j-16]+words[j-7]+(rotate(x,7)^rotate(x,18)^(x>>>3))+(rotate(y,17)^rotate(y,19)^(y>>>10));
    }
    let a=state[0],b=state[1],c=state[2],d=state[3],e=state[4],f=state[5],g=state[6],h=state[7];
    for(let j=0;j<64;j++){
      const s=h+(rotate(e,6)^rotate(e,11)^rotate(e,25))+((e&f)^(~e&g))+k[j]+words[j];
      const u=(rotate(a,2)^rotate(a,13)^rotate(a,22))+((a&b)^(a&c)^(b&c));
      h=g;g=f;f=e;e=(d+s)|0;d=c;c=b;b=a;a=(s+u)|0;
    }
    state[0]+=a;state[1]+=b;state[2]+=c;state[3]+=d;
    state[4]+=e;state[5]+=f;state[6]+=g;state[7]+=h;
  }
  return {
    add(buf) {
      const data=new Uint8Array(buf);
      const partial=length%64;
      let pos=0;
      length+=data.length;
      if(partial) {
        pos=Math.min(data.length,64-partial);
        tail.set(data.subarray(0,pos),partial);
        if(pos+partial===64)block(tail,0);
        else return;
      }
      for(;pos+64<=data.length;pos+=64)block(data,pos);
      tail.set(data.subarray(pos),0);
    },
    finish() {
      const n=length%64;
      tail.fill(0,n);tail[n]=128;
      if(n>=56){block(tail,0);tail.fill(0);}
      const view=new DataView(tail.buffer);
      view.setUint32(56,Math.floor(length/0x20000000));view.setUint32(60,length*8);
      block(tail,0);
      return Array.from(state).map(x=>('00000000'+x.toString(16)).slice(-8)).join('');
    }
  };
}

async function startTransfer(call,path,channel){
  let id="";
  try{id=(await call("/transfers/start",{path,channel})).id;}catch(_){}
  const hash=fileHash();
  return {
    headers:id?{"X-FindAll-Transfer":id}:{},
    add:hash.add,
    verify() {
      const digest=hash.finish();
      const wanted=path==="/files/d2l-pytorch.pdf"?"9cd02effc91c699135a8eec22950bf969d64690f90373f1b6932149068c4a8da":path.slice(7,71);
      if(digest!==wanted)throw Error("digest");
      return async()=>{
        if(!id)return;
        for(let i=0;i<3;i++){
          try{if((await call("/transfers/confirm",{id,digest})).ok)return;}catch(_){}
          await new Promise(done=>setTimeout(done,250*(i+1)));
        }
      };
    }
  };
}

// Use a small bounded window so the phone never holds the whole PDF in memory.
async function receiveFile(file, getPart, append, tick, step=64*1024, windowSize=5, offset=0) {
  const total=file.bytes;
  if(!Number.isSafeInteger(total) || total<=0 || total>181000000)throw Error("size");
  const get=async start=>{
    const end=Math.min(total,start+step)-1;
    for(let attempt=0;attempt<6 && !stopped;attempt++){
      try {
        const block=await getPart(start,end);
        if(block && block.byteLength===end-start+1) return block;
      } catch (e) { if(e?.message==="expired") throw e; }
      await new Promise(resolve=>setTimeout(resolve,200*(attempt+1)));
    }
    throw Error("incomplete");
  };
  if(!Number.isSafeInteger(offset) || offset<0 || offset>=total || offset%step)throw Error("offset");
  if(offset)tick(Math.floor(offset*100/total));
  if(!Number.isInteger(step)||step<4||!Number.isInteger(windowSize)||windowSize<1||windowSize>8)throw Error("window");
  // Keep the window full, but only hash and write contiguous bytes. A failed
  // range leaves a resumable prefix even when later ranges finished first.
  let next=offset, stopped=false;
  const queue=[];
  function fill(){
    while(queue.length<windowSize && next<total){
      queue.push(get(next).catch(e=>e?.message==="expired"?e:null));
      next+=step;
    }
  }
  try{
    fill();
    while(offset<total){
      const chunk=await queue.shift();
      if(chunk instanceof Error)throw chunk;
      if(!chunk)throw Error("incomplete");
      if(offset===0){
        const magic=String.fromCharCode.apply(null,new Uint8Array(chunk,0,4));
        if(file.format==="PDF"?!magic.startsWith("%PDF"):!magic.startsWith("PK"))throw Error("format");
      }
      await append(chunk,offset);
      offset+=chunk.byteLength;
      tick(Math.floor(offset*100/total));
      fill();
    }
  }finally{ stopped=true; }
}
function makeFlow(send, draw, storage) {
  let rows = [],
    epoch = 0;
  const metadata = ({title,author,note,isbn})=>({title,author,note,isbn});
  const expired = q=>({q,items:[],state:"retry",reason:"expired",message:"临时文件已过期，重新查找即可下载。"});
  const collection = storage.get("collection");
  const saved = (Array.isArray(collection)?collection:[]).filter(s=>s?.item).map(s=>({
    ...s, item:metadata(s.item), key:s.item.files?.length?[s.item.title,s.item.author||s.item.note||""].join("|"):s.key
  }));
  if(collection)storage.set("collection",saved);
  const id = (item, row) =>
    item.files?.length?[item.title,item.author||item.note||""].join("|"):
      [item.isbn || item.id || item.ref, row.requested || ""].join("|");
  function render() {
    rows.forEach((r) => {
      r.label = r.state==="confirm" && r.intent==="acquire" ? "已匹配版本" :
        r.state==="confirm" && r.intent==="author" ? "按作者找书" :
        r.state==="confirm" && r.intent==="series" ? "选择分册" :
        r.catalogOnly ? "已确认书目" :
        r.state==="retry" && retryTitles[r.reason] ? retryTitles[r.reason] : states[r.state];
      r.retryLabel = r.jobId || r.pendingRequest ? "继续查找" : r.selected && ["stalled","upload_failed","timeout"].includes(r.reason) ? "重试这个版本" : "重新查找";
      r.canCheck = !["confirm","loading","download"].includes(r.state) && (["unknown", "retry", "empty", "readable","missing"].includes(r.state) || (r.items[0] && r.items[0].pdf_header) || !!(r.metrics && (r.metrics.file_issue||r.metrics.acquire_issue)) || (r.state!=="download" && !!r.trace?.providers?.some(p=>["error","timeout","offline","login","limited","cooldown"].includes(p.via))));
      if(r.state==="confirm" && r.intent==="acquire" && r.retryFree && r.prompt?.intent==="acquire"){
        r.canCheck=true;
        r.retryLabel="不使用额度，重新查找";
      }
      r.items.forEach((it,j) => {
        it.rowKey=it.choice||it.ref||it.id||String(j);
        it.saved=saved.some((s) => s.key === id(it, r));
      });
    });
    storage.set("last", rows);
    draw({
      rows,
      saved,
      finished: rows.filter((r) => !["loading","confirm"].includes(r.state)).length,
      pending: rows.filter((r) => r.state === "confirm").length,
    });
  }
  async function lookup(q, online, batch, index, context={}) {
    const match=(r,i)=>r.q===q && r.state==="loading" && (index===undefined ? !r.single : i===index);
    let ans;
    try {
      ans = await send(q, online, (trace,id,pendingRequest) => {
        if (epoch !== batch) return false;
        rows = rows.map((r,i) => match(r,i) ? {...r, trace, jobId:jobId(id)?id:undefined,pendingRequest} : r);
        render();
        return true;
      },context.selected?.choice, context.jobId, context.pendingRequest, context.once);
      if (!ans || !states[ans.state] || !Array.isArray(ans.items))
        throw Error();
    } catch (_) {
      ans = {
        state: "retry",
        items: [],
        message: "连接异常，请检查网络和找书服务后重试。",
      };
    }
    if (epoch !== batch) return;
    if(ans.state==="download")ans={...ans, validUntil:Date.now()+900000};
    const selected=context.selected && !ans.expired?{selected:context.selected,prompt:context.prompt}:{};
    rows = rows.map((r,i) => match(r,i) ? { q, ...selected, ...ans } : r);
    render();
  }
  function continueRow(i,context) {
    const q=rows[i].q;
    rows[i]={q,...context,single:true,state:"loading",items:[],message:context.selected?"正在查找选定版本的文件…":""};
    render();
    return lookup(q,true,epoch,i,context);
  }
  function retry(i){
    const row=rows[i];
    if(!row || !row.canCheck)return;
    if(row.prompt?.intent==="acquire" && !row.jobId && !row.pendingRequest){
      // Never replay a prior approval, including a failed free-copy fallback.
      let preview=row.prompt;
      while(preview.prompt?.intent==="acquire")preview=preview.prompt;
      return continueRow(i,{selected:preview.selected,prompt:preview.prompt,once:"preview"});
    }
    return continueRow(i,{selected:row.selected,prompt:row.prompt,jobId:row.jobId,pendingRequest:row.pendingRequest});
  }
  return {
    async search(text) {
      const list = splitList(text);
      if(list.length===rows.length && list.every((q,i)=>rows[i].q===q)){
        if(rows.some(r=>r.state==="loading"))return;
        const interrupted=rows.map((r,i)=>r.state==="retry"&&(r.jobId||r.pendingRequest)?i:-1).filter(i=>i>=0);
        if(interrupted.length)return Promise.all(interrupted.map(retry));
      }
      const batch = ++epoch;
      rows = list.map((q) => ({ q, items: [], state: "loading", message: "" }));
      render();
      const queue = Array.from(new Set(list));
      async function next() {
        while (queue.length && batch === epoch)
          await lookup(queue.shift(), false, batch);
      }
      await Promise.all([next(), next(), next()]);
    },
    resume() {
      const batch=++epoch;
      const continuing=new Map();
      const last=storage.get("last");
      rows = (Array.isArray(last)?last:[]).slice(0,10).filter(r=>r && typeof r.q==="string" && Array.isArray(r.items)).map((r,i) => {
        if(r.state==="download" && !(r.validUntil>Date.now()))return expired(r.q);
        if (r.trace && ["candidate","format_missing","platform","readable","catalog","choose"].includes(r.state) && !/纸书|纸质|有声|MOBI/i.test(r.q))
          return {q:r.q,items:[],state:"retry",message:"这是上次保存的书目。重新查找即可选择版本并获取文件。"};
        if (r.state === "loading") {
          if(jobId(r.jobId)) {
            if(r.single || !continuing.has(r.jobId))continuing.set(r.single?i:r.jobId,{r,i});
            return r;
          }
          return { ...r, state: "retry", message: "上次查询中断，请重试。" };
        }
        if (
          r.state === "readable" &&
          Date.now() / 1000 - (r.checked || r.items[0].checked) > 86400
        )
          return {
            ...r,
            state: "retry",
            message: "官网核验时间已超过一天，请重新核查。",
          };
        return r;
      });
      render();
      return Promise.all(Array.from(continuing.values(),({r,i})=>
        lookup(r.q,true,batch,r.single?i:undefined,{jobId:r.jobId,selected:r.selected,prompt:r.prompt})));
    },
    retry,
    changeFormat(i) {
      const row=rows[i];
      if(row?.state!=="missing" || row.tryFormat!=="PDF" || row.requested!=="EPUB" || row.selected)return;
      const q=row.q.replace(/(^|[^a-z])epub(?![a-z])/i,"$1PDF");
      if(q===row.q)return;
      rows[i]={...row,q};
      return continueRow(i,{});
    },
    select(i, j) {
      const r = rows[i];
      if (!r || !r.items[j]) return;
      if (r.state==="confirm" && r.items[j].choice)
        return continueRow(i,{selected:r.items[j],prompt:r,once:r.intent==="acquire"});
      if (r.state !== "choose") return;
      const missing = r.requested && !["纸质版", "纸书"].includes(r.requested);
      rows[i] = {
        ...r,
        options: r.items,
        items: [r.items[j]],
        state: missing ? "format_missing" : "catalog",
        message: missing
          ? "已选纸书版本，未核实 " + r.requested + "。"
          : "已选纸书版本，请按书号核对馆藏。",
      };
      render();
    },
    reset(i) {
      const r = rows[i];
      if (r?.prompt && r.state!=="loading") {
        let back=r.prompt;
        while(back.intent==="acquire" && back.prompt)back=back.prompt;
        rows[i]=back;
      }
      else if (r && r.options)
        rows[i] = {
          ...r,
          items: r.options,
          options: null,
          state: "choose",
          message: "请重新确认版本。",
        };
      render();
    },
    expire(path) {
      rows=rows.map(r=>r.items.some(t=>t.files?.some(f=>f.path===path))?expired(r.q):r);
      render();
    },
    save(i, j) {
      const r = rows[i],
        item = r.items[j],
        key = id(item, r);
      const idx = saved.findIndex((s) => s.key === key);
      if (idx < 0)
        saved.unshift({ key, item:metadata(item), label:r.label, query:item.title || r.q });
      else saved.splice(idx, 1);
      storage.set("collection", saved);
      render();
    },
    drop(i) {
      saved.splice(i, 1);
      storage.set("collection", saved);
      render();
    },
    clear() {
      epoch++;
      rows = [];
      render();
    },
  };
}
if (typeof module !== "undefined")
  module.exports = { fileHash, startTransfer, receiveFile, makeFlow, jobTransport, publicTrace, examples, splitList, states };
