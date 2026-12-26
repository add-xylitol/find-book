const assert=require('node:assert/strict');
const {makeFlow,jobTransport}=require('../miniprogram/flow');
const {setTimeout:delay}=require('node:timers/promises');
async function run(){
 const memory={},storage={get:k=>structuredClone(memory[k]),set:(k,v)=>memory[k]=structuredClone(v)};
 let screen;
 const draw=s=>screen=s;
 const started=[];
 const api=async(method,path,body)=>{
   assert.equal(path,"/jobs");started.push(body);
   if(body.choice==='first')await delay(45);
   if(body.choice==='old')return {expired:true};
   return {id:"test",events:[],status:"done",result:body.choice ?
    {state:body.choice==="first"?"missing":"download",items:body.choice==="first"?[]:[{title:'同名',files:[{format:'EPUB'}]}]}:
    {state:"confirm",items:[{choice:"first",author:"甲"},{choice:"second",author:"乙"},{choice:"old",author:"丙"}]}};
 };
 const init=()=>makeFlow(jobTransport(api,0,()=>false),draw,storage);
 let f=init();
 await f.search("同名\n同名");
 assert.equal(started.length,1);
 assert.equal(screen.pending,2);
 await Promise.all([f.select(0,0),f.select(1,1),f.select(0,1)]);
 assert.equal(started.length,3);
 assert.deepEqual(screen.rows.map(x=>x.state),['missing','download']);
 assert.equal(screen.rows[1].selected.author,'乙');
 assert.equal(screen.rows[0].selected.author,'甲');
 await f.retry(0);
 assert.equal(started.at(-1).choice,'first');
 f=init();f.resume();f.reset(0);
 assert.equal(screen.rows[0].state,'confirm');
 await f.select(0,2);
 assert.equal(screen.rows[0].expired,true);
 await f.retry(0);
 assert.equal(screen.rows[0].state,'confirm');
 assert(!started.at(-1).choice);
 const p=f.select(0,0);f.clear();await p;
 assert.equal(screen.rows.length,0);
 console.log('PASS duplicate titles, race, double click, retry binding, reload, expired choice, stale response');
}
run().catch(e=>{console.error(e);process.exitCode=1});
