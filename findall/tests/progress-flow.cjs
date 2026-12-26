const assert = require("node:assert/strict");
const {publicTrace} = require("../miniprogram/flow.js");
const events = [
 {stage:"edition",ms:1,label:"已选择"},
 {stage:"receiving",ms:10000,label:"正在接收文件",received:5242880}
];
assert.equal(publicTrace(events).received,5242880);
assert.equal(publicTrace(events).step,3);
events.push({stage:"upload",ms:80000,label:"正在上传"});
assert.equal(publicTrace(events).step,4);
assert.equal(publicTrace(events).received,undefined);
events.push({stage:"receiving",ms:90000,label:"x",received:-5});
assert.equal(publicTrace(events).received,undefined);
console.log("PASS display only current valid transfer progress");
const {receiveFile}=require("../miniprogram/flow.js");
(async()=>{
 const starts=[],received=[];
 let release;
 const blocked=new Promise(resolve=>release=resolve);
 const download=receiveFile({bytes:24,format:"PDF"},async(start,end)=>{
   starts.push(start);
   if(start===8)await blocked;
   return start===0?new TextEncoder().encode("%PDF-1.4").buffer:new Uint8Array(end-start+1).buffer;
 },(block,offset)=>{received.push(offset)},()=>{},8,2);
 await new Promise(r=>setTimeout(r,10));
 assert.deepEqual(starts,[0,8,16]);
 assert.deepEqual(received,[0]);
 release();await download;
 assert.deepEqual(received,[0,8,16]);
 console.log("PASS slow second range never blocks scheduling or reorders the file");
})().catch(e=>{console.error(e);process.exitCode=1});
