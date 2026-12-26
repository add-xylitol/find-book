"""Soft tissue, ear cartilage and secondary motion on groom strands.
The vector fields live in the blend file. No frame handlers or external cache.
"""
import bpy
import numpy as np
import math
from portrait import smooth
from mathutils import Vector
def column(x):return x[:,None]
def add_fields(obj,fields):
    tree=bpy.data.node_groups.new('Motion · '+obj.name,'GeometryNodeTree')
    for dr in ['INPUT','OUTPUT']:
        tree.interface.new_socket(name='Geometry',in_out=dr,socket_type='NodeSocketGeometry')
    def node(kind,x,y):
        n=tree.nodes.new(kind);n.location=(x,y);return n
    link=tree.links.new
    source=node('NodeGroupInput',-740,350)
    end=node('NodeGroupOutput',940,360)
    pos=node('GeometryNodeSetPosition',695,360)
    link(source.outputs[0],pos.inputs['Geometry']);link(pos.outputs[0],end.inputs[0])
    offset=None;controls=[]
    for i,(key,data) in enumerate(fields.items()):
        data=np.ascontiguousarray(data,dtype=np.float32)
        obj.data.attributes.new(key,'FLOAT_VECTOR','POINT').data.foreach_set('vector',data.ravel())
        attr=node('GeometryNodeInputNamedAttribute',-740,70-186*i);attr.data_type='FLOAT_VECTOR';attr.inputs['Name'].default_value=key
        mul=node('ShaderNodeVectorMath',-454,70-186*i);mul.operation='SCALE'
        link(attr.outputs['Attribute'],mul.inputs[0]);mul.label=key
        factor=mul.inputs['Scale'];factor.default_value=0
        controls.append((key,factor))
        if offset is None:offset=mul.outputs[0]
        else:
            add=node('ShaderNodeVectorMath',-315+i*135,25-150*i);add.operation='ADD'
            link(offset,add.inputs[0]);link(mul.outputs[0],add.inputs[1]);offset=add.outputs[0]
    link(offset,pos.inputs['Offset'])
    obj.modifiers.new('Inertia','NODES').node_group=tree
    return controls

class LivingCoat:
    def __init__(self,rig):
        self.controls=[]
        self.whiskers=[]
        head=next(o for o in rig.neck.children if o.type=='MESH')
        mane=next(o for o in head.children if o.type=='CURVES')
        bib=next(o for o in rig.spine.children if o.name.startswith('Bib'))
        bibHair=next(o for o in bib.children if o.type=='CURVES')
        for ob in (head,mane,bibHair):
            hair=ob!=head
            seq=ob.data.position_data if hair else ob.data.vertices
            p=np.empty((len(seq),3),'f');seq.foreach_get('vector' if hair else 'co',p.ravel())
            x,y,z=p.T
            s=np.sign(x)
            tip=np.tile(np.array([0,.13,.56,1]),len(seq)//4) if hair else np.zeros(len(x))
            if ob==bibHair:
                bibmask=tip*smooth(-.02,-.21,y)
                self.controls+=add_fields(ob,{'ruff lag':np.c_[.020*bibmask,.005*s*bibmask,-.002*s*bibmask],
                                             'ruff lift':np.c_[.002*s*bibmask,.004*bibmask,.018*bibmask]})
                continue
            ears=smooth(.041,.096,z)*smooth(.031,.063,abs(x))
            # Let the ear tips flick independently, leaving the cranium in place.
            ear=np.c_[.019*s,.037+0*x,-.025+0*x]*column(ears)
            chin=smooth(.017,-.085,z)*smooth(-.095,-.036,y)
            fringe=smooth(.05,.108,abs(x))*smooth(.076,.009,z)
            flow=.52*chin+.28*fringe
            weight=.019*flow + (.015+.011*fringe+.009*chin)*tip
            fields={'ear R':ear*column(x<0),'ear L':ear*column(x>0),
                    'cheek yaw':np.c_[weight,-5*x*weight,1.6*x*weight],
                    'cheek pitch':np.c_[.19*s*weight,.27*weight,.94*weight],
                    'fluff':np.c_[.006*s,.003+0*y,-.008+0*z]*column((.14+fringe)*tip)}
            self.controls+=add_fields(ob,fields)
        self.whiskers=[o for o in head.children if o.name.startswith('Vibrissa')]
    def pose(self,yaw,lift,ruff,right,left,wind):
        values={'ear R':right,'ear L':left,'cheek yaw':yaw,'cheek pitch':lift,
                'ruff lag':ruff,'ruff lift':.71*lift+.19*wind,'fluff':wind}
        for name,c in self.controls:c.default_value=float(values[name])
        for j,o in enumerate(self.whiskers):
            o.rotation_euler=(.034*lift,.048*lift*(1 if j<8 else -1),.057*yaw)
    def key(self,f):
        for _,c in self.controls:c.keyframe_insert('default_value',frame=f)
        for o in self.whiskers:o.keyframe_insert('rotation_euler',frame=f)

class Attention:
    """Small ocular lead within the original scan, feathered inside each lid.
    A highlight stays on the cornea while attention moves across the visual field.
    """
    def __init__(self,rig):
        head=rig.eyes[0].parent
        points=np.empty((len(head.data.vertices),3),'f')
        head.data.vertices.foreach_get('co',points.ravel())
        x,y,z=points.T
        mask=np.zeros(len(points))
        for eye in rig.eyes:
            a,b,c=eye.location
            mask+=smooth(.021,.010,np.hypot(x-a,(z-c)*1.09))*smooth(-.071,-.093,y)
        self.h=head.shape_key_add(name='Look across',from_mix=False)
        self.v=head.shape_key_add(name='Look up',from_mix=False)
        for k,offset in ((self.h,[.0028,0,0]),(self.v,[0,0,.0021])):
            k.slider_min=-1
            k.data.foreach_set('co',(points+mask[:,None]*offset).astype('f').ravel())
    def pose(self,x,z,blink):
        self.h.value=max(-1,min(1,x))*(1-blink)**2
        self.v.value=max(-1,min(1,z))*(1-blink)**2
    def key(self,frame):
        for k in (self.h,self.v):k.keyframe_insert('value',frame=frame)
