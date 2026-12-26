// Exercise the built, versioned UI on loopback. No user queries, jobs or downloads.
// Run node tests/room-portrait.cjs with a local preview on port 8874.
const assert=require('node:assert/strict');
const puppeteer=require('puppeteer-core');
const {setTimeout:pause}=require('node:timers/promises');
const root=new URL(process.env.ROOM_BASE||'http://127.0.0.1:8874/findall/');
assert(['127.0.0.1','localhost','[::1]'].includes(root.hostname));
async function check(b,legacy){
  const p=await b.newPage(),errors=[],assets=[];
  p.setDefaultTimeout(12000);
  p.on('pageerror',e=>errors.push(e.message));
  p.on('response',r=>{if(r.status()>=400)errors.push(r.url())});
  p.on('request',r=>{if(r.url().startsWith('http'))assets.push(r.url().split('/').pop())});
  if(legacy)await p.evaluateOnNewDocument(()=>Object.defineProperty(window,'VideoFrame',{value:undefined}));
  const wait=clip=>p.waitForSelector('#stage[data-clip="'+clip+'"]');
  try{
    await p.setViewport({width:1440,height:860});
    await p.goto(root.href,{waitUntil:'domcontentloaded'});
    await wait('breathe');
    const kind=()=>p.$eval('#action',a=>a.firstElementChild.tagName);
    assert.equal(await kind(),legacy?'IMG':'CANVAS');
    assert(assets.includes(legacy?'breathe.webp':'breathe.mp4'));
    if(!legacy){
      await p.mouse.move(171,278);await wait('follow');await pause(360);
      assert(assets.includes('l0.webp'));
      assert(!assets.includes('r0.webp')&&!assets.includes('left.webp')&&!assets.includes('right.webp'));
      await p.mouse.move(1310,280);await pause(430);
      assert(assets.includes('r0.webp'));
      await p.focus('#query');await wait('read');
      await p.keyboard.type('Test');await pause(460);
      assert(assets.includes('d0.webp')&&!assets.includes('reading.webp'));
      await p.$eval('#query',q=>q.blur());await wait('breathe');
      await p.$eval('#pet',pet=>pet.click());await wait('scratch');
      await p.focus('#query');await pause(220);
      assert(await p.$('#stage[data-clip=scratch]'));
      await wait('read');
    }
    await p.emulateMediaFeatures([{name:'prefers-reduced-motion',value:'reduce'}]);
    await wait('rest');assert.equal(await kind(),'IMG');
    await p.emulateMediaFeatures([{name:'prefers-reduced-motion',value:'no-preference'}]);
    await wait('breathe');
    assert(!assets.includes('jobs'));assert.deepEqual(errors,[]);
    console.log('PASS',legacy?'fallback':'video, pose paging, typing and scratch','and motion preference');
  }finally{await p.close()}
}
(async()=>{
 const b=await puppeteer.launch({headless:true,executablePath:process.env.CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 try{await check(b,false);await check(b,true)}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
