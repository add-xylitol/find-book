import sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import counter as C,portrait as P
from counter import *
out=root.parent/'render'/'longhair'
out.mkdir(parents=True, exist_ok=True)
for ob in list(cat.children_recursive)+[cat]:bpy.data.objects.remove(ob,do_unlink=True)
rig=P.make({'Cat':sc.collection})
rig.blink.value=0

rootCat=rig.root;rootCat.scale=(5.63,)*3
neck=rig.neck;spine=rig.spine
for l in bpy.data.lights:l.energy*=.68
lamp((.58,-4,2.8),78,1.6,(.97,.98,1))
lamp((-1,-4,2.9),32,.32,(1,.96,.84))
sc.cycles.use_animated_seed=False
glints=[(o,o.scale.copy()) for o in sc.objects if o.name.startswith('Daylight')]
# A four-beat walk. Each paw stays planted while the shoulder advances,
# then clears the counter with the elbow trailing the toes.
def sat(x):return max(0,min(1,x))
def E(a,b,x):
    f=sat((x-a)/(b-a));return f*f*(3-2*f)
def bump(a,b,c,t):return E(a,b,t)*(1-E(b,c,t))
def key(t,*pairs):
    for (a,x),(b,y) in zip(pairs,pairs[1:]):
        if t<=b:return x+(y-x)*E(a,b,t)
    return pairs[-1][1]
def act(clip,t):
    restore=clip in ('win','miss')
    low=breath=sway=reach=air=curl=roll=toe=stretch=turn=0
    tailAngle=.056;eye=1;stride=None;x=-.91
    yaw=1.04;look=.018;pitch=-.061;tilt=.135
    w=sin(2*pi*t)
    if clip in ('nap','wake','watch'):
        u=0 if clip=='nap' else 1 if clip=='watch' else E(.19,1,t)
        breath=.0027*w if clip!='wake' else 0
        yaw=.32+.72*u
        pitch=-.042-.019*u
        tilt=.138-.003*u
        low=.06*(1-u)
        curl=1-u
        tailAngle=-.98+1.036*u+.048*w
        if clip=='nap':
            eye=1-.95*bump(.25,.36,.51,t)
            tilt+=.018*w
            look+=.048*sin(4*pi*t)
        if clip=='wake':
            pitch-=.147*bump(.04,.39,.86,t)
            look+=.38*bump(.04,.48,.94,t)
            tilt-=.116*bump(.01,.33,.9,t)
            stretch=.023*bump(.24,.59,1,t)
        if clip=='watch':
            look+=.24*w;tilt-=.12*w
            pitch+=.085*(1-cos(2*pi*t))
            eye=1-.984*bump(.41,.47,.54,t)
    if clip=='find':
        u=E(.0,1,t); stride=.26*t+.74*u
        x+=1.05*stride
        yaw+=.40*E(.15,1,t)
        look+=1.18*E(.0,.55,t)
        pitch+=.185*bump(.08,.56,1,t)
        tilt*=1-E(.06,.58,t)
        tailAngle+=.11*w-.27*u
        sway=.009*sin(2*pi*stride)
        breath=.006*sin(4*pi*stride)
        roll=.037*sin(4*pi*stride)
    if clip=='sniff':
        x=.14;yaw=1.44;look=1.198-.62*bump(.32,.62,.97,t)
        pitch=-.061+.365*bump(0,.18,.51,t)-.22*bump(.40,.7,.99,t)
        tilt=.145*bump(.37,.63,.95,t);stretch=.020*bump(.02,.21,.6,t)
        low=.026*bump(0,.2,.61,t);tailAngle=-.214+.174*w
    if clip=='jump':
        # Anticipate, drive with the hindquarters, swat, absorb landing.
        crouch=bump(0,.166,.335,t)
        land=bump(.641,.79,1,t)
        reach=key(t,(0,0),(.166,0),(.338,.73),(.425,1),(.532,.89),(.68,.23),(.73,0))
        flight=sat((t-.236)/.481)
        air=4*.309*flight*(1-flight)
        x=.14+key(t,(0,0),(.16,-.092),(.428,.196),(.758,-.26),(1,-.26))
        yaw=1.44-.35*E(.71,1,t)
        look=1.198-.13*bump(.11,.39,.7,t)-1.175*E(.75,1,t)
        pitch=-.061-.145*bump(.1,.3,.51,t)+.26*bump(.45,.715,.91,t)
        tilt=.14*E(.75,1,t);low=.046*crouch+.044*land
        roll=-.31*reach+.09*land
        tailAngle=-.214-.29*bump(.09,.43,.7,t)+.24*bump(.48,.8,1,t)+.22*t
        toe=sin(pi*flight)
        eye=1-.92*bump(.683,.752,.83,t)
    if clip=='win':
        yaw=1.09;x=-.12;look=.023+.35*bump(.07,.24,.55,t);tilt=.14+.052*w
        pitch=-.061+.16*bump(0,.26,.53,t);eye=1-.984*bump(.53,.61,.72,t)
        breath=.003*w;tailAngle=.006+.09*w
    if clip=='miss':
        x=.14;yaw=1.44;look=1.198-1.24*E(.08,.9,t)
        pitch=-.061+.082*E(.32,1,t);tilt=-.19*E(.43,1,t)
        tailAngle=-.214-.28*E(.1,1,t)
    drop(1 if clip=='win' else (sat((t-.411)/.305)**1.69-.043*bump(.716,.769,.826,t)) if clip=='jump' else 0)
    rootCat.location=(x,.075,air);rootCat.rotation_euler.z=yaw
    spine.location=(sway,0,.205-low+breath+.009*reach)
    spine.rotation_euler=(roll,sway*3,0)
    neck.location=(0,-.185-stretch,.126-.016*curl+.004*reach)
    neck.rotation_euler=(pitch-roll*.69,tilt,look-yaw)
    rig.blink.value=1-eye
    for ob,sz in glints:ob.scale=sz*E(.52,.8,eye)
    rig.tail.rotation_euler=(tailAngle,.04*w,-.175-.94*curl+.099*w)
    for leg,paw,side,hind,b,lower in rig.legs:
        # Plant, transfer, swing and cushion. Local offsets account for body movement.
        advance=lift=flex=0
        if stride is not None:
            j={(1,True):0,(1,False):.21,(-1,True):.423,(-1,False):.637}[side,hind]
            f=sat((stride-j)/.363)
            advance=.1865*(stride-E(.02,.98,f))
            lift=.049*sin(pi*f)**1.6
            flex=.54*sin(2*pi*f)
        if hind:advance+=.054*toe;lift+=.02*toe
        else:
            advance-=reach*(.167 if side==-1 else .083)
            lift+=reach*(.248 if side==-1 else .115)
            flex-=.24*reach
        pos=b.copy();pos.z=spine.location.z+(.154 if hind else -.154)*sin(roll)
        pos.x+=sway
        pad=V((b.x*(1-.19*curl),b.y+advance-(.028*curl if not hind else 0),.026+lift))
        # Foot contacts in world space through the turn and first step.
        if clip in ("wake","find"):
            from mathutils import Matrix
            def W(a):return Matrix.Rotation(a,3,'Z')
            if clip=="wake":
                k=int(hind)*2+int(side>0)
                start=[.21,.53,.37,.68][k]
                f=sat((t-start)/.31)
                p0=W(.32)@V((b.x*.81,b.y-(0 if hind else .028),0))
                p1=W(1.04)@V((b.x,b.y,0))
                contact=W(-yaw)@p0.lerp(p1,E(0,1,f))
                pad.x,pad.y=contact.x,contact.y
                pad.z+=.031*sin(pi*f)**2
            else:
                p0=W(1.04)@V((b.x,b.y,0))
                p1=W(1.44)@V((b.x,b.y,0))+V((1.05/5.63,0,0))
                contact=W(-yaw)@(p0.lerp(p1,E(.02,.98,f))-V((1.05*stride/5.63,0,0)))
                pad.x,pad.y=contact.x,contact.y
        knee=pos.lerp(pad,.50)
        knee.y+=(-1 if hind else 1)*(.032+.45*low+.41*lift)*(1-.91*reach)
        knee.z+=.015*reach
        for seg,base,end,length in [(leg,pos,knee,.173),(lower,knee,pad,.097)]:
            vec=end-base
            seg.location=base
            seg.rotation_euler=vec.to_track_quat('-Z','Y').to_euler()
            seg.scale.z=vec.length/length
        paw.location=pad;paw.rotation_euler.x=flex
def render(phase,t,name,unit=140,crop=True):
    act(phase,t)
    sc.render.resolution_x=unit*8;sc.render.resolution_y=int(unit*6.25)
    sc.render.use_border=crop;sc.render.use_crop_to_border=crop
    sc.render.border_min_y=.36
    sc.render.filepath=str(out/(name+'.png'))
    bpy.ops.render.render(write_still=True)
if __name__=='__main__':
    for a,t in [('nap',0),('watch',0),('find',.55),('sniff',.2),('jump',.411),('jump',.68),('win',.61)]:render(a,t,a+str(round(100*t)),112)
