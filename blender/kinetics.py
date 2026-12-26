"""World-space support and flight plan, mirrored at the rig, in metres.
One foot has one contact point throughout stance, including on the turns.
Time is analytic so a render farm can evaluate any frame independently.
"""
from functools import lru_cache
from math import cos,sin,pi,tau
from phrasing import S,arc,phase,beat
from editions import distance as end,height as ledge,strides as count,idx

def ease(u):
    t=min(1,max(0,u))
    return t*t*(3-2*t)

def cycles(t):
    # Brief acceleration, two changes of tempo, then braking. Distance and
    # stride use the SAME clock. A change of cadence never moves a planted toe.
    u=min(73,max(0,t-76))
    a=(u*u/20 if u<10 else 62-(73-u)**2/24 if u>61 else u-5)/62
    return count*(a-.014*sin(tau*a)+.005*(1-cos(2*tau*a))*(.65-.22*idx))

def inverse(k):
    a,b=76,149
    for i in range(30):
        c=(a+b)/2
        if cycles(c)<k:a=c
        else:b=c
    return (a+b)/2

@lru_cache(None)
def body(t):
    k=cycles(t)
    v=k/count
    running=S(75,90,t)*S(149,135,t)
    # Lead with the shoulders before coming round over a planted hind paw.
    x=arc(t,(51,0),(56,-.012),(65,.089),(75,.035),(82,.029))
    y=arc(t,(51,0),(56,.014),(61,.006),(71,.120),(80,.199))
    yaw=arc(t,(54,0),(58,.137),(64,1.067),(71,2.29),(78,3.065),(83,pi))
    x+=-.064*v+(.024*sin(tau*v*1.21+.4)+.004*sin(k*tau))*running
    y+=(end-.268)*v
    x+=arc(t,(142,0),(150,.009),(157,.041),(165,.035),(169,.035),
           (176,-.008),(180,.086),(183,.174),(187,.396),(191,.602),(196,.758),
           (199,.775),(204,.749),(215,.770),(217,.770),(224,.738),
           (232,.713),(240,.67),(245,.678),(249,.595),(256,.252),
           (262,.087),(268,.039),(281,.025),(294,.029))
    y+=arc(t,(141,0),(149,.051),(154,.078),(162,.069),(220,.069),
           (226,.082),(234,.047),(241,-.027),(245,-.032),
           (249,-.108),(256,-.436),(262,-.74),(267,-.914),
           (275,-1.077),(284,-1.235),(294,-1.327))
    yaw+=arc(t,(140,0),(146,-.19),(154,-1.296),(160,-1.621),(166,-pi/2),
             (220,-pi/2),(225,-1.736),(232,-2.719),(240,-3.773),
             (245,-3.94),(253,-3.977),(261,-3.52),(270,-3.194),(278,-pi+.024),(288,-pi))
    # CoM becomes ballistic off the toes. Smoothly load forelimbs and
    # haunches when support is regained. The two paws land separately.
    z=0
    peak=ledge+.09
    if 176<t<=180:
        z=.092*((t-176)/4)**2
    elif 180<t<=192:
        z=peak-(peak-.092)*((t-189.2)/9.2)**2
    elif 192<t<=245:
        h=.09-(peak-.092)*(2.8/9.2)**2
        z=ledge+arc(t,(191,h+.026),(192,h),(194,.005),(196,-.012),(200,.004),(205,0))
    elif 245<t<249:
        z=ledge+.058*((t-245)/4)**2
    elif 249<=t<=262:
        z=ledge+.091-(ledge+.018)*((t-251.5)/10.5)**2
    elif 262<t:
        z=arc(t,(261,.159),(262,.073),(263,.012),(265,-.016),(269,.003),(273,0))
    return x,y,z,yaw,k,running

def feet(s,hind):
    # Each contact is (touch, release, sample_time). At rest the feet
    # do not chase the centre of mass. Paw angle is fixed on the floor too.
    j=int(hind)*2+int(s>0)
    contacts=[
        [(51,59,51),(64,66,65),(70.5,73,71.5)],
        [(51,55,51),(60,63,61),(68,71,69),(75,77,76)],
        [(51,57,51),(62,65,63),(70,73,72),(78,81,80)],
        [(51,60,51),(65,68,66),(73,76,74),(80,82,81)]
    ][j]
    centre=(.616 if hind else .125)+(.082 if hind else .079)*s
    for n in range(count):
        c=centre+n
        a=inverse(c-.171);b=inverse(c+.171)
        if not hind and s>0 and n==0:a=max(a,80.4)
        if a-contacts[-1][1]<2.9:
            if b-contacts[-1][1]<1:continue
            # Lengthen the first stepping contact where the walk becomes a canter.
            left=contacts.pop()[0]
            contacts.append((left,b,(left+b)/2))
        else:contacts.append((a,b,inverse(c)))
    turns=[
        [(144,148,146),(154,157,155.5),(162,175,166)],
        [(143,146,145),(151,154,152),(159,176,165)],
        [(146,148,147),(153,156,155),(161,180,166)],
        [(150,153,151),(158,180.4,165)]
    ][j]
    for a,b,c in turns:
        if a-contacts[-1][1]<3:continue
        contacts.append((a,b,c))
    contacts+=[
        [(192,199,195),(204,222,213),(227,229,228),(234,237,236),(242,244,243)],
        [(193,224,213),(229,232,230),(237,239,238),(243,245,244)],
        [(196,226,211),(231,233,232),(238,241,239),(245,249,246)],
        [(197,223,210),(228,231,229),(236,238,237),(243,249.45,245)]
    ][j]
    contacts+=[
        [(262,267,264.5),(273,281,277),(288,420,296)],
        [(263.75,274,268),(280,288,284),(294,420,296)],
        [(268,278,273),(284,420,294)],
        [(266,270,268),(276,285,280),(291,420,296)]
    ][j]
    anchors=[]
    for a,b,t in contacts:
        x,y,z,heading,_,_=body(t)
        floor=ledge if 190<=a<252 else 0
        u=s*(.074 if hind else .059)
        v=.16 if hind else -.151
        if t==51:
            u+=s*(.035 if hind else -.007)
            v-=.125 if hind else .012
        if t in (195,213) and not hind:v+=.012 if s<0 else -.008
        if 262<=a<280:
            v+=.011 if hind else -.013
        if a>=284:v+=(.014 if hind else -.012)*s
        anchors.append((a,b,x+cos(heading)*u-sin(heading)*v,y+sin(heading)*u+cos(heading)*v,floor,heading))
    return anchors

plan={(s,h):feet(s,h) for s in (-1,1) for h in (False,True)}

def pad(t,s,hind):
    x,y,z,yaw,k,run=body(t)
    track=plan[s,hind]
    i=0
    while i+1<len(track) and t>=track[i+1][0]:i+=1
    a,b,X,Y,floor,A=track[i]
    lift=flex=flare=0
    if t>b:
        c,_,tx,ty,land,B=track[i+1]
        u=(t-b)/(c-b)
        v=ease(u)
        bell=sin(pi*u)**1.64
        X+=(tx-X)*v
        Y+=(ty-Y)*v
        A+=(B-A)*v
        flare=s*(.013-.006*run)*bell
        height=(.038+.033*run) if t<170 else .037
        if 260<t:height=.039
        lift=height*bell*(1+.16*cos(pi*u))
        flex=(.29+.22*run)*(sin(tau*u)*.75+.36*bell)*sin(pi*u)**.52
        if land!=floor:
            # Resolve flight in chest space, leaving and meeting the world
            # anchors with zero velocity. Hind paws trail, then tuck forward.
            up=land>floor
            bx=s*(.074 if hind else .059)
            if hind:
                reach=arc(u,(0,.055),(.21,.097),(.57,-.026),(.78,-.055),(1,0))
                high=arc(u,(0,-.062),(.20,-.057),(.48,.082),(.73,.112),(1,0))
                flex=.74*beat(u,0,.26,.7)-.24*beat(u,.45,.75,1)
            else:
                reach=arc(u,(0,0),(.24,-.014 if up else -.038),(.40,-.014 if up else -.079),(.57,-.117),(.81,-.087),(1,0))
                high=arc(u,(0,0),(.32,.121 if up else .040),(.61,.103 if up else -.014),
                         (.85,.004 if up else -.052),(1,-.030))
                flex=.51*beat(u,0,.23,.53)-.33*beat(u,.34,.69,1)
            by=(.16 if hind else -.151)+reach
            mix=ease(u/(.138 if hind else .21))*ease((1-u)/(.242 if hind or up else .17))
            X+=(x+bx*cos(yaw)-by*sin(yaw)-X)*mix
            Y+=(y+by*cos(yaw)+bx*sin(yaw)-Y)*mix
            lift=floor*(1-v)+land*v+(.052 if hind else .082)*bell
            lift+=(z+high-lift)*mix
            # Clear the lip of the shelf on both trajectories, including
            # the toes projecting forward from the carpal joint.
            edge=X+.05*max(sin(yaw),0)
            lift=max(0,lift,ease((edge-.305)/.082)*(ledge+.016*bell))
            floor=0
    u=cos(yaw)*(X-x)+sin(yaw)*(Y-y)
    v=cos(yaw)*(Y-y)-sin(yaw)*(X-x)
    return u+flare,v,.023+floor+lift-z+max(0,flex)*.032,flex,A-yaw+.06*s
