"""A tarsal scratch in the crease behind the ear. All values in metres.
Keep the toe stroke and compression response on separate time curves.
"""
from math import pi, sin, cos
from mathutils import Euler,Vector as V
from phrasing import S,phase,beat,arc,pulse

def action(f,s):
    # Separate flurries. A fast rake down, then a lighter return OUTSIDE the fur.
    # Each tuple is (contact frame, length down, recovery length, pressure).
    strokes=[(21.6,2.86,2.46,.79),(26.92,2.73,2.16,1.0),
             (31.81,3.12,2.63,.91),(37.56,2.85,3.6,.67),(45.5,3.1,3,.63)] if s<0 else [
             (22.7,3.04,2.4,.76),(28.14,2.72,2.25,.92),(33.11,2.68,3.12,.85),
             (41.4,2.73,2.56,1.),(46.69,2.9,2.35,.88),(51.94,3.17,3.2,.71)]
    stop=51.6 if s<0 else 58.31
    def taps(t):
        drag=contact=back=0
        for start,down,up,w in strokes:
            bottom=start+down
            drag+=w*beat(t,start,bottom,bottom+up)
            contact+=w*phase(t,start-.6,start+.81,bottom-.57,bottom+.86)
            back+=w*beat(t,bottom-.14,bottom+up*.54,bottom+up+.26)
        return drag,contact,back
    drag,touch,back=taps(f)
    flex=taps(f-1.08)[0]
    reply=taps(f-1.7)[0]
    hold=phase(f,5,21,stop,stop+19)
    sit=phase(f,.2,15,stop+1,stop+23)
    ready=phase(f,3,16,stop+3,stop+22)
    high=phase(f,8,21.3,stop-.5,stop+16)
    reach=s*high
    brush=phase(f,17,21.8,stop-3.3,stop+1.7)
    settle=beat(f,stop+9,stop+16,stop+22)
    press=brush*(.14+.82*touch)
    # Transfer onto the planted haunch, bow over the breast, turn the
    # muzzle away. The ears, then the head, respond to each paw stroke.
    weight=sit
    sway=-s*.017*sit
    bank=-s*.074*sit
    low=.036*sit+.002*reply+.005*beat(f,1,10,17)
    low-=.003*settle
    yaw=-.064-s*(.177*hold-.032*reply-.048*settle)
    pitch=.042+.13*hold+.062*beat(f,3,13,24)+.022*reply+.033*beat(f,stop-4,stop+5,stop+14)
    tilt=.118+(s*.448-.118)*hold+s*(.038*reply+.059*beat(f,20,31,stop)-.046*settle)
    eye=.972*phase(f,12,20,stop+.6,stop+13)+.035*flex
    gx=-s*.27*phase(f,1,7,12,18)
    gz=-.62*phase(f,3,10,13,20)-.3*beat(f,stop+3,stop+10,stop+18)
    ear=.38*hold+.28*flex+.17*press+.35*beat(f,stop+5,stop+8,stop+14)
    left,right=(.122*ready,ear) if s<0 else (ear,.122*ready)
    return {k:v for k,v in locals().items() if k in (
        'hold','ready','reach','press','drag','touch','back','brush','sway','bank','weight',
        'low','yaw','pitch','tilt','eye','gx','gz','left','right','s','stop')}

def fold(q,s,pad,hip,frame):
    t=q['f'];up=abs(q['reach']);open_=q['ready']
    drag=q['drag'];press=q['press'];back=q['back'];brush=q['brush']
    release=beat(t,q['stop']-2,q['stop']+3,q['stop']+8)
    # The ankle stays tucked near the cheek. The middle pair of toes
    # sweep down the burr of the ear with a slight fore-and-aft arc.
    z=.059-.032*drag-.003*press-.012*release
    x=(.119 if s<0 else .116)+.009*drag-.007*press+.009*back+.007*release
    y=.017+.009*drag+.005*back
    aim=frame@V((s*x,y,z))
    flex=up*(-1.018+.195*drag-.086*back)+.15*sin(pi*up)
    bank=-s*(.236*up+.075*press)
    turn=s*(.073-1.027*up-.14*press-.14*sin(pi*up))
    R=Euler((flex,bank,turn),'XYZ').to_matrix()
    target=aim-R@V((0,-.043,-.005))
    # Three phases instead of translating from the floor to the temple:
    # fold the thigh, swing out low, extend hock and rotate in for contact.
    pad=pad.lerp(target,up)
    pad.x+=s*(.037*open_*(1-up)+.035*sin(pi*up))
    pad.y-=.074*open_*(1-up)+.005*sin(pi*up)
    pad.z+=.018*open_*(1-up)-.009*sin(pi*up)
    pad.z=max(pad.z,.023+max(0,flex)*.037)
    hip=hip.lerp(V((s*.066,.031,.157)),open_)
    knee=hip.lerp(pad,.34)+V((s*.065,-.098,0))
    hock=hip.lerp(pad,.74)+V((s*.017,.051,0))
    # Stifle is high, pointed forward. The lower hock trails the paw.
    knee=knee.lerp(V((s*.135,-.111,.141+.024*up)),open_)
    hock=hock.lerp(V((s*(.159+.012*up),-.08-.082*up,.046+.092*up-.006*drag)),open_)
    return hip,knee,hock,pad,flex,bank,turn
