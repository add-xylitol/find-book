"""Pack the rendered portrait for streaming, and pose tiles for fast random access.
Run inside the project with Python 3, Pillow and FFmpeg (libx264).
The film plate is 1080 x 900. No non-zero coverage may be clipped.
"""
from pathlib import Path
from PIL import Image
import os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
base=Path(__file__).resolve().parents[1]
src=base/'render/nocturne/home'
dest=base/'findall/room/nocturne'
shots=dict(breathe=108,scratch=80,scratchLeft=86,listen=98,pat=80,wash=117,doze=139)
def filename(name,n):
    return src/f'{name}_{n:03d}.png'
def check(fn):
    with Image.open(fn) as im:
        assert im.size==(1080,900) and im.mode=='RGBA',fn
        x,y,x1,y1=im.getchannel('A').getbbox()
        if x<108 or y<100 or x1>900 or y1>844:raise ValueError(f'Coverage outside padding: {fn}')
def pack(name):
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(check,[filename(name,i) for i in range(shots[name])]))
    # R, G and B are premultiplied before compression. The right half stores
    # full-resolution coverage as luma. One decoder, no per-pixel JS readback.
    filters=('[0:v]format=rgba,crop=800:752:104:96,split[c][a];'
             '[a]alphaextract,format=gray,format=rgb24[m];'
             '[c]format=gbrap,premultiply=inplace=1,format=rgb24[col];'
             '[col][m]hstack,scale=in_range=pc:out_range=tv:out_color_matrix=bt709:flags=lanczos+accurate_rnd+full_chroma_int,format=yuv420p,setsar=1')
    tmp=dest/(name+'.part.mp4')
    subprocess.run([os.getenv('FFMPEG','ffmpeg'),'-nostdin','-loglevel','error','-y','-framerate','30',
        '-i',str(src/(name+'_%03d.png')),'-frames:v',str(shots[name]),'-filter_complex_threads','3',
        '-filter_complex',filters,'-an','-c:v','libx264','-threads','6','-preset','slow','-tune','psnr',
        '-crf','15','-pix_fmt','yuv420p','-colorspace','bt709','-color_trc','bt709','-color_primaries','bt709',
        '-g','150','-movflags','+faststart',str(tmp)],check=True)
    tmp.replace(dest/(name+'.mp4'))
    print(name,(dest/(name+'.mp4')).stat().st_size,flush=True)

def tiles():
    out=dest/'poses'
    out.mkdir(parents=True,exist_ok=True)
    # Four views per page. The shared straight-ahead view uses rest.webp.
    for key,act,start,step,count in [('l','follow',24,-1,24),('r','follow',24,1,24),('d','read',0,1,32)]:
        for k in range(count//4):
            page=Image.new('RGBA',(1120,1040))
            for i in range(4):
                fn=filename(act,start+(4*k+i+1)*step)
                with Image.open(fn) as original:
                    pose=original.resize((768,640),Image.Resampling.LANCZOS)
                box=pose.getchannel('A').getbbox()
                if box[0]<81 or box[1]<89 or box[2]>639 or box[3]>607:raise ValueError(f'{fn} {box}')
                page.paste(pose.crop((80,88,640,608)),(560*(i%2),520*(i//2)))
            page.save(out/f'{key}{k}.webp',quality=91,method=6)
        print(key,count,flush=True)
if __name__=='__main__':
    for shot in sys.argv[1:] or ['poses',*shots]:
        if shot=='poses':tiles()
        else:pack(shot)
