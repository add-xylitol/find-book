"""Afternoon • Blender 5.3 / Z up. Hand-shaped silver tabby puppet."""
import bpy,sys,os,math
import numpy as np
from pathlib import Path
from math import sin,cos,pi,sqrt
from mathutils import Vector as V
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
import folio
output=root.parent/'render'/'afternoon'
output.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
sc=bpy.context.scene
sc.render.engine='CYCLES'
sc.cycles.samples=int(os.getenv('SPP','6'))
sc.cycles.use_denoising=True
sc.cycles.max_bounces=3
sc.cycles.diffuse_bounces=2
sc.cycles.sample_clamp_indirect=2
dev=bpy.context.preferences.addons['cycles'].preferences
backend=os.getenv('BACKEND','OPTIX' if sys.platform=='win32' else 'METAL')
if backend!='CPU':
    dev.compute_device_type=backend
    dev.refresh_devices()
    for d in dev.devices:d.use=d.type==backend
    if not any(d.use for d in dev.devices):raise RuntimeError('Device unavailable: '+backend)
    sc.cycles.device='GPU'
sc.cycles.use_animated_seed=False
sc.render.image_settings.compression=12
sc.render.film_transparent=True
sc.render.resolution_percentage=100
sc.render.image_settings.file_format='PNG'
sc.render.image_settings.color_mode='RGBA'
sc.view_settings.view_transform='AgX'
sc.view_settings.look='AgX - Medium High Contrast'
sc.world=bpy.data.worlds.new('Window bounce')
sc.world.color=(.41,.35,.29)
def add(name,pa=None,p=(0,0,0),data=None):
    o=bpy.data.objects.new(name,data)
    sc.collection.objects.link(o)
    o.parent=pa;o.location=p
    if not data:o.empty_display_size=.08
    return o
def aim(o,p):
    o.rotation_euler=(V(p)-o.location).to_track_quat('-Z','Y').to_euler()
def lamp(p,w,size,c):
    d=bpy.data.lights.new('Silk',type='AREA')
    d.energy=w;d.shape='DISK';d.size=size;d.color=c
    aim(add('Softbox',None,p,d),(0,0,1))
lamp((-3.8,-3,5.4),810,3.4,(1,.82,.55))
lamp((-3,2.7,3.9),2200,2.4,(1,.65,.26))
lamp((3.5,-3.5,2.6),123,4,(.88,.90,1))
lamp((1.2,-2,-2.5),82,4,(1,.54,.29))
lamp((-4.8,-.5,2.7),400,1.6,(1,.77,.45))
cam=sc.camera=add('Portrait',None,(0,-15,4),bpy.data.cameras.new('Lens'))
cam.data.type='ORTHO'
def rgb(s):return np.array(folio._rgb(s)[:3])
def mat(name,c,rough=.72,fuzz=0,glow=0):
    m=bpy.data.materials.new(name);m.use_nodes=True
    tree=m.node_tree;n=tree.nodes;bs=n.get('Principled BSDF')
    m.diffuse_color=(*rgb(c),1)
    for k,v in [('Base Color',m.diffuse_color),('Roughness',rough),('Specular IOR Level',.20),('Sheen Weight',fuzz),('Emission Color',m.diffuse_color),('Emission Strength',glow)]:
        bs.inputs[k].default_value=v
    if fuzz:
        noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=135
        bump=n.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.31;bump.inputs['Distance'].default_value=.009
        tree.links.new(noise.outputs[0],bump.inputs['Height']);tree.links.new(bump.outputs[0],bs.inputs['Normal'])
    return m
fur=mat('Lambswool','fffffd',.86,.21)
attr=fur.node_tree.nodes.new('ShaderNodeVertexColor');attr.layer_name='Tabby'
fur.node_tree.links.new(attr.outputs[0],fur.node_tree.nodes['Principled BSDF'].inputs['Base Color'])
cream=mat('Milk','fff8ee',.82,.24)
pink=mat('Petal','ff9996',.65,.10)
nose=mat('Rose','e37672',.48)
ink=mat('Espresso','432d31')
dark=mat('Lash','291e24')
eye=mat('Pupil','160f18',.32)
light=mat('Skylight','fff7e6',.25,0,1.6)
thread=mat('Silk','fff6da',.7,0,.2)
white=rgb('fff9ef');silver=rgb('9698a1');coal=rgb('505260')
def smooth(x):
    x=np.clip(x,0,1)
    return x*x*(3-2*x)
def blend(a,b,t):return a+(b-a)*smooth(t)[...,None]
def mesh(name,pa,p,verts,faces,m,color=None):
    me=bpy.data.meshes.new(name);me.from_pydata(verts,[],faces)
    me.polygons.foreach_set('use_smooth',np.ones(len(faces),bool))
    me.materials.append(m)
    if color is not None:
        a=me.color_attributes.new('Tabby','FLOAT_COLOR','POINT')
        a.data.foreach_set('color',np.c_[color,np.ones(len(verts))].astype('f').ravel())
    me.update()
    return add(name,pa,p,me)
def grid(name,pa,p,fn,m=fur,N=80,M=48):
    t,a=np.meshgrid(np.linspace(-pi/2+.0001,pi/2-.0001,M),np.arange(N)*2*pi/N,indexing='ij')
    x,y,z=np.cos(t)*np.cos(a),np.cos(t)*np.sin(a),np.sin(t)
    x,y,z,c=fn(x.ravel(),y.ravel(),z.ravel())
    ids=np.arange(N*(M-1)).reshape(-1,N).ravel()
    j=ids+1-N*(ids%N==N-1)
    return mesh(name,pa,p,np.c_[x,y,z].tolist(),np.c_[ids,j,j+N,ids+N].tolist(),m,c)
def ball(name,pa,p,d,m):
    return grid(name,pa,p,lambda x,y,z:(d[0]*x,d[1]*y,d[2]*z,None),m,40,24)
def line(name,pa,pts,width,m,radii=None):
    cu=bpy.data.curves.new(name,'CURVE');cu.dimensions='3D';cu.bevel_depth=width;cu.bevel_resolution=3;cu.resolution_u=14
    s=cu.splines.new('BEZIER');s.bezier_points.add(len(pts)-1)
    for i,(b,p) in enumerate(zip(s.bezier_points,pts)):
        b.co=p;b.handle_left_type=b.handle_right_type='AUTO'
        b.radius=radii[i] if radii else 1
    cu.materials.append(m)
    return add(name,pa,data=cu)
cat=add('Biscuit');torso=add('Spine',cat,(0,0,.91))
head=add('Head',torso,(0,-.76,.56))
def face(x,y,z):
    u=abs(x);w=abs(x+.024)
    v=z+.016*np.sin(19*x+3*z)
    # Flaring cream blaze, split M, silver temples and cheek bars
    c=blend(silver,coal,.4*z+.15)
    for x0,start,width,slope in ((0,.49,.074,.0),(.132,.345,.061,.32),(.35,.275,.056,.35),(.54,.45,.042,.27)):
        c=blend(c,coal,((width+.04)-abs(w-x0-slope*(v-start)))/.065*smooth((v-start)/.18))
    for h in (.11,-.12):
        c=blend(c,coal,(.093-abs(z-h+.5*(u-.66)))/.075*smooth((u-.53)/.21))
    border=.19+.51*smooth((.42-v)/.51)+.24*smooth((-.11-v)/.39)-.20*smooth((v-.27)/.17)
    c=blend(c,white,np.maximum((border-u)/.105*smooth(-y*2),(-z-.31)/.18))
    for k in (-1,1):
        c=blend(c,rgb('ffb9aa'),.63-.58*((x-k*.58)/.21)**2-.55*((z+.24)/.11)**2)
    return .88*x*(1-.11*z),.703*y,.695*z,c
grid('Blaze',head,(0,0,0),face,N=224,M=136)
def ear(x,y,z):
    f=(1-z)/2
    col=blend(silver,coal,.29+.75*z)
    return .315*x*(.27+f),.205*y*(.47+.68*f),z*.415,col
eyes=[]
for s in (-1,1):
    e=add('Ear',head,(s*.54,.015,.523))
    e.rotation_euler.y=s*.41
    e.rotation_euler.z=s*.22
    grid('Tuft',e,(0,0,0),ear)
    grid('Shell',e,(0,-.098,-.008),lambda x,y,z:(.206*x*(.76-.40*z),.109*y,z*.314,None),pink)
    # Curved eyes follow the skull. Face-space lids close around the iris.
    ec=add('Lid',head,(s*.327,-.641,.008));ec.rotation_euler.z=s*.303
    eyes.append(ec)
    def iris(x,y,z):
        c=blend(rgb('ffce73'),rgb('864314'),.55+.65*z)
        return .14*x,.048*y,.148*z,c
    ball('Liner',ec,(0,.007,.008),(.158,.053,.162),dark)
    grid('Honey',ec,(0,-.010,0),iris)
    ball('Velvet',ec,(-s*.009,-.035,.019),(.103,.04,.124),eye)
    ball('Window',ec,(-.042,-.073,.081),(.028,.013,.028),light)
    ball('Spark',ec,(.058,-.064,-.047),(.014,.007,.014),light)
    ball('Muzzle',head,(s*.116,-.652,-.183),(.172,.085,.111),cream)
    line('Smile',head,[(0,-.74,-.179),(s*.061,-.736,-.221),(s*.128,-.733,-.205)],.012,ink,[.96,1,.25])
    for k in range(3):
        line('Whisker',head,[(s*.43,-.59,-.197-.038*k),(s*.739,-.556,-.15-.078*k),(s*(1.012-.041*k),-.49,-.13-.127*k)],.0046,thread,[.75,1,.09])
grid('Nose',head,(0,-.743,-.139),lambda x,y,z:(.082*x*(1+.48*z),.041*y,.053*z,None),nose)
line('Lip',head,[(0,-.746,-.155),(0,-.743,-.189)],.01,ink)
def coat(x,y,z):
    c=blend(silver,coal,.2+.78*np.maximum(0,np.cos(14*y+1.9*z))**4*smooth((z+.3)/.55))
    c=blend(c,white,(-z-.26+.76*smooth((-y-.24)*1.9))/.15)
    return x*.68,y*1.08,z*.651,c
grid('Coat',torso,(0,.145,0),coat,N=144,M=88)
ball('Ruff',torso,(0,-.54,.024),(.657,.568,.55),cream)
legs=[]
for i in range(4):
    s=1 if i%2 else -1
    front=i<2
    base=(s*.344,-.521 if front else .744,.858)
    hip=add('Shoulder' if front else 'Hip',cat,base)
    def leg(x,y,z):
        c=blend(white,silver,(z-.02)/.29) if not front else np.tile(white,(len(x),1))
        return x*(.203 if front else .259)*(1+.065*z),y*(.223 if front else .31)*(1+.18*z),z*.49,c
    grid('Stocking',hip,(0,0,-.244),leg)
    foot=add('Ankle',hip,(0,0,-.713));legs.append((hip,foot,base))
    ball('Mitten',foot,(0,-.052,0),(.206,.236,.153),cream)
    for j in [-1,0,1]:ball('Toe',foot,(j*.10,-.19+.03*abs(j),-.024),(.094,.107,.112),cream)
tail=add('Plume',torso,(0,.974,.045))
def brush(x,y,z):
    t=.5+z*.5
    c=blend(silver,coal,np.maximum((t-.74)/.10,.95*np.maximum(0,np.cos(25*t))**3))
    return x*.302,1.54*t,.87*t+.135*np.sin(5*t)-y*.323,c
grid('Rings',tail,(0,0,0),brush,N=72,M=108)
rng=np.random.default_rng(1024)
def groom(o,n,size,flow):
    me=o.data;me.calc_loop_triangles();tr=me.loop_triangles
    area=np.empty(len(tr),'f');tr.foreach_get('area',area)
    tri=np.empty((len(tr),3),'i');tr.foreach_get('vertices',tri.ravel())
    pick=tri[rng.choice(len(tr),n,p=area/area.sum())]
    w=rng.dirichlet([1,1,1],n)
    def sample(data,key,k=3):
        f=np.empty((len(data),k),'f');data.foreach_get(key,f.ravel())
        return np.einsum('ijk,ij->ik',f[pick],w)
    p=sample(me.vertices,'co')
    normal=sample(me.vertices,'normal')
    tint=sample(me.color_attributes[0].data,'color',4)[:,:3] if me.color_attributes else np.tile(white,(n,1))
    def unit(x):return x/np.maximum(1e-6,np.linalg.norm(x,axis=1,keepdims=True))
    dirs=np.tile(np.array(flow,dtype=float),(n,1))
    if o.name=='Blaze':
        size=size*(.09+.93*smooth((abs(p[:,0])-.47)*4)+.53*smooth((p[:,1]+.58)*6))
        dirs[:,0]=np.sign(p[:,0])*1.58
        dirs[:,2]=p[:,2]*1.1-.58
    if o.name.startswith('Tuft'):size=size*(.33+.68*smooth(8*(p[:,1]+.17)))
    length=(size*rng.uniform(.57,1.22,n))[:,None]
    direction=unit(1.13*normal+dirs+.17*np.sin(p[:,[2,1,0]]*58)+rng.normal(0,.14,p.shape))
    pts=np.stack((p-.003*normal,p+length*(.56*direction+.114*normal),p+length*direction),axis=1)
    dat=bpy.data.hair_curves.new('Down')
    dat.add_curves([3]*n)
    dat.position_data.foreach_set('vector',pts.astype('f').ravel())
    rad=dat.attributes.new('radius','FLOAT','POINT')
    r=rng.uniform(.0018,.0036,(n,1))*np.clip(length/.030,.25,1.2)
    rad.data.foreach_set('value',(r*np.array([1,.67,.034])).astype('f').ravel())
    c=dat.attributes.new('Dye','FLOAT_VECTOR','CURVE')
    c.data.foreach_set('vector',(tint*rng.uniform(.81,1.12,(n,1))).astype('f').ravel())
    dat.materials.append(wool)
    return add('Nap',o,data=dat)
wool=mat('Combed fibres','fffefa',.88,.14)
nt=wool.node_tree
at=nt.nodes.new('ShaderNodeAttribute');at.attribute_name='Dye'
bs=nt.nodes['Principled BSDF']
for inp in ('Base Color','Emission Color'):nt.links.new(at.outputs['Color'],bs.inputs[inp])
bs.inputs['Emission Strength'].default_value=.18
for o in list(sc.objects):
    style={'Blaze':(44000,.059,(0,0,-.5)),'Tuft':(4300,.032,(0,0,.9)),'Coat':(28000,.061,(0,.55,-.81)),'Ruff':(17000,.093,(0,-.24,-1.35)),'Rings':(21000,.102,(0,1,.46)),'Stocking':(3300,.041,(0,0,-1)),'Mitten':(1600,.022,(0,-1,0))}.get(o.name.split('.')[0])
    if style:groom(o,*style)

def pose(yaw=1.02,look=-.98,pitch=.015,roll=.105,blink=1,wave=0,phase=None,crouch=0,reach=0):
    cat.rotation_euler.z=yaw
    head.rotation_euler=(pitch,roll,look)
    for ec in eyes:ec.scale.z=blink
    tail.rotation_euler=(.34+wave*.172,0,.41+.28*wave)
    bob=.032*cos(phase*2) if phase!=None else 0
    torso.location.z=.91+bob-crouch+.14*reach
    torso.rotation_euler.x=-.24*reach
    for i,(h,f,b) in enumerate(legs):
        t=phase+i%2*pi+(1.25 if i>=2 else 0) if phase!=None else 0
        dy=.325*sin(t) if phase!=None else 0
        up=.157*max(0,cos(t)) if phase!=None else 0
        if i<2:
            dy-=reach*(.81 if i==1 else .58)
            up+=reach*(1.07 if i==1 else .77)
        else:dy+=reach*.29
        h.location.z=b[2]-crouch+bob+(.28*reach if i<2 else 0)
        dz=h.location.z-.145-up
        h.rotation_euler.x=math.atan2(dy,dz)
        h.scale.z=math.hypot(dy,dz)/.713
        f.rotation_euler.x=-h.rotation_euler.x
def shot(name,width=640,height=512,scale=4.3,x=-.24,z=1.25):
    cam.location=(x,-15,z+2.42);aim(cam,(x,0,z));cam.data.ortho_scale=scale
    sc.render.resolution_x=width;sc.render.resolution_y=height
    sc.render.filepath=str(output/(name+'.png'))
    bpy.ops.render.render(write_still=True)
if __name__=='__main__':
    pose();shot('portrait')
    pose(1.5,-.21,phase=1.2);shot('walktest',720,480,4.9,-.34,1.24)
