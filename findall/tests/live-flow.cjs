const assert=require('node:assert/strict');
const {makeFlow,receiveFile}=require('../miniprogram/flow');
(async()=>{
  const path='/files/'+'f'.repeat(64)+'.pdf';
  const store={};
  const storage={get:k=>store[k],set:(k,v)=>{store[k]=JSON.parse(JSON.stringify(v))}};
  let view, calls=0;
  const flow=makeFlow(async q=>{
    calls++;
    return {state:'download',items:[{id:path,title:q,files:[{path}]}]};
  },v=>{view=v},storage);
  await flow.search('测试书');
  flow.save(0,0);
  assert(!JSON.stringify(store.collection).includes('/files/'));
  let attempts=0;
  await assert.rejects(receiveFile({bytes:512,format:'PDF'},async()=>{
    attempts++;
    throw Error("expired");
  },()=>{},()=>{}),/expired/);
  assert.equal(attempts,1);
  flow.expire(path);
  assert.equal(view.rows[0].reason,'expired');
  assert.equal(calls,1);
  await flow.retry(0);
  assert.equal(calls,2);
  store.last[0].validUntil=0;
  flow.resume();
  assert.equal(view.rows[0].state,'retry');
  assert.equal(calls,2);
  console.log('PASS expired files, manual retry, no stale downloads in saved list');
})().catch(e=>{console.error(e);process.exit(1)});
