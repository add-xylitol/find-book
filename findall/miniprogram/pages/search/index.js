const { startTransfer, receiveFile, makeFlow, examples, jobTransport } = require("../../flow");
const api = "http://127.0.0.1:8874/findall";
const storageKey = key => key === "last" ? "findall.site.last" : "findall." + key;
const requestApi = (method,path,data) => {
  return new Promise((resolve, reject) =>
    wx.request({
      url: api + path,
      method,
      timeout: 18000,
      header: { "content-type": "application/json" },
      data,
      success: (r) => (r.statusCode===409 || r.statusCode===404) ? resolve({expired:true}) : ([200,202].includes(r.statusCode) ? resolve(r.data) : reject(Error(r.statusCode===429?"busy":"unavailable"))),
      fail: reject,
    }),
  );
};
Page({
  data: {
    text: "",editing:false,selStart:-1,selEnd:-1,pending:0,
    rows: [],
    saved: [],
    tab: "search",
    examples,
    finished: 0,
    percent:0,pausedPath:"",downloading:"",lastFile:{},downloadError:"",
    error: "",
  },
  onLoad() {
    this.flow = makeFlow(jobTransport(requestApi,670,()=>false), (v) => { if (this.flow) this.setData(v); }, {
      get: (key) => wx.getStorageSync(storageKey(key)),
      set: (key, v) => wx.setStorageSync(storageKey(key), v),
    });
    this.flow.resume();
    this.setData({ text: this.data.rows.map((r) => r.q).join("\n") });
  },
  onUnload() {
    if(this.partial)try{wx.getFileSystemManager().unlinkSync(this.partial.file)}catch(_){}
    this.partial=null;
    this.flow = null;
  },
  type(e) {
    this.setData({ text: e.detail.value, error: "",editing:false,selStart:-1,selEnd:-1 });
  },
  async search() {
    this.setData({ error: "" });
    try {
      await this.flow.search(this.data.text);
    } catch (e) {
      this.setData({ error: e.message });
    }
  },
  example(e) {
    this.setData({ text: examples[e.currentTarget.dataset.i] });
    this.search();
  },
  tab() {
    this.setData({ tab: this.data.tab === "search" ? "saved" : "search" });
  },
  clear() {
    this.flow.clear();
    this.setData({ text: "", error: "" });
  },
  action(e) {
    const { op, i, j } = e.currentTarget.dataset;
    if(op==="refind"){
      const saved=this.data.saved[i];
      this.setData({text:saved.item.title || saved.query,tab:"search"},()=>this.search());
      return;
    }
    if (op==="edit"){
      const qs=this.data.rows.map(r=>r.q);
      const start=qs.slice(0,i).reduce((n,s)=>n+s.length+1,0);
      this.setData({text:qs.join("\n"),editing:true,selStart:start,selEnd:start+qs[i].length});
      if(wx.pageScrollTo)wx.pageScrollTo({scrollTop:0});
      return;
    }
    if(op==="changeFormat"){
      const sync=this.data.text.trim()===this.data.rows.map(r=>r.q).join("\n");
      this.flow.changeFormat(i);
      if(sync)this.setData({text:this.data.rows.map(r=>r.q).join("\n")});
      return;
    }
    if (["retry", "save", "select", "reset", "drop"].includes(op))
      this.flow[op](i, j);
  },
  async download(e) {
    if (this.data.downloading) return;
    const {path,name,format,size}=e.currentTarget.dataset;
    if (!/^\/files\/(?:[a-f0-9]{64}\.(?:pdf|epub)|d2l-pytorch\.pdf)$/.test(path)) return;
    const local = wx.env.USER_DATA_PATH + "/" + name.replace(/[^a-zA-Z0-9一-鿿. _-]/g, "_");
    const fs=wx.getFileSystemManager(),partial=local+".partial";
    const prev=this.partial;
    let offset=0,ticket;
    if(prev && prev.path===path && prev.until>Date.now()){
      try{
        if(fs.statSync(partial).size===prev.offset){
          offset=prev.offset;
          ticket=prev.ticket;
        }
      }catch(_){}
    }
    if(prev && !offset)try{fs.unlinkSync(prev.file)}catch(_){}
    this.partial=null;
    this.setData({pausedPath:"",downloading:path,percent:0,downloadError:""});
    try{
      ticket=ticket || await startTransfer((url,data)=>requestApi("POST",url,data),path,"wechat");
      const fetchPart=(start,end)=>new Promise((resolve,reject)=>wx.request({
        url:api+path,method:"GET",responseType:"arraybuffer",
        timeout:45000,header:{...ticket.headers,Range:"bytes="+start+"-"+end},
        success:r=>r.statusCode===206?resolve(r.data):reject(Error([404,410].includes(r.statusCode)?"expired":"range")),fail:reject
      }));
      const write=chunk=>{
        if(offset===0)fs.writeFileSync(partial,chunk);else fs.appendFileSync(partial,chunk);
        ticket.add(chunk);offset+=chunk.byteLength;
      };
      await receiveFile({format,bytes:Number(size)},fetchPart,write,percent=>this.setData({percent}),Number(size)>2*1024*1024?1024*1024:128*1024,5,offset);
      if(fs.statSync(partial).size!==Number(size))throw Error("size");
      const confirm=ticket.verify();
      fs.renameSync(partial,local);
      confirm();
      this.setData({downloading:"",lastFile:{name,format,path,local},percent:100});
      wx.showToast({title:"已下载到小程序",icon:"success"});
    }catch(error){
      if(error.message==="incomplete" && offset && offset<Number(size) && this.flow){
        this.partial={path,offset,ticket,file:partial,until:Date.now()+300000};
        this.setData({downloading:"",pausedPath:path,downloadError:"网络中断，点击继续下载。"});
        return;
      }
      try{fs.unlinkSync(partial)}catch(_){}
      if(error.message==="expired"){
        this.setData({downloading:"",downloadError:""});
        this.flow?.expire(path);
        return;
      }
      this.setData({downloading:"",downloadError:"下载未完成，请检查网络或存储空间后重试。"});
      wx.showToast({title:"下载未完成",icon:"none"});
    }
  },
  openFile() {
    const f=this.data.lastFile;
    if(!f) return;
    if(f.format==="PDF"){
      wx.openDocument({filePath:f.local,fileType:"pdf",showMenu:true,fail:()=>this.setData({downloadError:"当前环境无法预览，请导出文件。"})});
    } else this.exportFile();
  },
  exportFile() {
    const f=this.data.lastFile;
    if (!f) return;
    if(wx.shareFileMessage) wx.shareFileMessage({filePath:f.local,fileName:f.name,
      fail:r=>{if(!/cancel/.test(r.errMsg))this.setData({downloadError:"当前环境不支持导出，请使用网页版下载。"})}});
    else this.setData({downloadError:"当前环境不支持导出，请使用网页版下载。"});
  },
  copy(e) {
    wx.setClipboardData({ data: e.currentTarget.dataset.value });
  },
});
