"""A carpeted reading aisle with a low display shelf on the right."""
from longhair import *
import random,editions as gallery
from mathutils import Matrix,Quaternion
from paws import Legs
for ob in list(sc.objects):
    if ob!=cam and ob!=rootCat and ob not in rootCat.children_recursive and ob!=book and ob not in book.children_recursive:
        bpy.data.objects.remove(ob,do_unlink=True)
rootCat.scale=(1,1,1)
legs=Legs(rig)
sc.render.film_transparent=False
sc.world.color=(.029,.03,.043)
cam.data.type='PERSP';cam.data.lens=44
sc.cycles.max_bounces=2;sc.cycles.diffuse_bounces=1
sc.render.use_persistent_data=backend=='OPTIX'
sc.render.image_settings.color_mode='RGB'
sc.view_settings.exposure=-.47
end=gallery.distance
landing=gallery.height
book.scale=(.625*gallery.width,.625,.625)
# The ruby cover stays legible even when it swings through the lamp's shadow.
ruby=bpy.data.materials.get('Bindery | Raspberry')
if ruby:
    bs=ruby.node_tree.nodes['Principled BSDF']
    for key in ('Normal','Base Color'):
        for link in list(bs.inputs[key].links):ruby.node_tree.links.remove(link)
    bs.inputs['Base Color'].default_value=folio._rgb(gallery.cloth)
    bs.inputs['Roughness'].default_value=.78
    bs.inputs['Specular IOR Level'].default_value=.1
    bs.inputs['Emission Color'].default_value=folio._rgb(gallery.cloth)
    bs.inputs['Emission Strength'].default_value=.04
rng=random.Random(828+43*gallery.idx)
warm=mat('Walnut','542b18',.39)
darkwood=mat('Turned walnut','27160f',.33)
teal=mat('Carved oak',['392014','492417','291e19','41231c'][gallery.idx],.43)
deep=mat('Ebony','1f1410',.43)
walnuts=[mat('Sawn plank',tone,.49) for tone in ['55301a','452818','432211','5c351e','512711','63371d','5e3219']]
blue=mat('Moroccan wool',gallery.carpet,.87)
weave=mat('Knotted silk',gallery.trim,.91)
honey=mat('Border','c39459',.83)
gilt=metal('Brass leaf','a37641',.51);gilt.node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value=.43
glass=mat('Opal shade','ffe9b6',.26,0,9)
glow=mat('Sun',gallery.window,.33,0,1.1)
palette=[mat('Calfskin',v,.52) for v in ['702522','a5482b','263e46','2b5851','aa7634','705135','482225','173e39','78392d','483d36','993729','63533d','2a3048','46322b','576034']]
p=[];f=[];idx=[];mats=[]
def cube(x,y,z,w,d,h,material,ang=0):
    if material not in mats:mats.append(material)
    i=len(p);u=cos(ang);v=sin(ang)
    for c in (-1,1):
        for a,b in [(-1,-1),(1,-1),(1,1),(-1,1)]:
            p.append((x+(a*w*u-b*d*v)*.5,y+(b*d*u+a*w*v)*.5,z+c*h*.5))
    f.extend(tuple(i+j for j in face) for face in ((3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)))
    idx.extend([mats.index(material)]*6)
def bake(label,bev=0):
    me=bpy.data.meshes.new(label);me.from_pydata(p,[],f);me.update()
    for m in mats:me.materials.append(m)
    me.polygons.foreach_set('material_index',np.array(idx,'i'))
    ob=add(label,data=me)
    if bev:
        mod=ob.modifiers.new('Soft corners','BEVEL');mod.width=bev;mod.segments=2;mod.harden_normals=True;mod.use_clamp_overlap=False
        ob.modifiers.new('Weighted normals','WEIGHTED_NORMAL')
    p.clear();f.clear();idx.clear();mats.clear()
    return ob
# Long French oak boards with offset joints. Real bevels catch the raking light.
for i in range(-10,11):
    y=-3.5-.43*(i%3)
    while y<9.9:
        length=rng.uniform(1.08,1.92)
        cube(.125*i,y+length*.5,-.024,.1247,length-.0008,.048,rng.choice(walnuts))
        y+=length
for sign in [-1,1]:
    for x,w,m in [(.67,.013,deep),(.68,.003,honey),(.72,.052,darkwood),(.755,.003,honey),(.77,.012,deep)]:
        cube(sign*x,3,.00013,w,13,.00022,m)
bake('Walnut parquet',.0005)
# Bookcases with turned uprights, mouldings and a cat-sized reading bay.
for s in (-1,1):
    cube(1.444*s,3,1.28,.055,13,2.62,darkwood)
    for j in range(-6,7):
        y=end+j*1.18
        bay=j==0 and s==gallery.side
        for k in range(8):
            z=.055+k*.364
            if bay and k==2:continue
            if bay and k==1:z=landing
            xmin=.385 if bay and k==1 else 1.014
            for m,dep,w,dz,h in [(warm,0,1.44-xmin,-.017,.034),(teal,-.009,.018,-.019,.033),(gilt,-.016,.007,-.008,.006),(darkwood,-.006,.014,-.041,.012)]:
                cube(s*(xmin+dep+w/2),y,z+dz,w,1.18,h,m)
        for x,w,d,m in [(1.19,.45,.077,warm),(1.014,.064,.094,teal),(.984,.016,.066,deep),(.975,.006,.008,darkwood)]:
            cube(s*x,y-.59,1.32,w,d,2.65,m)
        for step in range(5):
            off=(step-2)*.011
            cube(s*.973,y-.59+off,1.24,.015,.006,2.22,warm)
        for z in (.072,.091,.141,1.02,1.047,2.29,2.32):
            cube(s*1.001,y-.59,z,.088,.115,.021,gilt if z in (.141,1.047) else warm)
        if bay:
            for dy in [-.505,.505]:
                for i in range(8):cube(s*(.947-i*.062),y+dy,landing-.184+i*.019,.094,.039,.294-i*.038,teal)
cube(0,3,2.61,3,13,.04,teal)
bake('Millwork',.0018)
# A curved spine and independent endpapers per book. Each volume uses a
# subregion of a leather atlas, read right-side-up on either side of the aisle.
binding=mat('Morocco and gilt','4c2817',.49)
tree=binding.node_tree;nodes=tree.nodes;link=tree.links.new
tex=nodes.new('ShaderNodeTexImage');tex.image=bpy.data.images.load(str(root.parent/'ref'/'bindings.png'));tex.image.pack()
attr=nodes.new('ShaderNodeAttribute');attr.attribute_name='Imprint'
link(attr.outputs['Vector'],tex.inputs[0])
bs=nodes['Principled BSDF'];link(tex.outputs[0],bs.inputs['Base Color'])
height=nodes.new('ShaderNodeRGBToBW');link(tex.outputs[0],height.inputs[0])
link(height.outputs[0],bs.inputs['Metallic'])
relief=nodes.new('ShaderNodeBump');relief.inputs['Strength'].default_value=.29;relief.inputs['Distance'].default_value=.00088
link(height.outputs[0],relief.inputs['Height']);link(relief.outputs[0],bs.inputs['Normal'])
paper=mat('Foredge','b48c53',.83)
sp=[];sf=[];su=[]
limits=[0,169,316,474,628,788,939,1092,1254]
for s in (-1,1):
    for j in range(-6,7):
        y=end+j*1.18
        for k in range(7):
            if j==0 and s==gallery.side and k==2:continue
            z=.055+k*.364
            rest=s==gallery.side and j==0 and k==1
            if rest:z=landing
            dy=-.521
            common=rng.randint(0,15)
            while dy<.478:
                d=rng.uniform(.035,.082);h=rng.uniform(.189,.322)
                if dy+d>.535:break
                x=rng.uniform(1.033,1.072)
                if rest:x=1.205+rng.uniform(-.018,.016)
                q=y+dy+d*.5
                tilt=rng.uniform(-.003,.003)
                cloth=rng.choice(palette)
                cube(s*(x+.096),q,z+h*.5,.18,d*.886,h-.008,paper)
                for side in [-1,1]:
                    cube(s*(x+.094),q+side*.46*d,z+h*.5,.188,.003,h,cloth)
                im=common if rng.random()<.17 else rng.randint(0,15)
                start=len(sp)
                for edge in range(2):
                    for part in range(7):
                        u=part/6
                        x0=s*(x-.011*sin(pi*u))
                        sp.append((x0,q+s*d*(.5-u)+edge*tilt,z+edge*h))
                        su.append(((limits[im%8]+3+(limits[im%8+1]-limits[im%8]-6)*u)/1254,(1-im//8)*.5+.006+edge*.488,0))
                for part in range(6):
                    m=start+part
                    sf.append((m,m+1,m+8,m+7))
                dy+=d+.001
bake('Bound folios')
me=bpy.data.meshes.new('Morocco')
me.from_pydata(sp,[],sf);me.update()
me.attributes.new('Imprint','FLOAT_VECTOR','POINT').data.foreach_set('vector',np.array(su,'f').ravel())
me.polygons.foreach_set('use_smooth',np.ones(len(me.polygons),bool))
me.materials.append(binding)
add('Library collection',data=me)
# Small pools of reflected light and fine grain interrupt large flat surfaces.
def finish(material,scale,distance,contrast):
    tree=material.node_tree
    nodes=tree.nodes;link=tree.links.new
    bs=nodes['Principled BSDF'];rgb0=list(bs.inputs[0].default_value)
    noise=nodes.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=1;noise.inputs['Detail'].default_value=5
    mapping=nodes.new('ShaderNodeVectorMath');mapping.operation='MULTIPLY';mapping.inputs[1].default_value=scale
    link(nodes.new('ShaderNodeTexCoord').outputs['Object'],mapping.inputs[0]);link(mapping.outputs[0],noise.inputs[0])
    bump=nodes.new('ShaderNodeBump');bump.inputs['Distance'].default_value=distance;bump.inputs['Strength'].default_value=.28
    link(noise.outputs[0],bump.inputs['Height']);link(bump.outputs[0],bs.inputs['Normal'])
    ramp=nodes.new('ShaderNodeValToRGB')
    for e,k,t in zip(ramp.color_ramp.elements,[1-contrast,1+contrast],[.24,.76]):
        e.position=t;e.color=(*[v*k for v in rgb0[:3]],1)
    link(noise.outputs[0],ramp.inputs[0]);link(ramp.outputs[0],bs.inputs[0])
finish(warm,(89,6,103),.001,.69)
finish(darkwood,(54,75,9),.001,.63)
finish(teal,(61,55,4),.001,.31)
for m in walnuts:
    finish(m,(98,3.6,237),.00094,.62)
finish(deep,(143,14,65),.00044,.36)
# Window and muntins at the end of the moving perspective.
# The lighter window is inset into a timber end wall rather than filling it.
cube(0,8.99,1.42,2.7,.025,3.05,darkwood)
cube(0,8.94,1.40,1.51,.025,2.39,glow)
# Deep panelling and an arched fanlight at the end of the aisle.
for side in (-1,1):
    for j in range(63):
        x0=(j+.5)/63*.76
        arch=.76-math.sqrt(.76**2-x0*x0)
        cube(x0*side,8.813,1.443-arch/2,.0122,.043,.022+arch,teal)
    for x0 in [.746,.764,.795]:
        line('Archive fanlight',None,[(side*x0*cos(j*pi/64),8.765,.703+x0*sin(j*pi/64)) for j in range(33)],.017,darkwood)
    for j in range(5):
        line('Divisions',None,[(side*r*cos(j*pi/10),8.794,.703+r*sin(j*pi/10)) for r in [.19,.743]],.013,teal)
    line('Rose',None,[(side*.192*cos(j*pi/64),8.791,.703+.192*sin(j*pi/64)) for j in range(33)],.012,darkwood)
cube(0,8.785,.703,1.55,.051,.053,teal)
cube(0,8.84,1.955,1.52,.029,1.04,darkwood)
for side in [-1,1]:
    for x,w,m in [(.76,.074,teal),(.821,.081,warm),(.87,.011,gilt),(.895,.048,deep)]:
        cube(side*x,8.91,1.3,w,.097,2.61,m)
cube(0,8.82,.132,2.21,.16,.273,teal)
cube(0,8.77,.28,2.24,.24,.035,warm)
for i in [-1,1]:
    cube(.532*i,8.85,1.24,.018,.08,2.37,teal)
for i in range(-5,6):cube(.21*i,8.91,1.44,.028,.044,2.88,teal)
for i in range(9):cube(0,8.905,.32*i,2.64,.039,.022,teal)
for j in range(-5,6):
    y=end+j*1.18-.59
    for s in (-1,1):
        cube(.934*s,y,.855,.101,.078,.018,brass)
        cube(.904*s,y,.936,.059,.059,.146,glass)
        for z in [.86,1.015]:cube(.904*s,y,z,.078,.078,.019,gilt)
        for a in [-1,1]:cube(.873*s,y+.03*a,.938,.005,.006,.146,gilt)
    cube(0,y,2.23,.012,.012,.74,gilt)
    ball('Reading light',None,(0,y,1.86),(.126,.126,.142),glass)
    ball('Green glass',None,(0,y,1.932),(.214,.214,.075),darkwood)
bake('Wall lamps',.001)
# The visible end wall and ornaments locate the viewer as well as the colour.
sgn=gallery.side
trim=mat('Sash',gallery.frame,.46)
if gallery.route in ('fern','iris'):
    for a in range(3):
        cube(0,8.886,.62+a*.315,2.48,.017,.024,trim)
    for x in [-.63,0,.63]:
        for r in [.283,.303]:
            line('Fanlight',None,[(x+r*cos(i*pi/36),8.859,.935+r*sin(i*pi/36)) for i in range(37)],.009,trim)
            for j in [-1,1]:cube(x+j*r,8.845,.467,.018,.016,.935,trim)
elif gallery.route=='atlas':
    for r in [.52,.55,.78,.80]:
        line('Brass orrery',None,[(r*cos(i*pi/36),8.84,.79+r*sin(i*pi/36)) for i in range(73)],.011,trim)
    for i in range(12):
        a=pi*i/6
        ball('Dial',None,(.665*cos(a),8.82,.79+.665*sin(a)),(.032,.02,.032),warm)
# Inset desk and brass page stop
for d in [-.535,.535]:
    cube(sgn*.71,end+d,landing+.002,.566,.006,.004,gilt)
cube(sgn*.415,end,landing+.001,.006,1.07,.002,gilt)
for j in range(3):
    cube(sgn*1.095,end+.374,landing+.021+.039*j,.195,.224,.036,palette[(j+4*gallery.idx)%len(palette)],.05*j)
    cube(sgn*.994,end+.374,landing+.021+.039*j,.004,.197,.003,gilt)
bake('Book rest')
if gallery.route in ('fern','iris'):
    for side in (1,):
        for k in range(3):
            y=end+side*(.53-k*.052)
            leaf=mat('Leaf',('417035','517438','21482f')[k],.57)
            pts=[]
            for i in range(9):
                x=sgn*(.952-.048*sin(.5*i+k))
                z=1.142-i*.043-.014*k
                yy=y+.021*cos(i*.87)
                pt=(x,yy,z);pts.append(pt)
                blade=ball('Ivy',None,(x-.031*sgn,yy,z),(.055,.021,.008),leaf)
                blade.rotation_euler=(0,sgn*(.62+.21*sin(i)),(-1)**i*.81)
                if gallery.route=='iris' and i%3==1:
                    ball('Wisteria',None,(x-.059*sgn,yy,z-.052),(.024,.018,.03),palette[10])
            line('Tendril',None,pts,.0023,leaf)
def sunbox(p,target,watts,width,color):
    d=bpy.data.lights.new('Pool of light',type='AREA');d.energy=watts;d.shape='DISK';d.size=width;d.color=color
    ob=add('Pool of light',None,p,d)
    aim(ob,target)
    return ob
def strip(p,target,power,w,h,c):
    obj=sunbox(p,target,power,w,c);obj.data.shape='RECTANGLE';obj.data.size_y=h
    return obj
# Soft practicals stay dim enough to preserve deep edges and warm shadows.
for j in range(-5,6):
    y=end+j*1.18-.59
    for side in (-1,1):
        sunbox((.853*side,y,.918),(.92*side,y+.24,.41),.43,.11,(1,.52,.207))
    sunbox((0,y,1.79),(0,y,.07),2.3,.38,(1,.695,.386))
# Sunlight appears in patches as the tracking camera passes the reading bays.
for y in [-.45,1.14,2.78,4.67,6.55,8.06]:
    strip((.81,y+.66,1.63),(-.55,y-.29,.02),23,.19,.85,(1,.765,.471))
strip((.43,8.63,1.68),(-.36,1,.17),47,1.36,2.06,(1,.804,.569)).data.specular_factor=.07
strip((.69,.62,.81),(.02,0,.27),35,.34,.41,(1,.666,.359))
strip((.62,-.8,1.07),(0,0,.3),8,.65,1,(1,.875,.69))
lightRig=strip((0,-.75,.85),(0,0,.17),6.1,.98,.75,(.762,.843,1))
strip((-.62*gallery.side,end+.47,1.36),(.68*gallery.side,end,.55),39,.46,.92,(1,.81,.58))
strip((.74*gallery.side,end+.433,1.04),(.3*gallery.side,end,.41),11,.42,.61,(1,.824,.565))

strip((.753*gallery.side,end-.43,1.075),(.72*gallery.side,end,.66),5.4,.51,.44,(1,.88,.69))
