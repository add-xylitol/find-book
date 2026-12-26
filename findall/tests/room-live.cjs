// Opt-in smoke test. Two real searches for the public text of the Labour Contract Law.
// Use a fresh Chrome context and remove the test downloads when both hash checks finish.
const assert=require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), os=require('node:os');
const {createHash}=require('node:crypto');
const {setTimeout:delay}=require('node:timers/promises');
const puppeteer=require('puppeteer-core');
const base=new URL(process.env.BASE || 'http://127.0.0.1:8874/findall/');
const q=process.env.BOOK||'劳动合同法';
async function check(browser, format, dir) {
  const mobile=format==='epub';
  const ctx=await browser.createBrowserContext({downloadBehavior:{policy:'allow',downloadPath:dir}});
  const page=await ctx.newPage(), errors=[];
  let jobs=0,ranges=0;
  try {
    await page.setViewport({width:mobile?390:1376,height:mobile?844:880,isMobile:mobile,hasTouch:mobile});
    if(mobile)await page.emulateMediaFeatures([{name:'prefers-reduced-motion',value:'reduce'}]);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',r=>{
      if(new URL(r.url()).pathname==='/findall/jobs' && r.method()==='POST')jobs++;
    });
    page.on('response',r=>{
      if(new URL(r.url()).pathname.startsWith('/findall/files/')&&r.status()===206)ranges++;
    });
    const url=new URL(base);
    if(mobile)url.searchParams.set('q',q);
    else if(url.hostname==='shengyimoshi.cn'){url.pathname='/';url.search='?app=findall'}
    await page.goto(url.href,{waitUntil:'domcontentloaded',timeout:40000});
    await page.waitForSelector('meta[name="findall-room"]');
    if(!mobile){
      await page.waitForSelector('#query',{visible:true});
      await page.type('#query',q);await page.keyboard.press('Enter');
    }
    const selector='button.file.'+format;
    await page.waitForSelector('#result:not([hidden])',{timeout:90000});
    const summary=await page.$eval('#result',n=>n.innerText.replaceAll('\n',' ').slice(0,110));
    assert(summary.includes(q) && summary.includes('PDF') && summary.includes('EPUB'), summary);
    const file=await page.$eval(selector,b=>({path:b.dataset.path,bytes:+b.dataset.bytes}));
    const receipt=page.waitForResponse(r=>new URL(r.url()).pathname==='/findall/transfers/confirm'&&r.ok(),{timeout:50000});
    if(mobile)await page.tap(selector);else await page.click(selector);
    const confirmed=await (await receipt).json();assert.equal(confirmed.ok,true);
    let name;
    for(let n=0;n<100;n++){
      name=fs.readdirSync(dir).find(x=>x.toLowerCase().endsWith('.'+format));
      if(name)break;
      await delay(100);
    }
    assert(name,'missing download');
    const body=fs.readFileSync(path.join(dir,name));
    assert.equal(body.length,file.bytes);
    assert.equal(body.subarray(0,mobile?2:4).toString(),mobile?'PK':'%PDF');
    assert.equal(file.path,'/files/'+createHash('sha256').update(body).digest('hex')+'.'+format);
    assert.deepEqual(errors,[]);assert.equal(jobs,1);assert(ranges>0);
    console.log('PASS',mobile?'mobile viewport':'desktop',format,file.bytes,'bytes, SHA-256, receipt, one job, ranges',ranges);
  } finally {await ctx.close()}
}
(async()=>{
  const browser=await puppeteer.launch({headless:true,executablePath:process.env.CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    args:['--disable-extensions','--disable-background-networking','--mute-audio']});
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'findall-room-'));
  try{
    await check(browser,'pdf',dir);
    await check(browser,'epub',dir);
  }finally{
    await browser.close();fs.rmSync(dir,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1});
