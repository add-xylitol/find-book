"""A tracking shot for FindAll. Angles are measured from camera-facing -Y."""
from pathlib import Path
import sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from aisle import *
from mathutils import Euler
from groom_motion import LivingCoat,add_fields,Attention
from phrasing import S,arc,beat,phase,pulse
import kinetics
attention=Attention(rig)
coat=LivingCoat(rig)
# Shoulder blades slide under the coat. The same basis deforms the coat
# and the skin, including the plume. Offsets are in body coordinates.
bodyKeys=[]
def flexors(obj,plume):
    vs=obj.data.position_data if obj.type=='CURVES' else obj.data.vertices
    v=np.empty((len(vs),3),'f')
    vs.foreach_get('vector' if obj.type=='CURVES' else 'co',v.ravel())
    x,y,z=v.T
    if plume:
        u=np.clip(np.linalg.norm(v,axis=1)/.388,0,1)
        m=u*u
        vec={'Tip sway':np.c_[.094*m,.022*m,.005*m],
             'Tip bend':np.c_[.029*m*np.sin(pi*u),-.033*m,.046*m]}
    else:
        lumbar=np.exp(-((y-.015)/.123)**2)
        shoulder=np.exp(-((y+.135)/.096)**2)
        high=P.smooth(-.052,.096,z)
        # Offset the axial curve and rotate each section around its own centre.
        # The transverse term keeps the outside shoulder longer in a bend.
        vec={'Spine arc':np.c_[.75*y*y-.007,-1.5*x*y,0*x],
             'Stretch':np.c_[-.085*x*lumbar,.083*y,-.023*lumbar*(.45+.55*high)],
             'Shoulder':np.c_[.002*shoulder,.018*np.sign(x)*shoulder,.014*shoulder*high*np.sign(x)],
             'Haunch':np.c_[.009*lumbar,.012*x,.021*high*np.exp(-((y-.146)/.069)**2)]}
    bodyKeys.extend(add_fields(obj,vec))
for obj in [rig.tail, next(o for o in spine.children if o.name.startswith('Bib'))]:
    for patch in [obj,*obj.children]:flexors(patch,obj==rig.tail)

side=gallery.side
bounds=gallery.strides
delta=landing-.419
def Z(a):return Matrix.Rotation(a,3,'Z')
def pose(frame):
    # Branches meet in the same held poses. Always evaluate from absolute time.
    waiting=frame>=378
    f=299 if waiting else 169 if frame>=300 else frame
    x,y,up,yaw,stride,run=kinetics.body(f)
    wave=2*pi*stride
    def hit(a,b,c):return beat(f,a,b,c)
    def curve(*keys):return arc(f,*keys)
    sit=1-S(54,68,f)
    stand=hit(53,57,63)
    walk=phase(f,262,268,285,296)
    step=curve((261,-.15),(265,.33),(272,.76),(280,1.25),(287,1.70),(296,2))*2*pi
    brake=hit(140,150,160)
    push=hit(168,175.5,180)
    launch=hit(239,245,250)
    catch=hit(192,196,202)+hit(262,265,270)
    lean=curve((201,0),(207,.29),(211,.79),(215,1),(217,1),(222,.36),(228,0))
    # Left and right drives are not simultaneous. The head stays level while
    # the shoulder girdle floats under it. Lower the hips in advance of lift.
    compress=.045*sit+.019*stand-.009*hit(59,65,70)+.006*hit(67,70,75)
    compress+=run*(.003-.014*cos(2*wave-.06)+.006*sin(wave-.4))
    compress+=.022*brake-.009*hit(152,158,164)+.065*push+.035*launch+.031*catch+.061*lean
    compress+=.009*hit(228,233,237)-.004*hit(234,238,243)+.006*walk*sin(2*step-.28)
    compress+=.004*hit(286,292,297)-.003*hit(292,296,299)
    sway=curve((51,0),(57,-.015),(62,.014),(67,-.011),(72,.014),(78,0),
               (140,0),(148,.01),(153,-.013),(160,.005),(167,0),(176,-.007),(181,0),
               (191,0),(194,-.009),(200,.008),(205,0),(221,0),(226,.01),(232,-.015),
               (238,.008),(243,-.006),(250,0),(260,0),(264,-.01),(268,0))
    sway+=.007*run*sin(wave-.1)+.011*walk*sin(step+.5)
    roll=-.275*sit+.073*hit(56,62,69)-.032*hit(63,69,77)
    roll+=.094*run*sin(wave+.32)+.074*brake-.053*hit(150,158,166)
    roll+=curve((169,0),(174,.054),(180,-.57),(183,-.41),(190,.059),
                (194,.161),(199,-.045),(204,0),(222,0),(231,-.045),(239,.017),
                (244,.076),(249,-.199),(253,-.015),(259,.343),(262,.29),(265,.078),
                (268,-.071),(273,0))
    roll+=.022*walk*cos(step*2-.18)
    bank=.078*hit(54,64,74)-.061*brake-.076*hit(222,233,243)+.024*walk*sin(step)
    length=.185-.048*sit+.009*stand+.016*run*cos(wave-.39)
    length+=.023*lean-.019*push+.018*hit(178,184,192)-.013*catch-.011*launch+.008*walk*cos(2*step)
    # In a turn the gaze changes first. Let the neck unwind as the trunk catches up.
    neckYaw=curve((51,0),(54,.127),(59,.875),(64,.642),(73,.167),(79,-.079),(85,0),
                  (132,0),(139,-.129),(145,-.69),(152,-.32),(159,.066),(165,0),
                  (217,0),(222,-.24),(229,-.732),(236,-.356),(244,-.062),
                  (251,.109),(258,.271),(266,.151),(274,-.047),(283,.028),(291,-.041),(299,-.011))
    neckYaw-=.066*run*cos(stride*1.49)
    nod=curve((51,0),(56,.138),(60,-.125),(67,.037),(76,.083),(85,0),
              (136,0),(143,-.125),(151,-.37),(158,-.502),(163,-.379),(168,-.454),
              (173,-.268),(178,-.481),(184,-.217),(191,.105),(196,.187),(201,.031),
              (206,.06),(217,.06),(224,-.144),(230,-.178),(236,-.141),(244,-.068),
              (248,-.196),(255,.006),(261,.077),(265,-.107),(269,-.171),(274,-.096),
              (283,-.166),(290,-.084),(296,-.137),(299,-.123))
    nod+=.464*lean-.029*run*cos(wave+.41)+.018*walk*sin(2*step+.69)
    tilt=curve((51,.17),(57,.068),(63,-.126),(71,-.036),(80,.027),(88,0),
               (138,0),(152,-.112),(158,-.153),(166,-.028),(174,.037),(183,-.016),
               (193,.071),(204,-.037),(215,.032*sin(.33*215)+.064+.06*cos(215*.13)),
               (222,.067),(231,-.137),(242,-.058),(252,.028),(261,.09),(266,-.039),
               (274,.014),(285,.071),(290,.049),(297,.126),(299,.117))
    tilt+=.013*walk*cos(step)
    gaze=curve((51,0),(54,.93),(62,.51),(70,0),(132,0),(137,-.77),(145,-.64),
               (155,.1),(162,0),(185,0),(201,.14),(210,.42),(217,.27),(222,-.85),
               (237,-.21),(243,0),(252,.72),(262,.42),(272,.026),(281,-.23),(287,.073),(296,0))
    gazeZ=curve((51,0),(56,.37),(62,0),(134,0),(140,.71),(154,.23),(162,.03),(166,.38),
                (174,.92),(183,.3),(192,-.37),(203,-.71),(216,-.25),(225,-.14),(234,-.78),
                (247,-.57),(257,-.18),(265,.78),(276,.04),(285,.16),(292,.034),(299,.29))
    blink=max(pulse(f,53,55,59,.3),.49*pulse(f,148,150,154),.76*pulse(f,191,194,198),
              .89*pulse(f,211,214,221,.9),.48*pulse(f,246,248,251),.91*pulse(f,261,264,269),
              .31*pulse(f,286,287.5,291))
    # Counterbalance drives at the tail base. The plume key follows later.
    tail=curve((51,-1.02),(58,-1.01),(69,-.44),(78,-.49),(92,-.583),(131,-.486),
               (143,-.625),(155,-.139),(163,-.225),(171,-.319),(180,-.81),(187,-.885),
               (195,-.212),(202,-.097),(215,-.426),(222,-.297),(234,-.159),(247,-.53),
               (255,-.277),(263,-.064),(270,-.381),(282,-.205),(296,-.37),(299,-.352))
    tail+=run*(.097*cos(wave-1)+.069*sin(stride*2.03))-.066*walk*cos(step-.63)
    fan=curve((51,-.86),(58,-.89),(68,.65),(75,.584),(86,.069),(133,.059),
              (146,-.5),(159,.224),(170,.044),(184,-.104),(194,.131),
              (208,.014),(219,-.055),(234,-.564),(243,.087),(255,.29),
              (267,.024),(276,.28),(288,.504),(299,.314))
    fan+=.206*run*sin(2.4*stride)+.106*walk*sin(step-.63)
    earA=.79*hit(51,54,63)+.59*hit(146,151,159)+.66*hit(173,181,191)+.57*hit(214,221,226)+.75*hit(245,252,264)+.74*hit(275,278,285)
    earB=.62*hit(57,61,69)+.61*hit(134,143,151)+.49*hit(177,184,190)+.52*hit(192,195,202)+.72*hit(240,249,261)+.27*hit(288,291,298)
    extra=lift=tip=0
    if 300<=frame<348:
        # A sniff, a glance up the row, a shorter sniff. The loop closes at rest.
        w=frame-300
        scan=phase(w,3,15,21,36)
        gaze-=.71*phase(w,0,4,16,24)
        gazeZ+=.5*beat(w,19,23,33)
        nod+=.082*beat(w,0,7,14)-.059*beat(w,17,24,33)+.044*beat(w,34,38,46)
        neckYaw-=.39*scan
        tilt+=.116*beat(w,4,17,34)
        length+=.009*beat(w,2,8,17)+.005*beat(w,35,40,47)
        blink=.92*pulse(w,24,26,32,.5)
        earB+=.83*beat(w,1,4,12)
        earA+=.5*beat(w,28,31,42)
        fan-=.19*beat(w,9,27,47)
        tip=.39*beat(w,15,34,47)
        compress+=.004*beat(w,0,16,30)-.0026*beat(w,28,36,47)
        extra=.33*beat(w,5,12,19)-.21*beat(w,23,30,38)
    if 348<=frame<378:
        w=frame-348
        gaze-=.97*phase(w,0,4,11,28)
        gazeZ-=.12*beat(w,0,4,10)
        neckYaw+=arc(w,(0,0),(5,-.15),(16,-1.34),(21,-1.43),(29,-1.365))
        nod+=arc(w,(0,0),(6,.063),(14,.549),(23,.421),(29,.459))
        tilt+=.066*S(3,15,w)+.196*S(16,28,w)
        bank-=.102*S(11,24,w)
        sway-=.017*S(9,23,w)
        length-=.034*S(9,24,w)
        tail-=.237*S(7,26,w)
        earB+=.63*beat(w,0,4,11)
        earA+=.38*beat(w,15,18,26)
        blink=.98*pulse(w,5,7,12,.4)
        extra=.57*beat(w,4,12,19)-.22*beat(w,16,20,28)
        tip=.35*beat(w,9,19,29)
    if waiting:
        w=frame-378
        inhale=beat(w,0,9,24)-.72*beat(w,20,27,35)
        eye=phase(w,2,5,10,21)
        gaze-=.34*eye
        gazeZ+=.16*beat(w,4,12,23)
        tilt+=.076*beat(w,6,16,34)
        nod+=.044*beat(w,7,14,23)-.019*beat(w,17,23,34)
        neckYaw-=.061*phase(w,4,9,13,25)
        compress-=.0037*inhale
        blink=.993*pulse(w,10,12,19,1.5)
        fan+=.088*beat(w,1,18,35)
        earA+=.67*beat(w,2,5,11)
        earB+=.54*beat(w,18,21,29)
        extra=.113*beat(w,5,10,18)-.08*beat(w,16,22,28)
        lift=.13*inhale
        tip=.26*beat(w,8,22,35)
    # The camera follows the route with a slower horizon and no step bob.
    cam.location=(0,-1.52-.32*E(53,88,f),.394+.152*E(53,88,f))
    cam.data.lens=46
    book.location=(1.123,end,landing)
    book.rotation_euler=(0,0,pi/2)
    rail=y if f<169 else end
    cam.location.x=-(.12+.098*gallery.idx)*bump(81,112,154,f)
    cam.location.y+=rail-.324*bump(80,111,155,f)
    cam.location.z+=.108*bump(80,105,149,f)
    target=V((.38*E(120,168,f),rail+.33*bump(80,117,146,f),.229+.186*E(129,168,f)))
    cam.location.z+=.2*E(138,173,f)
    cam.location.y-=.5*E(133,168,f)
    cam.location.x-=.392*E(125,169,f)
    target.x+=.32*E(175,202,f)
    target.z+=.21*E(170,192,f)+.079*bump(175,186,198,f)
    cam.location.y+=.86*E(174,213,f)
    cam.location.z+=.086*E(172,198,f)
    cam.location.x+=1.005*E(174,212,f)
    target.x+=.071*bump(202,216,242,f)-.35*E(233,255,f)
    cam.location.x-=.734*E(216,252,f)
    cam.location.y-=.98*E(226,255,f)
    target.z-=.247*E(232,253,f)
    target.z-=.177*E(250,270,f)
    target.x-=.35*E(242,267,f)
    # Ease back in advance of the landing. Let the cat close the distance
    # by walking, instead of pushing the camera towards a stationary cat.
    dolly_y=curve((237,0),(245,-.044),(253,-.358),(259,-.58),(268,-.705),(284,-.748),(294,-.75))
    cam.location.y+=dolly_y
    target.y+=curve((237,0),(245,-.034),(254,-.364),(263,-.856),(276,-1.116),(294,-1.396))
    cam.location.z-=.344*E(244,278,f)
    target.z+=.073*bump(244,252,264,f)
    cam.location.x+=.121*E(253,281,f)
    # Change viewing distance and elevation with the bay.
    approach=E(139,186,f)*E(266,246,f)
    target.z+=delta*approach
    cam.location.z+=delta*approach+(.038*gallery.idx-.054)*bump(83,120,162,f)
    cam.location.y-=.087*bump(172,208,235,f)
    # Lower to paw level during acceleration, arc towards the open bay, then
    # hold the focus at the mouth while the book is clamped. No lens zoom.
    dolly=bump(76,116,156,f)
    cam.location.z-=.167*dolly
    cam.location.x-=.297*dolly
    cam.location.y+=.117*dolly
    target.z-=.013*dolly
    cam.location.y-=.093*bump(186,213,237,f)
    cam.location.x+=.043*bump(186,212,233,f)
    target.x+=.052*bump(187,216,238,f)
    # Leave room for the planted back toes at the lowest crouch, even
    # when the taller shelves raise the take-off point in the frame.
    target.z-=max(0,delta+.036)*E(142,173,f)*E(191,179,f)
    target.z-=.069*E(169,178,f)*E(188,178,f)
    if gallery.route=='iris':
        # Dip under the brass sconce on the tall shelf. The lamp remains
        # fixed in the set and continues to illuminate the near ear.
        pass_lamp=E(185,207,f)*E(242,220,f)
        cam.location.z-=.258*pass_lamp
        cam.location.x-=.149*pass_lamp
    # Track the head as it rounds the near corner of a phone's portrait gate.
    target.x+=.144*bump(53,65,82,f)-.055*bump(197,217,237,f)
    target.z-=.034*bump(172,180,188,f)
    target.z+=.098*bump(238,252,264,f)
    target.x*=side;cam.location.x*=side
    rootCat.location=(side*x,y,up);rootCat.rotation_euler.z=side*yaw
    bend=.72*hit(53,63,76)-.64*hit(136,149,161)-.8*hit(217,230,244)+.37*hit(252,261,274)
    bend+=.144*run*sin(wave-.72)+.196*walk*sin(step-.49)
    if 348<=frame<378:bend-=.64*S(6,21,w)
    spine.scale.x=1+.19*sit
    spine.location=(side*sway,0,.205-compress)
    spine.rotation_euler=(roll,side*bank,0)
    R=spine.rotation_euler.to_matrix()
    glance=phase(f,185,208,216,239)
    neckYaw-=.478*glance
    nc=V((side*.0346*glance,-length-.0086*glance,.126-.02675*lean))
    nc=nc.lerp(V((0,-.235,.118)),sit)
    nc.x+=side*.023*bend
    nc.z+=.013*sit
    neck.location=nc
    headR=Euler((nod+.067*sit,side*tilt,side*neckYaw),'XYZ').to_matrix()
    neck.rotation_euler=(R.transposed()@headR).to_euler()
    rig.blink.value=sat(blink)
    attention.pose(side*gaze,gazeZ,blink)
    for ob,sz in glints:ob.scale=sz*E(.22,.49,1-blink)
    rig.tail.location.x=side*.023*bend
    rig.tail.rotation_euler=(tail-roll,.043*sin(.14*f),side*(fan-.27*bend))
    # Different inertia for the undercoat, guard hairs, tail tip and whiskers.
    drag=side*(extra-.68*hit(53,59,68)+.31*hit(62,69,80)+.63*hit(135,146,155)
               -.31*hit(151,157,166)+.26*hit(186,196,206)+.76*hit(216,231,241)
               -.38*hit(235,244,253)-.36*hit(254,265,273)+.17*walk*sin(step-.38)+run*.18*sin(wave))
    heave=lift+.47*run*sin(2*wave-.41)-.69*hit(174,181,187)+.79*hit(190,196,201)
    heave+=.5*hit(202,211,216)-.48*hit(218,226,232)+.74*hit(258,265,270)-.29*hit(266,271,279)+.14*walk*sin(2*step-1.1)
    flex={'Spine arc':side*bend,'Tip sway':side*(tip+.52*run*sin(2.4*stride-1.5)-.82*hit(54,69,82)+.61*hit(144,159,169)
                    -.74*hit(221,238,251)+.41*hit(245,254,268)+.44*walk*sin(step-.95)+.14*sin(.08*f)),
          'Tip bend':run*.67*cos(wave-1.31)+.69*hit(193,205,219)-.77*hit(246,256,266)+.41*hit(263,270,283),
          'Stretch':run*.91*cos(wave-.4)+.74*hit(177,184,195)+.7*hit(248,256,266)-.43*catch,
          'Shoulder':side*(.78*run*sin(wave+1.07)+.45*sin(.94*f)*hit(56,70,80)+.72*walk*sin(step+.35)-.41*hit(225,232,239)),
          'Haunch':-.71*run*cos(wave)+.6*push+.36*launch-.48*catch+.23*walk*cos(2*step)}
    for control,socket in bodyKeys:socket.default_value=float(flex[control])
    coat.pose(drag,heave,drag*.84-.18*side*run,earA,earB,.41*run*sin(wave-.67)+.31*heave)

    for s,hind,base,paw,bones in legs.limbs:
        s*=side
        b=base.copy();b.z=.002;b.x*=side
        u,v,h,flex,turn=kinetics.pad(f,s,hind)
        pad=V((u,v,h))
        # The scapula slides with the leading paw, the pelvis gives less.
        b.y+=max(-.045,min(.045,(v-b.y)*(.20 if hind else .31)))*(1-sit)
        b.x+=bend*(.75*b.y*b.y-.007)
        b.x+=max(-.017,min(.017,(u-b.x)*.3))
        hip=V((sway,0,.205-compress))+Euler((roll,bank,0)).to_matrix()@b
        if hind:hip.x-=s*.026
        # During flight only, softly limit the ankle's radius. Loaded feet
        # are never affected. The leg unfolds before full extension.
        radius=(pad-hip).length
        free=(180.5<=f<192 or 249.5<=f<262)
        if free and radius>.237:
            limit=.237+.019*math.tanh((radius-.237)/.019)
            pad=hip.lerp(pad,limit/radius)
        knee=hip.lerp(pad,.37);hock=hip.lerp(pad,.74)
        fold=max(0,.211-(pad-hip).length)
        if hind:
            knee.y-=.071+fold*.59
            hock.y+=.064+fold*.57
            knee.x+=s*(.005+.19*fold)
            hock.x+=s*.009
        else:
            knee.y+=.048+fold*.57
            hock.y-=.015+.011*max(0,flex)
            knee.x+=s*.11*fold
        hip.x*=side;knee.x*=side;hock.x*=side;pad.x*=side
        paw.location=pad;paw.rotation_euler=(flex,0,side*turn)
        release=(196.5 if hind else 192.5)+.5*s
        ground=(267-s if hind else 262.875+.875*s)
        impact=hit(release,release+1.7,release+5)+hit(ground,ground+1.8,ground+5.5)
        paw.scale=(1+.046*impact,1+.032*impact,1-.078*impact)
        legs.bend(bones,hip,knee,hock,pad)
    # Keep the jaw contact exact. A suspended book lags the body as weight
    # transfers, then swings through vertical and settles after every impulse.
    lip=V((side*.001,-.112,-.042))
    mouth=rootCat.location+Z(side*yaw)@(spine.location+R@nc+headR@lip)
    h=.251*.625
    if f<215:
        book.location=(side*1.02789,end-.00257,landing);book.rotation_euler.z=side*pi/2
    else:
        def swing(t0,w,decay):
            t=max(0,f-t0)
            return sin(t*w)*math.exp(-t*decay)*S(299,293,f)
        pitch=.167*swing(218,.35,.071)-.144*swing(229,.36,.077)+.231*swing(246,.316,.05)
        pitch+=.264*swing(261,.403,.097)+.041*walk*sin(2*step-.7)+.054*swing(286,.48,.14)
        pendulum=.185*swing(222,.287,.069)-.135*swing(239,.264,.066)+.104*swing(257,.31,.081)+.045*walk*sin(step-.78)
        hang=Euler((pitch,side*pendulum,side*(yaw+neckYaw+.478*(1-E(215,226,f))+.12*swing(225,.24,.074))),'XYZ')
        book.rotation_euler=hang
        book.location=mouth-hang.to_matrix()@V((0,.004,h-.006))
    lightRig.location=(side*x-.12,y-.78,.82+up)
    aim(lightRig,(side*x,y,.22+up))
    aim(cam,target)
    cam.data.dof.use_dof=True
    cam.data.dof.focus_distance=(cam.location-target).length-.104
    cam.data.dof.focus_distance-=.163*E(253,279,f)
    # Pull focus to the eyes once the face turns towards the reader.
    eyeFocus=(cam.location-(mouth+headR@V((0,.018,.052)))).length
    follow=max(1-E(56,82,f),E(267,288,f))
    cam.data.dof.focus_distance+=(eyeFocus-cam.data.dof.focus_distance)*follow
    bite=bump(198,215,237,f)
    cam.data.dof.focus_distance+=((cam.location-mouth).length-cam.data.dof.focus_distance)*bite
    focusBack=E(75,91,f)*E(149,134,f)
    spineFocus=(cam.location-(rootCat.location+V((0,-.08,.22+up)))).length
    scenter=(cam.location-(rootCat.location+V((0,0,.21)))).length
    cam.data.dof.focus_distance+=(spineFocus-cam.data.dof.focus_distance)*focusBack
    broadside=E(139,159,f)*E(205,183,f)
    cam.data.dof.focus_distance+=(scenter-cam.data.dof.focus_distance)*broadside
    cam.data.dof.aperture_fstop=2.58+1.85*run+.79*broadside
out=root.parent/'render'/'nocturne'/gallery.route
out.mkdir(parents=True,exist_ok=True)
def shoot(i):
    pose(i)
    # Avoid CPU denoise stalls on the Windows render node.
    if backend=='OPTIX':
        sc.cycles.denoiser='OPTIX'
        sc.cycles.denoising_input_passes='RGB_ALBEDO_NORMAL'
    w=int(os.getenv('WIDTH','1920'));sc.render.resolution_x=w;sc.render.resolution_y=w*9//16
    sc.render.filepath=str(out/(os.getenv('PRE','take')+'%03d.png'%i))
    if Path(sc.render.filepath).exists():return
    bpy.ops.render.render(write_still=True)
def bake_shot():
    sc.render.resolution_x=1920;sc.render.resolution_y=1080
    sc.render.fps=30;sc.frame_start=1;sc.frame_end=363
    sc.render.filepath='//../render/nocturne/'+gallery.route+'/'
    for t,label in [(51,'Focus'),(55,'Rise'),(76,'Canter'),(140,'Brake'),(170,'Load'),(180,'Drive'),(192,'Fore contact'),(196,'Hind contact'),(215,'Bite'),(224,'Pivot'),(249,'Leap'),(262,'Fore landing'),(266,'Hind landing'),(273,'Walk in'),(294,'Settle'),(300,'Waiting loop'),(348,'Empty shelf'),(378,'Delivery glance')]:
        if t>=51:sc.timeline_markers.new(label,frame=t-50)
    for frame in range(51,414):
        t=frame-51
        pose(frame);coat.key(t+1);attention.key(t+1)
        for _,socket in bodyKeys:socket.keyframe_insert('default_value',frame=t+1)
        for ob in [rootCat,spine,neck,rig.tail,book,cam,lightRig,*[o for o,_ in glints],*[leg[3] for leg in legs.limbs]]:
            for prop in ('location','rotation_euler','scale'):ob.keyframe_insert(prop,frame=t+1)
        for b in legs.bones:
            b.keyframe_insert('location',frame=t+1);b.keyframe_insert('rotation_quaternion',frame=t+1)
        cam.data.dof.keyframe_insert('focus_distance',frame=t+1)
        cam.data.dof.keyframe_insert('aperture_fstop',frame=t+1)
        rig.blink.keyframe_insert('value',frame=t+1)
    sc.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(root/('Archive-'+gallery.route+'.blend')),compress=True)
if __name__=='__main__':
    for arg in os.environ.get('FRAMES','51-413').split():
        if '-' in arg:
            lo,hi=map(int,arg.split('-'))
            for i in range(lo,hi+1):shoot(i)
        else:shoot(int(arg))
    if os.environ.get('BAKE'):bake_shot()
