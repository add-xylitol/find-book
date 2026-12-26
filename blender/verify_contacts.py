import bpy,math,statistics,json,os
from pathlib import Path
def inspect(landing):
    sc=bpy.context.scene
    feet=[o for o in bpy.data.objects["Paw controls"].parent.children if o.name.startswith('Wrist')]
    active={o.name:[] for o in feet}
    out=[]
    def push(o):
        w=active[o.name]
        if len(w)>=3:
            f,a,b,_=w[0]
            end,c,d,_=w[-1]
            span=max(math.hypot(x-u,y-v) for _,x,y,_ in w for _,u,v,_ in w)
            out.append(dict(span_mm=round(1000*span,4),control=o.name,start=f,end=end,dx=round(1000*(c-a),1),dy=round(1000*(d-b),1),drift=round(1000*math.hypot(c-a,d-b),1),max_abs_z=round(1000*max(abs(i[3]) for i in w),2)))
        w.clear()
    # The continuous story runs from frame 1 to 249. Include the opening
    # turn, braking, the elevated platform, landings and the closing walk.
    for f in range(1,250):
        sc.frame_set(f)
        for o in feet:
            candidates=[ch for ch in o.children if ch.type=='MESH' and ch.name.startswith('Bean')]
            assert len(candidates)==3
            toe=sorted(candidates,key=lambda v:v.location.x)[1]
            p=toe.matrix_world @ min(toe.data.vertices,key=lambda v:v.co.z).co
            p.z-=landing if abs(p.z-landing)<.01 else 0
            if abs(p.z)<.001 and abs(o.rotation_euler.x)<.00001:
                active[o.name].append((f,p.x,p.y,p.z))
            else:push(o)
    for o in feet:push(o)
    return out
bpy.context.preferences.filepaths.use_scripts_auto_execute=False
data={}
for name,landing in [('fern',.383),('luna',.419),('atlas',.475),('iris',.52)]:
    bpy.ops.wm.open_mainfile(filepath=str(Path('blender/Archive-'+name+'.blend').resolve()),use_scripts=False)
    data[name]=inspect(landing)
    x=[v['drift'] for v in data[name]]
    print(name,len(x),statistics.median(x) if x else None,max(x,default=None),flush=True)
Path('paws.json').write_text(json.dumps(data,indent=2))
