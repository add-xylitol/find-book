"""A seated longhair with idle actions sharing a neutral start and end pose."""
import sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from desk import *
from portrait_coat import PortraitCoat
from mathutils import Euler,Matrix
import scratch
coat=PortraitCoat(rig)
wag=[]
if os.getenv('PORTRAIT'):
    from groom_motion import add_fields
    for ob in [rig.tail,*rig.tail.children]:
        hair=ob.type=='CURVES'
        vs=ob.data.position_data if hair else ob.data.vertices
        pc=np.empty((len(vs),3),'f')
        vs.foreach_get('vector' if hair else 'co',pc.ravel())
        x,y,z=pc.T
        tailmask=P.smooth(-.084,-.247,y)
        wag+=add_fields(ob,{'Tip flick':np.stack([-.20*tailmask,-.12*tailmask,.16*tailmask],1),
                            'Lift':np.stack([.006*tailmask,.015*tailmask,.011*tailmask],1)})
out=root.parent/'render'/'nocturne'/'home';out.mkdir(parents=True,exist_ok=True)
from phrasing import S,beat as accent,arc,phase,pulse
from groom_motion import Attention
attention=Attention(rig)
shots={'breathe':108,'scratch':80,'scratchLeft':86,'listen':98,'wash':117,'doze':139,'pat':80}
def motion(name,t):
    t=sat(t)
    f=t*(shots[name]-1)
    a=lambda *keys:arc(f,*keys)
    b=lambda l,m,r:accent(f,l,m,r)
    stay=lambda l,i,o,r:phase(f,l,i,o,r)
    eye=gx=gz=left=right=reach=beat=wash=pat=wipe=lean=sway=bank=toe=weight=0
    yaw=-.064;tilt=.118;pitch=.042;low=0
    # The chest fills slowly, the chin follows, the tail tip settles last.
    w=sin(2*pi*t)*sin(pi*t)**2
    breath=.0042*a((0,0),(.32*(shots[name]-1),1),(.78*(shots[name]-1),-.31),(shots[name]-1,0))
    tail=.064*w
    if name=='breathe':
        eye=.956*pulse(f,49,52.8,62,1.6)
        gx=.34*stay(10,15,31,41)-.13*b(61,67,88)
        gz=.25*b(15,25,43)
        left=.52*b(62,65.2,75)-.08*b(74,77,83)
        right=.31*b(68,72,82)
        yaw+=.046*a((0,0),(15,.08),(27,1),(38,.89),(57,-.34),(96,0))
        tilt-=.032*b(15,33,84)
        pitch+=.024*b(42,56,78)-.025*b(9,25,39)
        sway=.0036*b(14,40,98)
        tail+=.092*b(71,78,96)-.034*b(88,97,106)
    if name=='follow':
        az=2*t-1;w=0
        gx=.72*az;gz=.26*az**2
        yaw+=.61*az
        tilt-=.122*az
        pitch-=.078*az**2
        sway=.018*az;bank=.048*az
        breath=.0017*az*az
        left=.33*max(az,0);right=.38*max(-az,0)
        tail=.076*az
    if name=='read':
        w=0
        bend=S(0,.38,t)
        progress=E(.31,1,t)
        yaw+=(-.676+.446*progress)*bend
        tilt+=.085*(1-.82*progress)*bend
        pitch+=.321*bend+.031*sin(pi*progress)
        gx=-.79*S(0,.16,t)+1.06*progress
        gz=-.62*S(.04,.23,t)
        low=.012*bend
        sway=-.009*bend
        lean=.014*bend
        breath=0;tail=-.044*bend
        right=.32*S(0,.25,t)
    if name in ('scratch','scratchLeft'):
        s=-1 if name=='scratch' else 1
        action=scratch.action(f,s)
        tail+=s*.068*b(6,26,action['stop']+6)-.047*b(action['stop'],action['stop']+12,action['stop']+23)
        return {**locals(),**action}
    if name=='listen':
        # Two different sounds. Ear, gaze, head and shoulders arrive in order.
        gx=a((0,0),(6,-.83),(17,-.25),(33,-.38),(39,.84),(55,.13),(70,.24),(84,-.14),(95,0))
        gz=.39*b(5,16,34)+.53*b(38,52,75)
        yaw+=a((0,0),(7,-.024),(18,-.56),(24,-.531),(34,-.49),(40,-.43),(53,.59),(61,.546),(73,.618),(82,.31),(94,-.015),(97,0))
        pitch+=a((0,0),(14,-.11),(28,-.233),(43,-.13),(57,-.194),(73,-.087),(84,.044),(97,0))
        tilt+=-.163*b(8,26,53)+.128*b(45,65,95)
        right=.81*b(1,5,16)+.37*b(39,44,55)
        left=.33*b(9,15,27)+.8*b(31,36,51)+.23*b(68,72,78)
        eye=.86*pulse(f,37,39.5,45)+.91*pulse(f,76,79.6,88)
        sway=.011*stay(46,62,71,96)-.012*b(10,24,45)
        tail+=.125*b(8,21,43)-.106*b(47,55,77)
    if name=='wash':
        # Lick the inside of the left paw, sweep over the brow, return
        # under the cheek to lick again. The head turns into the moving paw.
        wash=stay(8,26,87,106)
        wipe=a((0,0),(32,0),(43,1),(48,.9),(59,0),(69,0),(80,.84),(84,.77),(94,0),(116,0))
        beat=b(23,27,31)+.79*b(29,33,37)+.85*b(56,61,65)+.75*b(63,67,72)+.43*b(88,91,95)
        load=stay(0,20,90,114)
        pitch+=.29*load+.128*beat+.13*wipe
        yaw-=.302*load-.14*wipe
        tilt+=.056*beat+.243*wipe-.052*load
        low=.03*load+.007*beat
        eye=.28*load+.61*stay(19,29,88,103)+.19*wipe+.087*beat
        gx=-.55*b(1,8,25);gz=-.91*stay(4,16,89,108)
        sway=.023*load;bank=.076*load
        right=.19*load+.54*b(46,49,55)+.33*b(82,86,94)
        left=.4*b(93,97,104)
        tail+=.126*b(51,68,93)
    if name=='doze':
        q=a((0,0),(13,.1),(39,.78),(55,.72),(77,1),(94,.95),(105,1),(119,.23),(128,-.057),(138,0))
        low=.055*q;pitch+=.185*q+.062*b(61,78,103)
        tilt+=.125*q-.052*b(99,113,132)
        eye=a((0,0),(15,.56),(23,.39),(39,.998),(91,1),(106,.86),(117,.04),(125,.18),(136,0))
        sway=-.012*q
        gz=-.39*b(3,19,41)+.4*b(104,114,125)
        right=.58*b(92,96,107);left=.33*b(101,106,114)
        tail+=.134*b(95,104,123)
        breath+=.0046*sin(2*pi*(f-43)/60)*stay(32,45,91,108)
    if name=='pat':
        weight=stay(1,18,58,76)
        lean=.029*stay(11,38,48,74)
        pat=a((0,0),(13,0),(25,.68),(34,.82),(40,1),(44,.97),(50,.89),(59,.42),(68,0))
        toe=a((0,0),(13,0),(23,.059),(32,.043),(38,.009),(40,0),(44,0),(50,.027),(55,.031),(67,0))
        tilt-=.139*weight;pitch+=.243*weight+.098*b(26,43,59)
        yaw+=.317*stay(3,22,48,76)
        eye=.73*pulse(f,45,48,54)
        gx=.61*stay(0,6,43,62);gz=-.91*stay(4,11,48,70)
        sway=-.022*weight;bank=-.068*weight
        low=.015*weight+.011*b(31,44,58)
        left=.622*b(3,7,19);right=.32*b(46,51,60)
        tail+=.097*b(21,46,66)
    return locals()
def idle(name,t):
    q=motion(name,t)
    poses=name in ('read','follow')
    step=1/(shots[name]-1)
    older=q if poses else motion(name,t-4.4*step)
    k=q['reach'];z=q['low'];wash=q['wash'];pat=q['pat'];beat=q['beat']
    coat.drive(name,t,q,motion,step)
    rootCat.location=(0,0,0);rootCat.rotation_euler.z=-.102
    spine.location=(q['sway'],-.68*q['lean'],.167+q['breath']-.60*z)
    spine.rotation_euler=(-.308+.76*z+.56*q['lean'],q['bank'],.06+.09*older['yaw'])
    spine.scale=(1.045,1,1)
    R=spine.rotation_euler.to_matrix()
    neck.location=(.048*k+.015*q['yaw']-.033*wash,-.227-.033*wash-.32*q['lean'],.128-.023*abs(k)-.51*z-.026*wash-.37*q['breath'])
    if 'hold' in q:
        neck.location=(.046*q['hold']*q['s']+.015*q['yaw'],-.227-.009*q['hold'],.128-.022*q['hold']-.27*z-.37*q['breath'])
    head=Euler((q['pitch'],q['tilt'],q['yaw']+.102)).to_matrix()
    neck.rotation_euler=(R.transposed()@head).to_euler()
    rig.blink.value=sat(q['eye'])
    attention.pose(q['gx'],q['gz'],rig.blink.value)
    for ob,sz in glints:ob.scale=sz*E(.21,.51,1-q['eye'])
    rig.tail.rotation_euler=(0,0,.17*older['tail'])
    for axis,c in wag:
        c.default_value=float(q['tail'] if axis=='Tip flick' else .31*q['w']+.27*beat)
    for s,hind,b,paw,bones in legs.limbs:
        hip=spine.location+R@V((s*(.079 if hind else .056),b.y,.012))
        pad=V((s*(.083 if hind else .046),.024 if hind else -.177+s*.01,.023))
        lift=max(0,s*k) if hind else 0
        flex=bank=0;turn=s*.073
        if not hind and s==-1 and wash:
            wipe=q['wipe']
            lip=V((-.008-.066*wipe,-.126-.014*wipe,-.078+.101*wipe+.006*beat))
            grip=spine.location+R@neck.location+head@lip
            pad=pad.lerp(grip,wash)
            pad.y-=.073*sin(pi*wash)
            pad.x-=.017*sin(pi*wash)
            flex=(-.84-.29*wipe)*wash;turn+=(.24+.39*wipe)*wash
            bank=.3*wipe
        if not hind and s==1 and name=='pat':
            pad.y-=.114*pat;pad.x+=.046*pat+.015*sin(pi*pat)
            pad.z+=q['toe']
            flex=.23*q['toe']/.059-.13*q['weight']*sin(pi*pat)
            turn+=.161*pat
        knee=hip.lerp(pad,.34);hock=hip.lerp(pad,.74)
        if hind:
            knee.y-=.098;hock.y+=.051
            knee.x+=s*(.065+.064*lift);hock.x+=s*(.017+.092*lift)
            hock.z-=.129*lift
            hock.y-=.12*lift
        else:
            knee.y+=.028;hock.y-=.024
            if s<0:
                hock.z-=.061*wash
                knee.x-=.032*wash
            elif pat:hock.z+=.019*pat
        if hind and q.get('s')==s and 'ready' in q:
            frame=spine.matrix_basis@neck.matrix_basis
            hip,knee,hock,pad,flex,bank,turn=scratch.fold(q,s,pad,hip,frame)
        paw.location=pad;paw.rotation_euler=(flex,bank,turn)
        legs.bend(bones,hip,knee,hock,pad)

def bake_idle(destination=None):
    sc.render.use_border=sc.render.use_crop_to_border=False
    sc.render.resolution_x=1200;sc.render.resolution_y=1000;sc.render.fps=30
    sc.render.filepath='//../render/nocturne/home/'
    f=1
    for name,n in shots.items():
        sc.timeline_markers.new(name,frame=f)
        for i in range(n):
            idle(name,i/(n-1));coat.key(f);attention.key(f)
            for _,c in wag:c.keyframe_insert('default_value',frame=f)
            for ob in [rootCat,spine,neck,rig.tail,*[o for o,_ in glints],*[leg[3] for leg in legs.limbs]]:
                for prop in ('location','rotation_euler','scale'):ob.keyframe_insert(prop,frame=f)
            for b in legs.bones:
                b.keyframe_insert('location',frame=f);b.keyframe_insert('rotation_quaternion',frame=f)
            rig.blink.keyframe_insert('value',frame=f)
            f+=1
    sc.frame_start=1;sc.frame_end=f-1;sc.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(destination or root/'Companion.blend'),compress=True)
