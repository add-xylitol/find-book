"""Gallery longhair. Metric, Z up, nose -Y.
Fit the photographic scan to a smaller mobile skull, groom curves in surface
space. The paws, hocks, shoulder girdle, tail, skull and eyes have separate pivots.
"""
import bpy,bmesh,math,os
import numpy as np
from mathutils import Vector,Matrix
import fa_lib as L
from math import sin,cos,pi
from types import SimpleNamespace
v=Vector
white=(.76,.747,.693)
silver=(.076,.083,.098)
charcoal=(.007,.009,.015)
def unit(d): return d/np.maximum(1e-7,np.linalg.norm(d,axis=1)[:,None])
def smooth(a,b,x):
    f=np.clip((x-a)/(b-a),0,1)
    return f*f*(3-2*f)
def mix(a,b,x):
    return np.array(a)+(np.array(b)-np.array(a))*np.array(x)[...,None]
def obj(name,data,parent=None,pos=(0,0,0)):
    ob=bpy.data.objects.new(name,data)
    collection.objects.link(ob)
    ob.parent=parent
    ob.location=pos
    if data is None: ob.empty_display_size=.033
    return ob
def ball(name,pa,pos,size,mat):
    bm=bmesh.new()
    bmesh.ops.create_uvsphere(bm,u_segments=32,v_segments=20,radius=1)
    me=bpy.data.meshes.new(name)
    bm.to_mesh(me);bm.free()
    me.polygons.foreach_set('use_smooth',np.ones(len(me.polygons),bool))
    me.materials.append(mat)
    ob=obj(name,me,pa,pos);ob.scale=size
    return ob
def fur_material(name,image=None,hair=True):
    mat,nt,bs=L.new_mat(name)
    L.setb(bs,rough=.81,spec=.14,sheen=.07,sheen_r=.44)
    a=nt.nodes.new('ShaderNodeAttribute');a.attribute_name='Pigment'
    col=a.outputs['Color']
    if image:
        tex=nt.nodes.new('ShaderNodeTexImage')
        tex.image=image
        nt.links.new(a.outputs['Vector'],tex.inputs[0]);col=tex.outputs[0]
    if hair:
        hair_bs=nt.nodes.new('ShaderNodeBsdfHairPrincipled')
        hair_bs.parametrization='COLOR'
        hair_bs.inputs['Roughness'].default_value=.395
        hair_bs.inputs['Radial Roughness'].default_value=.46
        hair_bs.inputs['Random Roughness'].default_value=.215
        nt.links.new(col,hair_bs.inputs['Color'])
        output=next(o for o in nt.nodes if o.type=='OUTPUT_MATERIAL')
        nt.links.new(hair_bs.outputs[0],output.inputs[0])
        return mat
    nt.links.new(col,bs.inputs['Emission Color'])
    nt.links.new(col,bs.inputs['Base Color'])
    return mat
def groom(ob,n,brush,image=None):
    me=ob.data
    me.calc_loop_triangles()
    tris=me.loop_triangles
    A=np.empty(len(tris),'f');tris.foreach_get('area',A)
    sample=rand.choice(len(A),n,p=A/A.sum())
    tri=np.empty((len(tris),3),'i');tris.foreach_get('vertices',tri.ravel())
    face=tri[sample]
    w=rand.dirichlet([1,1,1],n)
    def interp(a,ind=face):return (a[ind]*w[:,:,None]).sum(axis=1)
    p=np.empty((len(me.vertices),3),'f');normal=p.copy()
    me.vertices.foreach_get('co',p.ravel());me.vertices.foreach_get('normal',normal.ravel())
    base=interp(p);norm=unit(interp(normal))
    length,dir,color=brush(base,norm)
    if image:
        loops=tri.copy();tris.foreach_get('loops',loops.ravel())
        uv=np.empty((len(me.loops),2),'f')
        me.uv_layers.active.data.foreach_get('uv',uv.ravel())
        st=interp(uv,loops[sample])
        color=np.c_[st,np.zeros(n)]
    else:
        swatch=me.attributes.new('Pigment','FLOAT_COLOR','POINT')
        c=brush(p,normal)[2]
        swatch.data.foreach_set('color',np.c_[c,np.ones(len(p))].astype('f').ravel())
        me.materials.append(skin)
        color*=rand.uniform(.72,1.13,(n,1))
    # Spatially coherent locks. Each root has a fine secondary wave;
    # the longer guards break the outline without ballooning the ruff.
    x,y,z=base.T
    chest=(ob.name=='Bib & saddle')
    guard=rand.random((n,1))>.916
    bundle=np.sin(164*x+28*z+np.sin(92*z)*.68+13*y)+np.sin(130*y-21*x+32*z)
    stream=np.sin(380*x+63*z+np.cos(41*y))+np.cos(188*y+38*z+np.cos(135*x))
    length=length[:,None]*rand.uniform(.57,1.17,(n,1))*(1+.36*guard)
    length*=1+.112*bundle[:,None]+.065*stream[:,None]
    d=unit(dir)
    # Clump tips around the local grooming direction on both flanks.
    flow=np.stack([-.174*np.sin(251*x+1.6*np.sin(44*z))+.088*stream,
                   -.14*np.sin(237*y+1.4*np.cos(70*x+22*z)),
                   .105*np.cos(79*y+151*x)],1)
    a=norm+rand.normal(0,.039,(n,3))
    b=unit(d+flow+rand.normal(0,.045,(n,3))*(1+guard))
    arc=np.stack([np.cos(112*z+149*x),np.sin(94*z+156*y),.16*bundle],1)
    root=base-.00021*norm
    knots=np.stack((root,root+length*(.245*a+.166*d),root+length*(.673*b+.162*a+.082*arc),root+length*(b+.02*a-.041*arc)),axis=1)
    if not image:color*=np.clip(.975+.092*bundle+.032*stream,.72,1.24)[:,None]
    dat=bpy.data.hair_curves.new('Undercoat')
    dat.add_curves([4]*n)
    dat.position_data.foreach_set('vector',knots.astype('f').ravel())
    radius=dat.attributes.new('radius','FLOAT','POINT')
    r=rand.uniform(.000064,.000125,(n,1))*np.clip(length/.012,.31,1.12)*(1+.21*guard)
    radius.data.foreach_set('value',(r*np.array([1,.9,.55,.056])).astype('f').ravel())
    pigment=dat.attributes.new('Pigment','FLOAT_VECTOR','CURVE')
    pigment.data.foreach_set('vector',color.astype('f').ravel())
    dat.materials.append(fur_material('Frost • face',image) if image else fibre)
    return obj('Groom · '+ob.name,dat,ob)
def sweep(name,pa,position,rings,sides=48):
    pts=[];faces=[]
    for i,(center,u,w) in enumerate(rings):
        for j in range(sides):
            theta=j*2*pi/sides
            pts.append(v(center)+v(u)*cos(theta)+v(w)*sin(theta))
            if i:
                a=(i-1)*sides
                k=(j+1)%sides
                faces.append((a+j,a+k,a+k+sides,a+j+sides))
    faces.extend([tuple(reversed(range(sides))),tuple(range(len(pts)-sides,len(pts)))])
    me=bpy.data.meshes.new(name)
    me.from_pydata(pts,[],faces)
    bm=bmesh.new();bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm,faces=bm.faces[:]);bm.to_mesh(me);bm.free()
    me.polygons.foreach_set('use_smooth',np.ones(len(me.polygons),bool));me.update()
    return obj(name,me,pa,position)
def whisker(parent,pts,mat):
    cr=bpy.data.curves.new('Guard','CURVE');cr.dimensions='3D'
    cr.resolution_u=12;cr.bevel_depth=.000216;cr.bevel_resolution=1
    sp=cr.splines.new('BEZIER');sp.bezier_points.add(len(pts)-1)
    for p,q,r in zip(sp.bezier_points,pts,[1,.72,.04]):
        p.co=q;p.handle_left_type=p.handle_right_type='AUTO';p.radius=r
    cr.materials.append(mat)
    return obj('Vibrissa',cr,parent)
def skull(cols,neck):
    cat,arm,_=L.build_cat(cols)
    cat.parent=None;cat.modifiers.clear()
    bpy.data.objects.remove(arm,do_unlink=True)
    cat.name='Portrait • fitted scan'
    me=cat.data
    # Gather scan into an independent skull and tucked under-chin.
    bm=bmesh.new();bm.from_mesh(me)
    # Fold the thick scanned whiskers under the cheek with continuous
    # topology before grooming. Real guard hairs have independent curves.
    for pt in bm.verts:
        x,y,z=pt.co
        u=abs(x-.003)
        boundary=-.255+.72*(u-.033)
        if u>.033 and z<.324 and y<boundary:
            pt.co.y+=min(1.,(u-.033)/.022)*1.11*(boundary-y)
    drop=[p for p in bm.verts if p.co.z<.14 or p.co.y>.086]
    bmesh.ops.delete(bm,geom=drop,context='VERTS')
    bm.to_mesh(me);bm.free()
    P=np.empty((len(me.vertices),3),'f')
    me.vertices.foreach_get('co',P.ravel())
    x,y,z=P.T.copy()
    # A softer forehead, rounded lower cheek and a narrower neck opening.
    t=smooth(.273,.172,z);u=smooth(-.066,.086,y)
    P[:,0]*=(1-t*.98)*(1-u*.99)
    P[:,2]=z+(.32-z)*u*.89+.109*t
    P[:,1]=y+(-.125-y)*t*.88-.105*u
    origin=np.array([.003,-.138,.323])
    # Align the natural slant of the original head before posing.
    R=Matrix.Rotation(-.155,3,'Y')
    P=(P-origin)@np.array(R).T
    P*=np.array([1.018,1,1.015])
    x,y,z=P.T.copy()
    ridge=smooth(.052,.103,z)*smooth(.052,.101,abs(x))
    P[:,2]+=ridge*.020-.012*smooth(.07,.113,z)
    P[:,0]*=1-.19*smooth(.071,.163,abs(x))*smooth(.038,-.024,z)
    P[:,0]+=ridge*.011*np.sign(x)
    P[:,2]+=.012*smooth(.049,.093,z)*smooth(.099,.015,abs(x))
    P[:,0]*=1-.065*smooth(.006,.082,z)*smooth(.107,.072,abs(x))
    P[:,2]-=.017*smooth(.105,.154,abs(x))*smooth(.02,-.028,z)
    # Taper the cheek line into the ruff instead of a straight horizontal jaw.
    cheek=smooth(.05,.118,abs(x))*smooth(.075,-.02,z)
    P[:,0]*=1-.053*cheek
    P[:,2]-=.010*cheek+.007*smooth(.06,-.04,z)*smooth(-.08,.002,y)
    # Round the eye openings locally, keeping the measured distance of the pupils.
    for ex,ez in [(-.037,.0128),(.038,.0122)]:
        area=smooth(.037,.014,np.hypot(x-ex,(z-ez)*1.12))*smooth(-.066,-.093,y)
        P[:,2]+=((z-ez)*.24-.188*(abs(x)-.037))*area
        P[:,0]+=(x-ex)*.055*area
    me.vertices.foreach_set('co',P.astype('f').ravel());me.update()
    cat.parent=neck;cat.location=(0,0,0)
    mat=cat.data.materials[0]
    tex=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED').inputs['Base Color'].links[0].from_node.image
    def face(p,n):
        x,y,z=p.T
        dist=np.hypot(abs(x)-.038,z-.012)
        lip=np.hypot(x,(z+.024)*1.1)
        smoothface=smooth(-.040,-.086,y)
        length=.016-.010*smoothface
        length*=1-.999*smoothface*np.maximum(smooth(.036,.020,dist),smooth(.042,.013,lip))
        length*=1-.72*smooth(.057,.109,z)
        length*=1+.40*smooth(.052,.112,abs(x))
        length+=.016*smooth(.04,-.035,z)*smooth(.052,.108,abs(x))*smooth(-.11,-.05,y)
        d=n*.7+np.stack([x*4.1, .20+z, -1.08+smooth(.02,.093,z)*1.57],1)
        return length,d,None
    groom(cat,143000,face,tex)
    # Use the scan's iris, adjusting its gloss in place.
    nt=mat.node_tree
    bs=next(n for n in nt.nodes if n.type=='BSDF_PRINCIPLED')
    pigment=bs.inputs['Base Color'].links[0].from_socket
    tex.pack() if not tex.packed_file else None
    nt.links.new(pigment,bs.inputs['Emission Color'])
    bs.inputs['Emission Strength'].default_value=.011
    bs.inputs['Sheen Weight'].default_value=.12
    attr=me.attributes.new('Corneal','FLOAT','POINT')
    x,y,z=P.T
    mask=smooth(.021,.014,np.hypot(abs(x)-.039,(z-.012)*1.17))*smooth(-.073,-.091,y)
    attr.data.foreach_set('value',mask.astype('f'))
    a=nt.nodes.new('ShaderNodeAttribute');a.attribute_name='Corneal'
    p=nt.nodes.new('ShaderNodeMapRange')
    p.inputs[3].default_value=.83;p.inputs[4].default_value=.14
    nt.links.new(a.outputs['Fac'],p.inputs[0]);nt.links.new(p.outputs[0],bs.inputs['Roughness'])
    rim=L.mat_basic('Lashes',L.C('#302222'),.46)
    iris=L.mat_basic('Honey',L.C('#bd843d'),.32,spec=.25)
    pupil=L.mat_basic('Ink',L.C('#130f18'),.21,spec=.21,coat=.28,coat_r=.12)
    light=L.mat_emission('Window glint',(1,.94,.80,1),2.6)
    cloud=L.mat_basic('Silk',L.C('#fff4e1'),.62,sheen=.55)
    # Lid deformation targets the scan's original eyes as well as the cornea.
    cat.shape_key_add(name='Basis')
    blink=cat.shape_key_add(name='Slow blink')
    shut=P.copy()
    eyes=[]
    for s,c in [(-1,(-.031,-.237,.341)),(1,(.042,-.232,.329))]:
        center=np.array(R)@(np.array(c)-origin)*np.array([1.018,1,1.015])
        xx,yy,zz=center
        mask=smooth(.031,.017,abs(P[:,0]-xx))*smooth(.043,.013,abs(P[:,2]-zz))*smooth(-.064,-.083,P[:,1])
        shut[:,2]-=(P[:,2]-zz)*mask*.972
        shut[:,1]-=mask*.004
        eye=obj('Cornea',None,cat,(xx,yy-.002,zz));eyes.append(eye)
        eye.rotation_euler.z=s*.27
        # Small reflection lies on the actual corneal surface
        from mathutils.bvhtree import BVHTree
        tree=BVHTree.FromPolygons(P.tolist(),[tuple(f.vertices) for f in me.polygons])
        for dx,dz,r in [(.005,.005,.00167),(.0073,.002,.00076),(-.005,-.005,.00044)]:
            point,_,_,_=tree.ray_cast(Vector((xx+dx,-.22,zz+dz)),Vector((0,1,0)))
            if point:ball('Daylight',cat,point,(r,r*.68,r),light)
        for j in range(9):
            u=j/8
            tip=.16+.013*sin(4*j+s)-.045*u*u
            whisker(cat,[(s*(.021+.01*u),-.117,-.026-.019*u),(s*(.079+.01*sin(j)),-.142,-.017-.07*u),(s*tip,-.142+.014*cos(5*j),-.011-.125*u+.005*sin(j))],cloud)
        for j in range(3):
            whisker(cat,[(s*.064,-.082,.05),(s*(.08+j*.009),-.098,.078),(s*(.107+j*.012),-.087,.093+j*.008)],cloud)
    blink.data.foreach_set('co',shut.astype('f').ravel())
    return eyes,blink
def make(cols):
    global collection,rand,fibre,skin
    collection=cols['Cat'];rand=np.random.default_rng(843)
    skin=fur_material('Cashmere',hair=False)
    fibre=fur_material('Silver tabby • coat')
    root=obj('Walking rig',None)
    spine=obj('Spine',None,root,(0,0,.205))
    neck=obj('Atlas',None,spine,(0,-.162,.117))
    eyes,blink=skull(cols,neck)
    def torso(p,n):
        x,y,z=p.T
        stripe=np.cos(58*y+12*z+np.sin(34*x)*1.4+np.sin(z*36))
        back=smooth(-.078,.054,z+.032*np.cos(24*y)+.016*stripe)
        side=smooth(.054,.105,abs(x))*smooth(-.135,-.024,z)*smooth(-.28,-.18,y)
        grey=mix(silver,charcoal,.15+.74*smooth(.04,.99,stripe))
        saddle=smooth(-.215,-.083,y+.026*np.sin(40*x+57*z))*back
        pigment=mix(white,grey,np.maximum(saddle,side*.97))
        # The white collar parts in the middle and breaks into long bib locks.
        bib=smooth(-.04,-.229,y)*smooth(.128,.01,abs(x))
        length=.023+.025*side+.039*bib+.009*smooth(-.091,.021,z)
        drape=np.stack([1.52*x+.19*np.sin(36*z+45*x),.68-.83*bib,-1.12+.22*np.sin(x*122+z*28)],1)
        return length,n*.437+drape,pigment
    rings=[(-.276,.009,.008,.067),(-.256,.047,.064,.059),(-.224,.074,.093,.043),(-.17,.087,.109,.036),(-.105,.096,.114,.026),(-.044,.096,.105,.015),(.04,.093,.094,.018),(.11,.107,.112,.011),(.163,.115,.119,.004),(.204,.104,.105,0),(.24,.068,.079,.003),(.255,.04,.04,0),(.263,.009,.009,0)]
    if os.getenv('PORTRAIT'):
        rings=[(-.293,.004,.003,.004),(-.271,.061,.087,.015),(-.241,.083,.106,.019),(-.198,.104,.125,.02),(-.16,.108,.137,.021),(-.1,.117,.138,.018),(-.01,.119,.126,.017),(.065,.13,.12,.009),(.121,.142,.128,.004),(.16,.146,.124,0),(.193,.129,.112,.002),(.231,.096,.085,.006),(.252,.059,.042,0),(.26,.01,.018,0)]
    trunk=sweep('Bib & saddle',spine,(0,0,0),[((0,y,z),(w*1.04,0,0),(0,0,h)) for y,w,h,z in rings])
    groom(trunk,142000,torso)
    legs=[]
    pad=L.mat_basic('Milk socks',(*white,1),.81,sheen=.42)
    for hind in (False,True):
        for side in (-1,1):
            def stocking(p,n):
                x,y,z=p.T
                color=mix(white,silver,smooth(-.166,-.095,z)*(.84 if hind else .19))
                return .009+.014*smooth(-.165,-.06,z), n*.71+np.array([0,.12,-.83]),color
            profile=[(.03,.032,.00),(0,.058,0),(-.044,.062,-.015),(-.09,.05,-.022),(-.123,.038,.006),(-.15,.032,.011),(-.178,.031,.0),(-.191,.021,-.002)] if hind else [(.035,.028,0),(.002,.046,0),(-.047,.043,.003),(-.088,.04,.012),(-.123,.033,.01),(-.17,.032,0),(-.19,.024,-.002)]
            pos=(side*(.074 if hind else .059),.16 if hind else -.151,.209)
            leg=sweep('Hock' if hind else 'Shoulder',root,pos,[((0,y,z),(r,0,0),(0,r*1.02,0)) for z,r,y in profile])
            groom(leg,8800,stocking)
            # Independent lower leg, rotated around the elbow / knee.
            lower=sweep('Shin',root,pos,[((0,0,z),(r,0,0),(0,r,0)) for z,r in [(.017,.018),(0,.034),(-.034,.034),(-.074,.029),(-.099,.024),(-.109,.012)]])
            groom(lower,4300,lambda p,n:(np.full(len(p),.010),n*.65+np.array([0,.06,-1]),np.tile(white,(len(p),1))))
            paw=obj('Wrist',None,root,(0,0,-.184))
            f=ball('Mitten',paw,(0,-.010,0),(.030,.041,.023),pad)
            f.data.transform(Matrix.Diagonal((*f.scale,1)));f.scale=(1,1,1);f.data.update()
            f.data.materials.clear()
            fp=np.empty((len(f.data.vertices),3),'f')
            f.data.vertices.foreach_get('co',fp.ravel())
            fp[:,2]+=.012*smooth(-.026,.013,fp[:,1])*smooth(-.005,.024,fp[:,2])
            fp[:,2]=np.maximum(fp[:,2],-.022)
            f.data.vertices.foreach_set('co',fp.ravel());f.data.update()
            groom(f,4400,lambda p,n:(np.full(len(p),.006),n*.78+np.array([0,-1,-.2]),np.tile(white,(len(p),1))))
            for i in (-1,0,1):
                ball('Bean',paw,(.014*i,-.038+.004*abs(i),-.006),(.0124,.016,.017),pad)
            legs.append((leg,paw,side,hind,v(pos),lower))
    # Arc length along a curled, plume-like tail.
    path=[]
    for i in range(48):
        t=i/47
        path.append(v((.046*sin(3.4*t),.21*sin(2.08*t)+.049*t,.297*t*t+.04*sin(4.1*t))))
    # For the seated pose the plume rests on the table, its tip curls back to the left.
    seated=os.getenv('PORTRAIT')
    if seated:
        path=[]
        for i in range(48):
            t=i/47
            a=.08+2.71*t
            path.append(v((.013+.239*sin(a),.018+.229*cos(a)-.062*t,.050+.056*(1-t)**5+.006*sin(6*t))))
    rings=[]
    for i,p in enumerate(path):
        t=i/47
        tangent=(path[min(i+1,47)]-path[max(i-1,0)]).normalized()
        w=tangent.cross(v((0,0,1) if seated else (1,0,0))).normalized()
        r=(.022+.014*sin(t*2.6))*math.sqrt(1-.999*smooth(.91,1,t))
        rings.append((p,w.cross(tangent)*r,w*r))
    tail=sweep('Plume',root if seated else spine,(0,0,0) if seated else (0,.199,.027),rings)
    def plume(p,n):
        x,y,z=p.T
        t=np.sqrt(x*x+y*y+z*z)
        if seated:t=np.arctan2(x-.013,y-.018)*.178
        col=mix(np.array(silver)*1.2,charcoal,.29+.32*np.sin(39*t)**2+.30*smooth(.29,.41,t))
        if seated:
            direction=np.stack([y*3.4,-3*x,-.14+0*x],1)
            return .023+.012*smooth(-.2,.15,y),n*.82+direction,col
        return .026+.019*smooth(0,.3,y),n*.71+np.array([-.053,.74,.12]),col
    groom(tail,49000,plume)
    return SimpleNamespace(**{k:val for k,val in locals().items() if k in ('root','spine','neck','blink','eyes','tail','legs')})
