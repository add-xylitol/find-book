/* Stream one full-size frame at a time. A paused breath can be reused between
   gestures. The renderer and decoder never build a backlog behind input. */
(()=>{
  const root=document.currentScript.src;
  window.bookPortrait=function(){
    if(!window.Worker||!window.VideoFrame||!window.OffscreenCanvas)return null;
    function decoder(){
      const v=document.createElement('video');
      v.muted=true;v.defaultMuted=true;v.playsInline=true;
      v.disablePictureInPicture=true;v.preload='auto';
      return v;
    }
    const breath=decoder(),gesture=decoder();
    if(!breath.requestVideoFrameCallback||!breath.canPlayType('video/mp4; codecs="avc1.640028"'))return null;
    const surface=document.createElement('canvas');
    surface.width=800;surface.height=752;surface.className='portrait';
    const output=surface.getContext('bitmaprenderer');
    if(!output)return null;
    const worker=new Worker(new URL('matte.js',root));
    let active=null,serial=0,ready=false,broken=false,warming=0;
    const ahead=v=>v.buffered.length?v.buffered.end(0):0;
    const complete=v=>ahead(v)>0&&ahead(v)>=v.duration-.05;
    function unload(v){
      if(!v.hasAttribute('src'))return;
      v.pause();v.removeAttribute('src');v.load();
    }
    function stop(natural=false){
      if(!active)return;
      const state=active,v=state.video;
      active=null;
      clearTimeout(state.deadline);clearTimeout(state.check);
      if(state.callback!=null)v.cancelVideoFrameCallback(state.callback);
      v.onended=v.onerror=v.onprogress=v.oncanplay=v.onsuspend=null;
      v.pause();
      if(!complete(v))unload(v);
      if(!natural&&!complete(gesture)){warming=0;unload(gesture)}
    }
    function release(){stop();unload(breath);unload(gesture)}
    function fail(){
      const recover=active?.recover;
      broken=true;release();worker.terminate();recover?.();
    }
    worker.onerror=fail;
    worker.onmessage=({data})=>{
      if(data.failed)return fail();
      if(data.ready){ready=true;active?.checkBuffer();return}
      if(!active||active.id!==data.id){data.bitmap?.close();return}
      try{output.transferFromImageBitmap(data.bitmap)}
      catch{data.bitmap?.close();fail();return}
      active.flying--;
      active.last=performance.now();active.shown=true;
      active.show(surface,data.time);
    };
    const offscreen=new OffscreenCanvas(800,752);
    worker.postMessage({surface:offscreen},[offscreen]);
    function play(url,show,done,recover,nextURL){
      if(broken)return recover();
      stop();
      const video=url.endsWith('/breathe.mp4')?breath:gesture;
      const state=active={id:++serial,show,recover,checkBuffer,video,flying:0};
      const opened=performance.now();
      const requested=video===gesture&&video.src===url&&warming?warming:opened;
      warming=0;
      // Only after the current clip has fully arrived, and while the reader
      // is still idle. An input event or a search cancels this request.
      function prepareNext(time){
        if(state.prepared||!nextURL||time<.9||!complete(breath))return;
        state.prepared=true;
        if(gesture.src!==nextURL){warming=performance.now();gesture.src=nextURL}
      }
      function paint(now,meta){
        if(active!==state)return;
        if(video.videoWidth!==1600||video.videoHeight!==752)return fail();
        prepareNext(meta.mediaTime);
        if(state.flying<2){
          let frame;
          try{
            frame=new VideoFrame(video);
            worker.postMessage({id:state.id,time:meta.mediaTime,frame},[frame]);
            state.flying++;
          }catch{frame?.close();return fail()}
        }
        state.callback=video.requestVideoFrameCallback(paint);
      }
      function watchdog(){
        if(active!==state)return;
        if(performance.now()-(state.last||opened)>6000)return fail();
        state.deadline=setTimeout(watchdog,3500);
      }
      // Estimate how much of this short take can arrive before its last
      // frame. Leave a reserve for variation in throughput and frame size.
      function checkBuffer(){
        if(active!==state||state.begun||!ready)return;
        const elapsed=(performance.now()-opened)/1000;
        const loaded=ahead(video),length=video.duration;
        const left=length-loaded,rate=loaded/Math.max((performance.now()-requested)/1000,.15);
        const enough=loaded>.25 && left/rate<length*.79;
        const suspended=video.networkState===video.NETWORK_IDLE&&elapsed>1;
        if(!complete(video)&&!enough&&!suspended&&!(elapsed>1.8&&!loaded)){
          clearTimeout(state.check);state.check=setTimeout(checkBuffer,130);return;
        }
        state.begun=true;
        clearTimeout(state.check);
        state.callback=video.requestVideoFrameCallback(paint);
        video.play().catch(()=>{if(active===state)fail()});
      }
      state.deadline=setTimeout(watchdog,9500);
      video.onended=()=>{
        if(active!==state)return;
        if(!state.shown)return fail();
        stop(true);done();
      };
      video.onerror=()=>{if(active===state)fail()};
      video.oncanplay=video.onsuspend=checkBuffer;
      video.onprogress=()=>{state.last=performance.now();checkBuffer()};
      if(video.src!==url||video.error)video.src=url;
      else if(video.currentTime>0)video.currentTime=0;
      checkBuffer();
    }
    return {play,stop,release};
  };
})();
