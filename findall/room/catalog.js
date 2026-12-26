// A view adapter for the site's existing flow.js. No demo data or extra book requests.
(() => {
  "use strict";
  const base = "/findall";
  const mediaPath = /^\/files\/(?:[a-f0-9]{64}\.(?:pdf|epub)|d2l-pytorch\.pdf)$/;
  const validFile = f => f && mediaPath.test(f.path) &&
    ["PDF","EPUB"].includes(f.format) && f.path.endsWith("."+f.format.toLowerCase()) &&
    Number.isSafeInteger(f.bytes) && f.bytes > 0 && f.bytes <= 181000000;

  async function json(method, path, data, signal, timeout=15000) {
    if (signal?.aborted) throw Error("cancelled");
    const ctrl=new AbortController();
    const stop=()=>ctrl.abort();
    const timer=setTimeout(stop,timeout);
    signal?.addEventListener("abort",stop,{once:true});
    try {
      const response=await fetch(base+path,{method,signal:ctrl.signal,credentials:"omit",
        headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
      if (response.status===409 || response.status===404) return {expired:true};
      if (response.status===429) throw Error("busy");
      if (!response.ok) throw Error("unavailable");
      return await response.json();
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort",stop);
    }
  }

  // Keep the query IDs, deduplication, polling and choices in the shared transport.
  // Read the raw tail as well: grouped trace steps cannot decrease on a fallback.
  let run=new AbortController();
  function cancel() {run.abort();run=new AbortController()}
  async function send(q,online,progress,...rest) {
    const signal=run.signal;
    let tail;
    async function api(method,path,data) {
      const job=await json(method,path,data,signal);
      const events=job.events;
      if (Array.isArray(events)) tail=events[events.length-1];
      return job;
    }
    const pace=matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 760;
    const reply=await jobTransport(api,pace)(q,online,(t,...id)=>{
      if (signal.aborted) return false;
      const phase=tail?.stage;
      // A poll may contain several stages. Do not fast-forward the first
      // stages, but do follow later fallback events back to the shelves.
      if (phase && !["done","source"].includes(phase) && stageNumber(phase)<=t.step)
        t.actual=phase;
      return progress(t,...id);
    },...rest);
    if (reply?.state==="download" && !reply.items.some(t=>t.files?.some(validFile))) {
      return {state:"retry",reason:"invalid_file",items:[],message:"文件未通过检查，请重试。"};
    }
    return reply;
  }

  // Identical transfer windows, digest check and receipt protocol to desk.html.
  const active=new Set(), labels=new Map();
  let paused;
  const receipt=(path,data)=>json("POST",path,data,null,3200);
  function mark(path,label,percent=0,error=false) {
    const state={label,percent,error,busy:active.has(path)};
    if(label)labels.set(path,state);else labels.delete(path);
    for(const b of document.querySelectorAll("#list button.file"))
      if(b.dataset.path===path) paint(b);
  }
  function paint(b) {
    const status=labels.get(b.dataset.path);
    const busy=!!status?.busy;
    b.disabled=busy;b.setAttribute("aria-busy",String(busy));
    b.style.setProperty("--done",(status?.percent||0)+"%");
    b.dataset.error=String(!!status?.error);
    b.querySelector("span").textContent=status?.label||("下载 "+b.dataset.format);
  }
  async function download(file,expire,done) {
    const {path,bytes,format}=file;
    if (!validFile(file)||active.has(path))return;
    const resume=paused?.path===path && paused.bytes===bytes && paused.until>Date.now();
    const state=resume?paused:{path,bytes,buffers:[],offset:0};
    if(paused && !resume)mark(paused.path,"");
    paused=null;
    const pct=()=>Math.floor(100*state.offset/bytes);
    active.add(path);mark(path,format+" "+pct()+"%",pct());
    let label="",error=false;
    try {
      const ticket=state.ticket ||= await startTransfer(receipt,path,"web");
      async function getPart(start,end) {
        const r=await fetch(base+path,{credentials:"omit",signal:AbortSignal.timeout(45000),
          headers:{...ticket.headers, Range:"bytes="+start+"-"+end}});
        if (r.status===404 || r.status===410) throw Error("expired");
        if (r.status!==206 || r.headers.get("Content-Range")!=="bytes "+start+"-"+end+"/"+bytes)throw Error("range");
        return r.arrayBuffer();
      }
      await receiveFile(file,getPart,block=>{
        ticket.add(block);state.buffers.push(block);state.offset+=block.byteLength;
      },n=>mark(path,n===100?"正在校验":format+" "+n+"%",n),
      bytes>2*1024*1024?1024*1024:128*1024,5,state.offset);
      const confirm=ticket.verify();
      const blob=new Blob(state.buffers,{type:format==="PDF"?"application/pdf":"application/epub+zip"});
      const url=URL.createObjectURL(blob),link=document.createElement("a");
      link.href=url;
      link.download=file.name||"找一切."+format.toLowerCase();
      document.body.append(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),60000);
      void confirm();
      label=format+" 已下载";
      done(path);
    } catch(e) {
      if (e.message==="expired"){expire(path);return}
      error=true;
      if(e.message==="incomplete" && state.offset>0 && state.offset<bytes) {
        state.until=Date.now()+300000;
        paused=state;
        const until=state.until;
        setTimeout(()=>{if(paused?.until===until && paused.path===path){paused=null;mark(path,"")}},300000);
        label="继续 "+format+" "+pct()+"%";
      } else label=e.message==="digest"?"校验失败，重试 "+format:"重试 "+format;
    } finally {
      active.delete(path);mark(path,label,pct(),error);
    }
  }
  window.addEventListener("online",()=>{
    if(paused && paused.until>Date.now()){
      const button=[...document.querySelectorAll('#result:not([hidden]) button.file')].find(
        b=>b.dataset.path===paused.path && Number(b.dataset.bytes)===paused.bytes);
      button?.click();
    }
  });
  window.catalog=Object.freeze({send,cancel,validFile,paint,download});
})();
