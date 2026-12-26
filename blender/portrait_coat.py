"""Desk portrait groom. The roots use the same skin field as the underlying
surface. The short coat, silver guards and loose ruff bend independently.
No temporal noise or external simulation caches are used.
"""
import numpy as np
from math import tanh
from portrait import smooth as blend,unit
from groom_motion import add_fields,LivingCoat
from phrasing import S

def points(o):
    hair=o.type=='CURVES'
    data=o.data.position_data if hair else o.data.vertices
    p=np.empty((len(data),3),np.float32)
    data.foreach_get('vector' if hair else 'co',p.ravel())
    return p

def brush_mane(ob):
    # Work in individual fibre coordinates. The forehead parts in a chevron
    # above the nose. Keep the dark stripes readable through the shorter pile.
    p=points(ob).reshape(-1,4,3)
    root=p[:,0].copy()
    x,y,z=root.T
    s=np.sign(x);a=abs(x)
    rng=np.random.default_rng(29019)
    broad=np.sin(196*x+43*z+1.34*np.sin(73*y))
    fine=np.sin(531*x-37*y+1.6*np.sin(111*z))+np.cos(417*y+92*x)
    wash=.69*broad+.31*fine
    crown=blend(.034,.071,z)*blend(.089,.045,a)*blend(.080,.023,y)
    temple=blend(.048,.094,a)*blend(.103,.063,z)*blend(-.072,-.004,z)*blend(.115,.051,y)
    ruff=blend(.045,.109,a)*blend(.043,-.019,z)*blend(-.099,-.051,y)
    ear=blend(.052,.109,z)*blend(.066,.097,a)*blend(.015,-.034,y)
    weight=np.clip(crown+.91*temple+.72*ruff+.72*ear,0,1)
    length=np.linalg.norm(p[:,3]-root,axis=1)
    guard=blend(.79,.97,rng.random(len(p)))
    # A coherent lay follows the tangent of the skin. Long guard fibres
    # project past the outline, finer hairs bend back into the adjacent lock.
    n=unit(p[:,1]-root-.166*(p[:,3]-root))
    up=unit(np.c_[3.8*x+.118*wash+.083*np.sin(120*y),
                  .82+.14*wash, .38-8.2*(z-.064)+.093*fine])
    side=unit(np.c_[s*(.21+.10*broad),.39+.099*wash,-.88+.11*wash])
    side=side+(up-side)*ear[:,None]
    d=side+(up-side)*crown[:,None]
    d=unit(d-n*np.sum(n*d,1)[:,None]+n*(.24+.09*guard)[:,None])
    d=unit(d+rng.normal(0,.066,p.shape[0:1]+(3,)))
    strand=length*(.96-.09*ruff)+(.0068*crown+.0065*temple+.006*ruff+.002*ear)*(.78+.32*broad+.16*fine+.73*guard)
    strand=np.minimum(strand,.058)
    bend=unit(np.c_[.63*wash+s*.25,.52*np.sin(173*x+128*z),.28*broad+.15*fine])
    offsets=(.17*d+.26*n,.61*d+.225*n+.051*bend,.943*d+.057*n-.038*bend)
    for j,delta in enumerate(offsets,1):
        target=root+strand[:,None]*delta
        p[:,j]+=(target-p[:,j])*weight[:,None]
    ob.data.position_data.foreach_set('vector',p.astype('f').ravel())
    radii=ob.data.attributes['radius'].data
    r=np.empty(len(radii),'f');radii.foreach_get('value',r)
    r=r.reshape(-1,4)
    r*=1+(.092*crown-.045*temple)[:,None]
    radii.foreach_set('value',r.ravel())
    return p,root,crown,temple,ruff,ear,guard,weight,wash

def skin_field(p):
    x,y,z=p.T
    s=np.sign(x);a=abs(x)
    ear=blend(.04,.105,z)*blend(.039,.077,a)*blend(.043,-.013,y)
    flap=np.c_[.015*s,.033-.076*(z-.094),-.025-.072*(a-.082)]*ear[:,None]
    return {'Pinna R':flap*(x<0)[:,None],'Pinna L':flap*(x>0)[:,None]}

class PortraitCoat(LivingCoat):
    def __init__(self,rig):
        head=next(o for o in rig.neck.children if o.type=='MESH')
        mane=next(o for o in head.children if o.type=='CURVES')
        bib=next(o for o in rig.spine.children if o.name.startswith('Bib'))
        bibHair=next(o for o in bib.children if o.type=='CURVES')
        self.whiskers=[o for o in head.children if o.name.startswith('Vibrissa')]
        self.controls=add_fields(head,skin_field(points(head)))
        p,root,crown,temple,ruff,ear,guard,weight,band=brush_mane(mane)
        x,y,z=root.T
        a=abs(x);s=np.sign(x)
        reach=np.linalg.norm(p[:,3]-root,axis=1)
        mass=blend(.008,.036,reach)
        tip=np.array([0,.073,.41,1.])
        # The same displacement is applied to every root as to its patch of
        # scalp. Bending is transverse to each fibre, with zero at the root.
        fields={k:np.repeat(v,4,axis=0) for k,v in skin_field(root).items()}
        axis=unit(p[:,3]-root)
        def field(name,d,w,profile=tip,project=.82):
            d=d-project*np.sum(axis*d,axis=1)[:,None]*axis
            v=d*(w*reach)[:,None]
            fields[name]=(v[:,None,:]*profile[None,:,None]).reshape(-1,3)
        sweep=np.c_[1+.147*band,-5.9*x-.073*band,1.68*x+.081*band]
        pitch=np.c_[.21*s,.33+.085*band,.94+.032*band]
        light=np.clip(.81*crown+.53*temple+.26*ear,0,1)*(.82+.22*band)
        heavy=np.clip(.96*ruff+.55*temple+.38*crown,0,1)*(.52+.43*mass+.29*guard-.086*band)
        field('Forehead',sweep,.43*light)
        field('Crest lift',pitch,.31*light)
        field('Undercoat',sweep,.34*heavy)
        field('Long guards',sweep,.32*heavy*(.46+.5*mass+.44*guard))
        field('Cheek return',pitch,.43*heavy,project=.56)
        field('Nap',np.c_[s*.58, .4+0*s, -.48+.14*band],.17*(.73*heavy+.36*light))
        for side,label in [(-1,'R'),(1,'L')]:
            base=(x*side>0)*blend(.06,.102,a)*blend(-.069,-.01,z)*blend(.092,.058,z)*blend(.078,.027,y)*blend(-.077,-.013,y)
            field('Ear silk '+label,np.c_[s*.51,.78+0*s,-.52+.13*band],.44*ear*(x*side>0))
            field('Rake '+label,np.c_[-s*.46,.13+0*s,-.68+.12*band],.86*base,project=.14)
        self.controls+=add_fields(mane,fields)
        x,y,z=points(bibHair).T
        flank=blend(-.01,-.242,y)*np.tile(tip,len(x)//4)
        self.controls+=add_fields(bibHair,{
            'Ruff sweep':np.c_[.023*flank,.006*np.sign(x)*flank,-.002*np.sign(x)*flank],
            'Ruff resettle':np.c_[.003*np.sign(x)*flank,.005*flank,.018*flank]})

    def drive(self,name,t,q,sample,step):
        # A multi-tap damped response to changes in angle. The lag is shorter
        # for low fibres than for long silk. A negative lobe settles the tips.
        fixed=name in ('read','follow')
        if fixed:
            # Interactive postures have no fixed playback direction. Comb them
            # for gravity and neck compression, never for an assumed wind.
            q1=q2=q3=q4=q
            g=1.
        else:
            q1,q2,q3,q4=[sample(name,t-step*f) for f in (1.1,2.65,4.45,7.1)]
            g=S(0,.053,t)*S(1,.952,t)
        def swing(prev):
            return prev['yaw']-q['yaw']+.68*(prev['tilt']-q['tilt'])+3*(prev['sway']-q['sway'])
        def up(prev):
            return q['pitch']-prev['pitch']+4.2*(q['low']-prev['low'])
        fall=.53*(q['tilt']-.118)-.23*(q['yaw']+.064)
        short=tanh(4.9*g*(swing(q1)-.23*(swing(q2)-swing(q1)))+.59*fall)
        middle=tanh(2.94*g*(swing(q2)-.21*(swing(q4)-swing(q2)))+.83*fall)
        long=tanh(2.12*g*(swing(q3)+.29*(swing(q3)-swing(q4)))+fall)
        ripple=.078*q['w']
        loft=tanh(g*(4.15*up(q2)-1.25*(up(q4)-up(q3)))+.47*(q['pitch']-.042)+ripple)
        values={'Pinna R':q['right'],'Pinna L':q['left'],'Forehead':short,
                'Crest lift':tanh(5.93*g*up(q1)+.49*(q['pitch']-.042)+ripple),
                'Undercoat':middle,'Long guards':long,'Cheek return':loft,
                'Nap':g*(.23*q['w']+.45*(long-short)),
                'Ruff sweep':.68*long,'Ruff resettle':.59*loft}
        for side,label,key in [(-1,'R','right'),(1,'L','left')]:
            values['Ear silk '+label]=g*(q2[key]-q[key])+.17*q[key]
            values['Rake '+label]=(.56*q.get('press',0)+.51*q1.get('press',0)+.27*q1.get('drag',0)) if q.get('s')==side else 0
        for k,v in self.controls:v.default_value=float(values[k])
        for j,o in enumerate(self.whiskers):
            o.rotation_euler=(.026*loft,.042*loft*(1 if j<9 else -1),.045*middle)
