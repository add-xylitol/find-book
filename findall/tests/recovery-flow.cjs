const assert=require("node:assert/strict");
const {makeFlow,jobTransport,publicTrace}=require("../miniprogram/flow");
const id="8".repeat(32), saved="7".repeat(32);
const done=(result)=>({id,status:"done",events:[],result});
const available={state:"download",items:[{title:"某书",files:[{format:"PDF"}]}]};
const running={id,status:"running",events:[{stage:"queued",label:"等待",ms:0}]};
const choice={choice:saved+".0",author:"某作家",title:"某书"};
function page(api,storage={},acquire=()=>false){
  let screen;
  const flow=makeFlow(jobTransport(api,0,acquire),x=>{screen=x;},{
    get:k=>structuredClone(storage[k]),set:(k,v)=>{storage[k]=structuredClone(v);}
  });
  return {flow,get first(){return screen.rows[0]},get rows(){return screen.rows}};
}
const timer=global.setTimeout;
global.setTimeout=(fn)=>timer(fn,0);
async function tests(){
  {
    const sent=[];
    const p=page((method,path,body)=>{
      sent.push(body);
      if(body.choice) return done({state:"retry",reason:"invalid_file",items:[]});
      return done({state:"confirm",intent:"acquire",items:[choice]});
    });
    await p.flow.search("目录命中");
    assert.equal(p.first.label,"已匹配版本");
    await Promise.all([p.flow.select(0,0),p.flow.select(0,0)]);
    assert.equal(p.first.reason,"invalid_file");
    await p.flow.retry(0);
    assert.deepEqual(sent.map(r=>[r.acquire,!!r.choice]),[[false,false],[true,true],[false,false]]);
    console.log("PASS one explicit approval, double click ignored, invalid file retried read-only");
  }
  {
    const seen=[],store={};
    let offline=true;
    function api(method,path,body){
      seen.push({method,path,body});
      if(method==="POST") return body.choice?running:done({state:"confirm",items:[choice]});
      if(offline) throw Error("offline");
      return done(available);
    }
    let p=page(api,store,()=>true);
    await p.flow.search("某作家");
    await p.flow.select(0,0);
    assert.equal(p.first.state,"retry");
    assert.equal(p.first.jobId,id);
    assert.equal(p.first.retryLabel,"继续查找");
    offline=false;
    p=page(api,store,()=>true);
    await p.flow.resume();
    await p.flow.retry(0);
    assert.equal(p.first.state,"download");
    assert.equal(p.first.selected.author,"某作家");
    assert.equal(seen.filter(x=>x.method==="POST").length,2);
    assert.equal(seen.at(-1).path,"/jobs/"+id);
    console.log("PASS 5 lost polls, restart and resume selected edition by GET, no second acquisition");
  }
  {
    const posts=[],store={};
    let down=true;
    const api=(method,path,body)=>{
      posts.push(body);
      if(down)throw Error("drop all replies");
      return done(available);
    };
    let p=page(api,store,()=>true);
    await p.flow.search("某书");
    assert.equal(p.first.state,"retry");
    assert.match(p.first.pendingRequest.requestId,/^[a-f\d]{32}$/);
    down=false;
    p=page(api,store,()=>true);await p.flow.resume();
    await p.flow.search("某书");
    assert.equal(p.first.state,"download");
    assert.equal(posts.length,4);
    assert.equal(new Set(posts.map(x=>x.requestId)).size,1);
    assert.deepEqual(posts.map(x=>!!x.resumeOnly),[false,true,true,true]);
    console.log("PASS 3 lost submissions, one request ID across reload and resubmit");
  }
  {
    const p=page(()=>{throw Error("busy")});
    await p.flow.search("繁忙");
    assert.equal(p.first.reason,"busy");
    assert.equal(p.first.message.includes("重试"),true);
    let n=0;
    const q=page(()=>{n++;throw Error("busy")});
    await q.flow.search("限流");
    assert.equal(n,1);
    console.log("PASS 429 keeps the input, no automatic retry storm");
  }
  {
    let calls=0;
    const q=page((method,path,body)=>{
      calls++;
      if(body.q==="另一行")return done(available);
      if(body.q.endsWith("EPUB"))return done({state:"missing",reason:"format",requested:"EPUB",tryFormat:"PDF",items:[]});
      assert.equal(body.q,"书名 PDF");
      return done(available);
    });
    await q.flow.search("书名 EPUB\n另一行");
    assert.equal(calls,2);
    await q.flow.changeFormat(0);
    assert.equal(q.first.state,"download");
    assert.equal(q.first.q,"书名 PDF");
    assert.equal(q.rows[1].state,"download");
    await q.flow.changeFormat(0);
    assert.equal(calls,3);
    console.log("PASS explicit format change only touches one row");
  }
  {
    let allow=true,n=0;
    const p=page(()=>{n++;throw Error("network")},{},()=>allow);
    await p.flow.search("一本书");
    allow=false;
    await p.flow.retry(0);
    assert(p.first.expired);
    assert.equal(n,3);
    console.log("PASS changed quota setting cancels ambiguous replay");
  }
  {
    const t=publicTrace([{stage:"source",label:"甲",via:"error",count:0,ms:120},
      {stage:"acquire",label:"乙",ms:135}]);
    assert.equal(t.switching,true);
    assert(!publicTrace([{stage:"source",label:"A",via:"skip",count:0,ms:0}]).switching);
    console.log("PASS switching only after a real route failure");
  }
}
tests().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>{global.setTimeout=timer});
