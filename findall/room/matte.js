/* One immutable film layout, two planes. All GPU initialisation, uploads
   and composition run outside the page's event loop. */
function makeRenderer(surface){
  const gl=surface.getContext('webgl',{alpha:true,depth:false,stencil:false,antialias:false,
    premultipliedAlpha:true,preserveDrawingBuffer:false,powerPreference:'low-power'});
  if(!gl||gl.getParameter(gl.MAX_TEXTURE_SIZE)<1600)throw Error('No texture support');
  const program=gl.createProgram();
  function attach(kind,src){
    const shader=gl.createShader(kind);
    gl.shaderSource(shader,src);gl.compileShader(shader);
    gl.attachShader(program,shader);gl.deleteShader(shader);
  }
  attach(gl.VERTEX_SHADER,`
    attribute vec2 position;
    varying highp vec2 uv;
    void main() {
      gl_Position = vec4(position,0.,1.);
      uv = vec2((position.x+1.)*.25, (1.-position.y)*.5);
    }`);
  attach(gl.FRAGMENT_SHADER,`
    precision highp float;
    uniform sampler2D film;
    varying highp vec2 uv;
    void main() {
      vec3 rgb = texture2D(film, uv).rgb;
      float a = texture2D(film,uv+vec2(.5,0.)).r;
      gl_FragColor = vec4(min(rgb,vec3(a)),a);
    }`);
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error('No texture support');
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),gl.STATIC_DRAW);
  const point=gl.getAttribLocation(program,'position');
  gl.vertexAttribPointer(point,2,gl.FLOAT,false,0,0);gl.enableVertexAttribArray(point);
  gl.bindTexture(gl.TEXTURE_2D,gl.createTexture());
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.NEAREST);
  gl.disable(gl.BLEND);gl.disable(gl.DITHER);
  let first=true;
  surface.addEventListener('webglcontextlost',()=>postMessage({failed:true}));
  return frame=>{
    gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,frame);
    gl.drawArrays(gl.TRIANGLES,0,3);
    if(first){
      if(gl.getError()!==gl.NO_ERROR)throw Error('Frame import failed');
      first=false;
    }
    return surface.transferToImageBitmap();
  };
}
let paint;
onmessage=({data})=>{
  try{
    if(data.surface){
      paint=makeRenderer(data.surface);
      postMessage({ready:true});
    }else{
      const bitmap=paint(data.frame);
      postMessage({id:data.id,time:data.time,bitmap},[bitmap]);
    }
  }catch{postMessage({failed:true})}
  finally{data.frame?.close()}
};
