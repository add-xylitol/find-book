"""Smooth continuous skin with graduated fur over separately controlled stifles and hocks."""
import bpy,math
import numpy as np
from mathutils import Matrix,Vector as V,Quaternion
import portrait as P
from tufts import hind_foot

class Legs:
    def __init__(self,rig):
        self.limbs=[]
        self.bones=[]
        self.arm=P.obj('Paw controls',bpy.data.armatures.new('Limb arcs'),rig.root)
        self.arm.show_in_front=True
        bpy.context.view_layer.objects.active=self.arm
        bpy.ops.object.mode_set(mode='EDIT')
        self.z=np.linspace(0,.216,10)
        for k in range(4):
            for i in range(len(self.z)):
                b=self.arm.data.edit_bones.new(f'Leg.{k}.{i}')
                b.head=(0,0,0);b.tail=(0,.016,0)
        bpy.ops.object.mode_set(mode='OBJECT')
        for k,(thigh,paw,s,hind,base,shin) in enumerate(rig.legs):
            if hind:hind_foot(paw,s)
            for obj in (thigh,shin):
                for ch in obj.children_recursive:ch.hide_render=True;ch.hide_set(True)
                obj.hide_render=True;obj.hide_set(True)
            bones=[self.arm.pose.bones[f'Leg.{k}.{i}'] for i in range(len(self.z))]
            self.bones+=bones
            # One surface from the shoulder or rump down to the base of the toes.
            rng=np.random.default_rng(670+k)
            off=[-.042,-.025,0,.034,.079,.110,.140,.165,.20,.216,.224]
            radii=[.013,.037,.055,.060,.055,.042,.030,.024,.020,.017,.012] if hind else [.01,.038,.047,.046,.040,.033,.028,.026,.024,.022,.015]
            h=np.linspace(-.042,.224,34)
            u=np.arange(24)*math.tau/24
            r=np.interp(h,off,radii)
            a,b=np.meshgrid(u,h)
            pts=np.stack([np.cos(a)*r[:,None],np.sin(a)*r[:,None]*(1.14 if hind else 1.04),-b],2).reshape(-1,3)
            faces=[]
            for i in range(len(h)-1):
                for j in range(24):
                    f=24*i+j;g=24*i+(j+1)%24
                    faces.append((f,f+24,g+24,g))
            n=15300 if hind else 5700
            t=rng.uniform(-.028,.218,n);angle=rng.uniform(0,math.tau,n)
            radius=np.interp(t,off,radii)-.0009
            normal=np.c_[np.cos(angle),np.sin(angle),np.zeros(n)]
            root=normal*radius[:,None];root[:,1]*=1.14 if hind else 1.04;root[:,2]=-t
            if hind:
                tuft=.011+.028*P.smooth(.193,.079,t)
                tuft*=1+.19*np.sin(18*angle+49*t)+.11*np.sin(39*angle)
                tip=root+(tuft*rng.uniform(.43,1.27,n))[:,None]*(normal*.57+[0,.044,-.89]+rng.normal(0,.115,(n,3)))
            else:tip=root+((.008+.017*P.smooth(.186,.04,t))*rng.uniform(.4,1.3,n))[:,None]*(normal*.54+[0,.14,-.83]+rng.normal(0,.135,(n,3)))
            w=np.c_[-np.sin(angle),np.cos(angle),rng.normal(0,.22,n)]*.00025
            j=len(pts)
            faces.extend((i,i+1,i+2) for i in range(j,j+3*n,3))
            pts=np.concatenate([pts,np.stack([root-w,root+w,tip],1).reshape(-1,3)])
            me=bpy.data.meshes.new('Cashmere');me.from_pydata(pts.tolist(),[],faces);me.update()
            me.polygons.foreach_set('use_smooth',np.ones(len(faces),bool))
            color=P.mix(P.white,P.silver,P.smooth(.161,.042,-pts[:,2])*(.98 if hind else .24))
            if hind:
                d=-pts[:,2]
                bands=P.smooth(.224,.17,d)*P.smooth(.108,.163,d)
                bands*=.22+.09*np.cos(330*d+np.sin(61*pts[:,1]))
                color=P.mix(color,P.silver,bands)
            color[j:]*=rng.uniform(.77,1.24,(n,1)).repeat(3,axis=0)
            me.attributes.new('Pigment','FLOAT_COLOR','POINT').data.foreach_set('color',np.c_[color,np.ones(len(pts))].astype('f').ravel())
            me.materials.append(P.skin)
            ob=P.obj(('Hind' if hind else 'Fore')+(' · R' if s<0 else ' · L'),me,rig.root)
            for i,bone in enumerate(bones):
                group=ob.vertex_groups.new(name=bone.name)
                w=np.maximum(0,1-abs(np.clip(-pts[:,2]/.024,0,9)-i))
                quant=np.rint(w*96).astype(int)
                for p in range(1,97):
                    ids=np.where(quant==p)[0].tolist()
                    if ids:group.add(ids,p/96,'REPLACE')
            mod=ob.modifiers.new('Continuous coat','ARMATURE');mod.object=self.arm
            self.limbs.append((s,hind,base,paw,bones))
    def bend(self,bones,hip,knee,hock,toes):
        # Clamped cubic centreline with parallel transported cross sections.
        def point(t):
            t=min(1,max(t,0));u=1-t
            return u**3*hip+3*t*u*u*knee+3*t*t*u*hock+t**3*toes
        prev=V((0,0,-1));q=Quaternion()
        for b,d in zip(bones,self.z):
            t=float(d)/.216
            axis=(point(t+.02)-point(t-.02)).normalized()
            q=prev.rotation_difference(axis)@q
            b.location=point(t)-q@V((0,0,-d))
            b.rotation_quaternion=q
            prev=axis
