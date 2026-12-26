"""A library index machine. All props and the tabby share the same camera, lights and shadows."""
from pathlib import Path
import sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from afternoon import *
out=root.parent/'render'/'counter'
out.mkdir(parents=True, exist_ok=True)
sc.cycles.use_adaptive_sampling=True
sc.cycles.use_animated_seed=False
sc.render.use_persistent_data=True
def metal(label,color,metallicity=.74,r=.27):
    m=mat(label,color,r)
    m.node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value=metallicity
    return m
brass=metal('Champagne brass','edb35d')
gold=metal('Light edge','ffdb8b',.7,.23)
patina=metal('Under bevel','804a22')
green=metal('Jade enamel','28605a',.29,.27)
deep=metal('Forest lacquer','123a39',.32,.25)
shadow=mat('Recess','180e0b')
paper=mat('Cotton card','fff0bd',.62,0,.24)
cap=metal('Honey key','ffb342',.19,.23)
wood=mat('Golden oak','a35328',.39)
tr=wood.node_tree
n=tr.nodes
v=n.new('ShaderNodeVectorMath');v.operation='MULTIPLY';v.inputs[1].default_value=(1.8,27,39)
tr.links.new(n.new('ShaderNodeTexCoord').outputs['Generated'],v.inputs[0])
no=n.new('ShaderNodeTexNoise');no.inputs['Scale'].default_value=3.2;no.inputs['Detail'].default_value=4
tr.links.new(v.outputs[0],no.inputs[0])
r=n.new('ShaderNodeValToRGB');r.color_ramp.elements[0].color=folio._rgb('54200e');r.color_ramp.elements[1].color=folio._rgb('fda85c')
tr.links.new(no.outputs[0],r.inputs[0]);tr.links.new(r.outputs[0],n['Principled BSDF'].inputs[0])
def box(label,p,d,bevel,m):
    bpy.ops.mesh.primitive_cube_add(size=1,location=p)
    o=bpy.context.object;o.name=label;o.dimensions=d
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    mod=o.modifiers.new('Fillet','BEVEL');mod.width=bevel;mod.segments=8;mod.harden_normals=True
    o.modifiers.new('Face normals','WEIGHTED_NORMAL')
    o.data.materials.append(m)
    return o
def disk(label,x,y,z,r,d,m,fillet=.012):
    bpy.ops.mesh.primitive_cylinder_add(vertices=80,radius=r,depth=d,location=(x,y,z),rotation=(pi/2,0,0))
    o=bpy.context.object;o.name=label;o.data.materials.append(m)
    mod=o.modifiers.new('Fillet','BEVEL');mod.width=fillet;mod.segments=6;mod.harden_normals=True
    o.modifiers.new('Face normals','WEIGHTED_NORMAL')
    return o
box('Case',(0,0,-1.07),(7.25,2.67,2.02),.21,green)
for z,w,h,d,m in [(-2.04,7.39,.19,2.76,deep),(-2.077,7.45,.047,2.79,brass),(-2.175,7.55,.16,2.87,wood),(-.255,7.44,.115,2.8,deep),(-.19,7.54,.057,2.87,gold),(-.09,7.69,.18,2.94,wood)]:
    box('Cornice',(0,0,z),(w,d,h),h*.42,m)
for s in (-1,1):
    for z in [-.47,-1.79]:
        disk('Screw',3.371*s,-1.343,z,.061,.039,brass)
        q=box('Slot',(3.371*s,-1.365,z),(.074,.009,.012),.003,patina)
        q.rotation_euler.y=.81*s
    for j in range(6):
        box('Louvers',(3.36*s,-1.335,-.78-.136*j),(.202,.04,.046),.019,deep)
    for j in range(3):
        box('Speedline',(s*2.365,-1.348,-.48+.063*j),(1.29-j*.39,.029,.024),.01,brass)
    box('Foot',(s*2.93,0,-2.312),(.74,2,.129),.05,shadow)
for y,w,h,d,m in [(-1.357,4.95,1.062,.11,deep),(-1.414,4.86,1.006,.098,patina),(-1.459,4.8,.948,.082,brass),(-1.501,4.685,.836,.042,gold),(-1.526,4.622,.78,.031,shadow),(-1.541,4.574,.738,.019,paper)]:
    box('Card frame',(-.697,y,-1.107),(w,d,h),d*.42,m)
for rad,y,d,m,f in [(.57,-1.36,.119,deep,.035),(.513,-1.428,.118,brass,.03),(.456,-1.491,.114,shadow,.03),(.411,-1.566,.16,patina,.05),(.403,-1.637,.19,cap,.078),(.344,-1.72,.048,gold,.02),(.322,-1.735,.039,cap,.015)]:
    disk('Key',2.486,y,-1.08,rad,d,m,f)
for j in range(3):
    disk('Indicator bezel',-2.96+.156*j,-1.36,-1.817,.052,.048,patina)
    disk('Lamp',-2.96+.156*j,-1.39,-1.817,.037,.054,mat('Pilot light',['ff8731','ffd259','9ff78d'][j],.13,0,[.2,.28,1.9][j]))
box('Ticket slit',(0,-1.35,-1.837),(3.9,.056,.071),.025,shadow)
box('Ticket lip',(0,-1.38,-1.881),(4,.115,.046),.022,brass)
# Patterned cloth covered reading stack and a loose book
pile,book=folio.build_folio({'Props':sc.collection})
pile.location=(2.555,.01,0);pile.scale=(4.71,)*3;pile.rotation_euler.z=-.125
book.scale=(4.71,)*3
def drop(t):
    a=pi*.5*t
    book.rotation_euler=(0,a,-.062)
    book.location=(2.256+.407*(1-cos(a))-.34*sin(a)**3,-.11,.965+.407*sin(a))
drop(0)
# At rest: shoulder folded and head resting on both soft paws
lids=[]
for s in (-1,1):
    lid=line('Sleeping eyelid',head,[(s*.187,-.691,.008),(s*.321,-.654,-.048),(s*.479,-.544,.018)],.023,ink,[.35,1,.25])
    lids.append(lid)
def eyelid(u):
    for e in eyes:e.scale.z=max(.001,u*.93);e.scale.x=1 if u>.11 else .001
    for e in lids:e.scale=(1,)*3 if u<=.11 else (.001,)*3
def relax(u=0,breath=0,blink=1,tilt=0):
    pose(1.20,-1.15,.02,.075,1,0,None,.258*(1-u))
    torso.scale.z=.90+.10*u
    torso.location.z=.623+.29*u+breath*.024
    head.location=(0,-.907+.147*u,.209+.351*u+breath*.012)
    head.rotation_euler=(.113-.106*u,.118+tilt+.015*breath,-1.15+.10*u)
    tail.rotation_euler=(-.73+.92*u+.024*breath,0,1.44-1.21*u)
    for i,(h,f,b) in enumerate(legs):
        if i>=2:
            h.scale.z*=1+.16*(1-u)
            continue
        d=-.57*(1-u)
        h.location.x=b[0]*(1+.24*(1-u))
        h.location.y=b[1]-.12*(1-u)
        dz=h.location.z-.153
        h.rotation_euler.x=math.atan2(d,dz)
        h.scale.z=math.hypot(d,dz)/.713
        f.rotation_euler.x=-h.rotation_euler.x
    eyelid(blink)
def restore():
    torso.scale.z=1;head.location=(0,-.76,.56);eyelid(1)
    for h,f,b in legs:h.location=b
def act(phase,t):
    restore();drop(0);cat.location=(-1.10,-.08,0)
    u=float(smooth(t));w=sin(2*pi*t)
    if phase=="nap":relax(0,w,0);head.rotation_euler.y+=.052
    if phase=="wake":relax(u,0,float(smooth(t*3.5)),.052*(1-u))
    if phase=="watch":relax(1,w,float(smooth(abs(t-.5)*18)), -.15*w)
    if phase=='find':
        k=2*pi*t
        cat.location.x+=1.29*t
        pose(1.2+.18*u,-1.05+.88*u,.007-.13*u,.075*(1-u),1,-.63+.26*w,k)
    if phase=='sniff':
        l=sin(pi*t)**2
        cat.location.x=.19
        pose(1.38,-.17-.71*l,-.123+.43*w,.21*l,1,-.63+.62*l,None,.22*l)
        head.location.y-=.17*l
    if phase=='jump':
        b=float(smooth((t-.17)/.22)*(1-smooth((t-.55)/.22)))
        crouch=.196*float(smooth(t/.16)*(1-smooth((t-.16)/.14))+.75*smooth((t-.68)/.12)*(1-smooth((t-.80)/.20)))
        flight=max(0,min(1,(t-.18)/.599))
        cat.location.x=.19+.095*sin(flight*pi)-.38*float(smooth((t-.52)/.26))
        cat.location.z=1.92*flight*(1-flight)
        pose(1.38-.18*u,-.17-.88*float(smooth((t-.62)/.38)),-.123-.11*b+.13*u,.075*u,1,-.63-.26*b+.63*u,None,crouch,b)
        drop(min(1,max(0,(t-.39)/.34))**1.6-.060*max(0,sin(pi*min(1,max(0,(t-.73)/.145)))))
    if phase=="win":
        drop(1);cat.location.x=-.19;relax(1,w,float(smooth(abs(t-.5)*17)),.10*w)
    if phase=='miss':
        cat.location.x=.19
        pose(1.38,-.17-1.22*u,-.123+.23*u,.25*u,1,-.63+.54*u)
cam.location=(0,-20,4.12);aim(cam,(0,0,.42));cam.data.ortho_scale=8
def render(phase,t,name,unit=144,crop=False):
    act(phase,t)
    sc.render.resolution_x=unit*8;sc.render.resolution_y=int(unit*6.25)
    sc.render.use_border=crop;sc.render.use_crop_to_border=crop
    sc.render.border_min_y=.36
    sc.render.filepath=str(out/(name+'.png'))
    bpy.ops.render.render(write_still=True)
if __name__=='__main__':
    for phase,t in [('nap',0),('wake',1),('sniff',.54),('jump',.405),('jump',.63),('win',0)]:
        render(phase,t,phase+str(round(t*100)),120)
