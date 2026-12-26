// Offline regression for the production room UI, actual flow.js and real cat footage.
// Only localhost. Interactive jobs and PDF/EPUB bytes are fixtures, never real book requests.
const assert=require('node:assert/strict');
const puppeteer=require('puppeteer-core');
const fs=require('node:fs'), http=require('node:http'),path=require('node:path');
const {createHash}=require('node:crypto');
const {setTimeout:delay}=require('node:timers/promises');
const room=path.resolve(__dirname,'../room');
const sample=Buffer.from('%PDF-1.4\n'+'test'.repeat(320)+'\n%%EOF');
const file={name:'fixture.pdf',format:'PDF',bytes:sample.length,
  path:'/files/'+createHash('sha256').update(sample).digest('hex')+'.pdf'};
const book={title:'澄明的夜',author:'黎安',files:[file]};
const choice='b'.repeat(32)+'.1';
const found={state:'download',items:[book]};
const choose={state:'confirm',intent:'author',writer:'黎安',items:[{title:book.title,author:book.author,choice}]};
const empty={state:'missing',message:'暂未找到',items:[]};
const posts=[],jobs=new Map();
let blockVideos=false,expire=false,bad=false,receipts=0;
let openAisle;
const coldCache=new Promise(done=>{openAisle=done});
function respond(res,body,status=200){
  res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(body));
}
const server=http.createServer(async(req,res)=>{
  const url=new URL(req.url,'http://127.0.0.1');
  const key=url.pathname.replace(/^\/findall/,'');
  if(req.method==='POST'){
    let raw='';for await(const chunk of req)raw+=chunk;
    const body=JSON.parse(raw);
    if(key==='/transfers/start')return respond(res,{id:'fixture'});
    if(key==='/transfers/confirm'){receipts++;return respond(res,{ok:true})}
    if(key!=='/jobs')return respond(res,{},404);
    posts.push(body);
    const {q}=body;
    const id=posts.length.toString(16).padStart(32,'0');
    const job={id,events:[],status:'done',result:found};jobs.set(id,job);
    if(q==='黎安'&&!body.choice)job.result=choose;
    if(q==='空')job.result=empty;
    if(q==='伪命中')job.result={state:'download',items:[{...book,files:[]}]};
    if(q==='再试'&&posts.filter(p=>p.q===q).length===1)
      job.result={state:'retry',reason:'timeout',items:[]};
    if(['慢','等待','中止'].includes(q)){
      job.status='active';job.events=[{stage:'wave',ms:0,label:'查书',names:[]}];
    }
    if(q==='切换 EPUB')job.result={...empty,tryFormat:'PDF',requested:'EPUB'};
    return respond(res,job);
  }
  if(key.startsWith('/jobs/'))return respond(res,jobs.get(key.split('/').pop()));
  if(key===file.path){
    if(expire)return respond(res,{},410);
    res.writeHead(206,{'Content-Type':'application/pdf','Content-Range':'bytes 0-'+(sample.length-1)+'/'+sample.length});
    const copy=Buffer.from(sample);if(bad)copy[15]=65;return res.end(copy);
  }
  const name=key==='/'?'index.html':key.slice(1);
  const fn=name==='flow.js'?path.resolve(room,'../miniprogram/flow.js'):path.join(room,name);
  const ext=path.extname(fn);
  if(/-(051\.webp|track\.mp4)$/.test(name))await coldCache;
  if((!fn.startsWith(room+'/') && name!=='flow.js') || !fs.existsSync(fn) || blockVideos&&ext==='.mp4')return respond(res,{},404);
  const total=fs.statSync(fn).size, range=req.headers.range?.match(/^bytes=(\d+)-(\d*)$/);
  const start=range?Number(range[1]):0,end=range?.[2]?Number(range[2]):total-1;
  res.writeHead(range?206:200,{'Content-Type':{'.html':'text/html; charset=utf-8','.js':'application/javascript','.css':'text/css','.webp':'image/webp','.mp4':'video/mp4','.svg':'image/svg+xml'}[ext],
   'Content-Length':end-start+1,'Accept-Ranges':'bytes',...(range?{'Content-Range':'bytes '+start+'-'+end+'/'+total}:{})});
  fs.createReadStream(fn,{start,end}).pipe(res);
});
(async()=>{
  await new Promise(done=>server.listen(0,'127.0.0.1',done));
  const app='http://127.0.0.1:'+server.address().port+'/findall/';
  const browser=await puppeteer.launch({executablePath:process.env.CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true,args:['--disable-extensions','--disable-background-networking','--mute-audio']});
  try{
    const p=await browser.newPage(), errors=[];
    p.setDefaultTimeout(15000);
    p.on('pageerror',e=>errors.push(e.message));
    await p.setViewport({width:390,height:844,isMobile:true,hasTouch:true});
    await p.goto(app,{waitUntil:'domcontentloaded'});
    const click=async selector=>{await p.waitForSelector(selector,{visible:true});await p.click(selector)};
    const input=async text=>p.$eval('#query',(el,s)=>{el.value=s;el.dispatchEvent(new Event('input'));el.form.requestSubmit()},text);
    const visible=selector=>p.waitForSelector(selector,{visible:true});
    const state=phase=>p.waitForSelector('main[data-phase="'+phase+'"]');
    const shot=name=>p.waitForSelector('#screen[data-shot="'+name+'"]');
    const bay=()=>p.$eval('#screen',e=>e.dataset.bay);
    const last=()=>Array.from(jobs.values()).at(-1);
    const event=stage=>last().events.push({stage,ms:100,label:stage});
    const again=()=>click('#again');
    const result=()=>visible('#result:not([hidden])');
    const jump=()=>p.$eval('#skip',e=>e.click());
    await p.waitForFunction(()=>document.querySelector('#action img')?.naturalWidth>0);
    await input('慢');await state('wave');await delay(500);
    assert(await p.$('main.between-scenes'));
    assert.equal(await p.$eval('#proscenium',n=>getComputedStyle(n).opacity),'1');
    assert.equal(await p.$eval('#desk',n=>getComputedStyle(n).opacity),'0');
    openAisle();await shot('track');assert.equal(await p.$('main.between-scenes'),null);
    console.log('PASS cold video and cover, cat remains visible until the aisle paints');
    await shot('look');event('edition');await state('edition');
    event('acquire');await state('acquire');await shot('reach');await delay(1550);
    assert(await p.$eval('#screen video.on',v=>v.paused&&v.currentTime<1.3));
    assert.equal(await p.$('#list .file'),null);
    event('fallback');await state('fallback');await shot('look');
    event('upload');await state('upload');event('validated');await state('validated');
    assert.equal(await p.$('#list .file'),null);
    last().status='done';await result();await visible('.file');await shot('carry');
    assert.equal(posts.length,1);
    console.log('PASS real motions, source fallback, validation before delivery');
    await again();await input('黎安');await result();const aisle=await bay();
    await click('.item .actions button');await visible('.file');assert.equal(await bay(),aisle);
    assert.equal(posts.at(-1).choice,choice);assert.equal(posts.at(-1).q,'黎安');
    await click('.item .links button');await click('#shelf');await visible('.saved');
    await click('#close');await click('article>.links button');await state('confirm');
    assert.equal(await p.$('.file'),null);assert.equal(posts.length,3);
    console.log('PASS select / reselect on the same shelf, save without requery');
    await again();await input('中止');await state('wave');const cancelled=last();
    await click('#stop');await input('等待');await state('wave');await jump();
    assert.equal(await p.$('#result:not([hidden])'),null);
    const count=posts.length;
    await p.reload({waitUntil:'domcontentloaded'});await state('wave');
    cancelled.status='done';last().status='done';last().result=empty;
    await state('missing');await result();assert.equal(posts.length,count);
    assert.equal(await p.$('#list .file'),null);
    console.log('PASS skip, cancel, ignore stale reply, GET-only recovery');
    await p.emulateMediaFeatures([{name:'prefers-reduced-motion',value:'reduce'}]);
    await again();await input('再试');await state('retry');
    await click('article>.links button:last-child');await state('download');await shot('299');
    bad=true;await click('.file');await visible('.file[data-error=true]');assert.equal(receipts,0);
    bad=false;expire=true;await click('.file');await state('retry');await shot('377');expire=false;
    assert.equal(await p.$('.file'),null);
    await again();await input('伪命中');await state('retry');await shot('377');
    await again();await input('切换 EPUB');await state('missing');await click('article>.links button:first-child');
    await state('download');assert.equal(posts.at(-1).q,'切换 PDF');
    console.log('PASS retry, corrupt/expired/absent files, PDF alternative, reduced motion');
    await again();await input('等待\n空\n空\n黎安');await result();
    assert.equal(await p.$$eval('#list article',a=>a.length),4);
    assert.equal(posts.filter(b=>b.q==='空').length,1);
    const pending=Array.from(jobs.values()).find(x=>x.status==='active');pending.status='done';
    await visible('.file');assert(await p.$('#list article[data-state=confirm]'));
    await again();await input(Array(11).fill('个人').join('\n'));await visible('#error');
    await p.emulateMediaFeatures([{name:'prefers-reduced-motion',value:'no-preference'}]);
    blockVideos=true;
    await p.goto(app+'?q='+encodeURIComponent('空')+'#pair=old',{waitUntil:'domcontentloaded'});
    await result();await shot('377');assert.equal(await p.evaluate(()=>location.hash),'');
    assert.deepEqual(errors,[]);
    assert(posts.every(p=>p.acquire===false && /^[0-9a-f]{32}$/.test(p.requestId)));
    console.log('PASS batch deduplication, result before slowest, query link, media failure');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>server.close());
