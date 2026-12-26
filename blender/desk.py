"""Keep the counter camera, but use the same continuous leg mesh as the tracking shot."""
from pathlib import Path
import sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from longhair import *
from portrait_paws import Legs
sc.render.use_persistent_data=False
out=root.parent/'render'/'counter_new'
out.mkdir(exist_ok=True,parents=True)
legs=Legs(rig)
def desk(name,t):
    # Fractional position along the planted-foot path.
    act(name,t)
    for s,hind,base,paw,bones in legs.limbs:
        b=base.copy();b.z=.002
        hip=spine.location+spine.rotation_euler.to_matrix()@b
        if hind:hip.x-=s*.026
        pad=paw.location.copy()
        knee=hip.lerp(pad,.37);hock=hip.lerp(pad,.74)
        fold=max(0,.206-(pad-hip).length)
        if hind:
            knee.y-=.068+fold*.52
            hock.y+=.064+fold*.53
            knee.x+=s*.005
            hock.x+=s*.009
        else:
            knee.y+=.044+fold*.59
            hock.y-=.015
        legs.bend(bones,hip,knee,hock,pad)
def output_frame(name,t,file,w=1152,crop=True):
    sc.render.filepath=str(out/(file+'.png'))
    if Path(sc.render.filepath).exists():return
    desk(name,t);sc.render.resolution_x=w;sc.render.resolution_y=int(w*6.25/8)
    sc.render.use_border=crop;sc.render.use_crop_to_border=crop;sc.render.border_min_y=.36
    bpy.ops.render.render(write_still=True)
shots={'nap':48,'wake':29,'watch':44}
if __name__=='__main__':
    for name,n in shots.items():
        for i in range(n):
            output_frame(name,i/(n-1),name+'_%03d'%i)
    sc.cycles.samples=24
    output_frame('nap',0,'cover',1728,False)
    output_frame('watch',0,'still_watch',1344)
    sc.render.use_border=False;sc.render.use_crop_to_border=False
    sc.render.resolution_x=1728;sc.render.resolution_y=1350;sc.render.fps=30
    sc.render.filepath='//../render/counter_new/'
    f=1
    for name,n in shots.items():
        sc.timeline_markers.new(name,frame=f)
        for i in range(n):
            desk(name,i/(n-1))
            for ob in [rootCat,spine,neck,rig.tail,*[o for o,_ in glints],*[leg[3] for leg in legs.limbs]]:
                for prop in ('location','rotation_euler','scale'):ob.keyframe_insert(prop,frame=f)
            for b in legs.bones:
                b.keyframe_insert('location',frame=f);b.keyframe_insert('rotation_quaternion',frame=f)
            rig.blink.keyframe_insert('value',frame=f)
            f+=1
    sc.frame_start=1;sc.frame_end=f-1;sc.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(root/'Desk.blend'),compress=True)
