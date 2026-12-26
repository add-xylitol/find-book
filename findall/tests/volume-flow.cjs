const assert = require('node:assert/strict');
const {makeFlow, jobTransport}=require('../miniprogram/flow');
const choice = (n) => ({title:'奇境第一册',author:'李某',choice:String(n).repeat(32)+'.0'});
const list={state:'confirm',intent:'series',series:'奇境',items:[choice(1),choice(2)]};
const preview={state:'confirm',intent:'acquire',items:[choice(3)]};
const other={state:'confirm',intent:'acquire',retryFree:true,items:[choice(4)]};
const failed={state:'retry',reason:'unavailable',items:[]};
(async()=>{
 let view,requests=[];
 const queue=[list,preview,other,failed,preview];
 const api=async(method,path,body)=>{
    requests.push(body);
    return {status:'done',id:'2'.repeat(32),
        events:[{stage:'queued',label:'已收到'},{stage:'confirm',label:'确认'}],result:queue.shift()};
 };
 const f=makeFlow(jobTransport(api,120),d=>view=d,{get:()=>null,set:()=>{}});
 const previousTimeout=global.setTimeout;
 let waits=0;
 global.setTimeout=(fn)=>{ waits++; fn(); };
 try {await f.search("奇境");} finally { global.setTimeout=previousTimeout; }
 assert.equal(view.rows[0].label,"选择分册");
 assert.equal(waits,0,"a finished lookup must not wait on artificial stage timers");
 await f.select(0,0);
 await f.select(0,0);
 await f.select(0,0);
 assert.equal(view.rows[0].label,"文件暂不可用");
 await f.retry(0);
 assert.deepEqual(requests.map(r=>r.acquire),[false,false,true,true,false]);
 assert.equal(requests.at(-1).choice,choice(1).choice);
 f.reset(0);
 assert.equal(view.rows[0].intent,'series');
 queue.push(list,preview,other,preview);
 await f.search("奇境");
 await f.select(0,0);
 await f.select(0,0);
 assert.equal(view.rows[0].canCheck,true);
 assert.equal(view.rows[0].retryLabel,'不使用额度，重新查找');
 await f.retry(0);
 assert.equal(requests.at(-1).choice,choice(1).choice);
 assert.equal(requests.at(-1).acquire,false);
 assert.equal(view.rows[0].items[0].choice,choice(3).choice);
 console.log("PASS series selection, no artificial delay, explicit fallback consent and retry binding");
})().catch(e=>{console.error(e);process.exitCode=1});
