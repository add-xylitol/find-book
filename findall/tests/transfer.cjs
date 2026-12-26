const assert=require('node:assert/strict'), crypto=require("node:crypto"),{fileHash,startTransfer}=require('../miniprogram/flow.js');
(async()=>{
for (const n of [0,1,3,55,56,57,63,64,65,84,127,128,300,1407,100009,2500000]){
 const data=crypto.randomBytes(n), h=fileHash()
 for(let i=0;i<n;i+=53)h.add(data.subarray(i,i+53));
 assert.equal(h.finish(),crypto.createHash('sha256').update(data).digest('hex'))
}
let events=[];
const ticket=await startTransfer(async (path,data)=>{events.push(path);return {id:"t"}},'/files/'+'0'.repeat(64)+'.pdf','web');
ticket.add(new Uint8Array([1,2,3]).buffer);
assert.throws(()=>ticket.verify(),/digest/);
assert.deepEqual(events,['/transfers/start']);
console.log("PASS SHA-256 test vectors, varied block boundaries, corrupt file does not confirm");
})().catch(e=>{console.error(e);process.exit(1)});
