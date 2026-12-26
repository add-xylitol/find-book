"""Hand-tooled book bindings. Blender 5.3, no fonts or textures to resolve.

The block and gilding are drawn in millimetres. X follows the binding, Y
goes from the binding to the fore edge, Z is thickness. All prop transforms
are in metres. Keep the two returned parents independently animatable.
"""
import bpy
from math import pi, sin, cos, hypot, radians, ceil


def _rgb(html):
    return tuple(((int(html[i:i+2], 16)/255 + .055) / 1.055)**2.4 for i in (0, 2, 4)) + (1.,)


def _finish(name, first, second, roughness=.48, metallic=0., glow=0., paper=False):
    mat = bpy.data.materials.new('Bindery | ' + name)
    mat.use_nodes = True
    tree = mat.node_tree
    nodes, link = tree.nodes, tree.links.new
    surface = nodes['Principled BSDF']
    mat.diffuse_color = _rgb(second)
    surface.inputs['Roughness'].default_value = roughness
    surface.inputs['Metallic'].default_value = metallic
    surface.inputs['Emission Color'].default_value = _rgb(second)
    surface.inputs['Emission Strength'].default_value = glow

    def add(kind, x, y):
        nd = nodes.new('ShaderNode' + kind)
        nd.location = (x, y)
        return nd

    coord = add('TexCoord', -1120, 230).outputs['Object']
    if paper:
        scale = add('VectorMath', -900, 230)
        scale.operation = 'MULTIPLY'
        scale.inputs[1].default_value = (6., 6., 1190.)
        link(coord, scale.inputs[0])
        coord = scale.outputs[0]
    marbling = add('TexNoise', -690, 230)
    link(coord, marbling.inputs[0])
    marbling.inputs['Scale'].default_value = 1. if paper else 39.
    marbling.inputs['Detail'].default_value = 3.
    marbling.inputs['Roughness'].default_value = .74
    ramp = add('ValToRGB', -400, 230)
    ramp.color_ramp.elements[0].color = _rgb(first)
    ramp.color_ramp.elements[1].color = _rgb(second)
    ramp.color_ramp.elements[0].position = .24
    ramp.color_ramp.elements[1].position = .71
    link(marbling.outputs[0], ramp.inputs[0])
    link(ramp.outputs[0], surface.inputs['Base Color'])
    grain = marbling
    if not paper:
        grain = add('TexNoise', -690, -130)
        grain.inputs['Scale'].default_value = 1090.
        grain.inputs['Detail'].default_value = 2.
        link(coord, grain.inputs[0])
    bump = add('Bump', -375, -130)
    bump.inputs['Strength'].default_value = .32 if paper else .22
    bump.inputs['Distance'].default_value = .00038
    link(grain.outputs[0], bump.inputs['Height'])
    link(bump.outputs[0], surface.inputs['Normal'])
    return mat


def _parent(collection, name, parent=None):
    ob = bpy.data.objects.new(name, None)
    ob.empty_display_type = 'PLAIN_AXES'
    ob.empty_display_size = .045
    collection.objects.link(ob)
    ob.parent = parent
    return ob


class _Mesh:
    def __init__(self):
        self.faces, self.points, self.ids, self.smooth = [], [], [], []

    def points_of(self, pts):
        start = len(self.points)
        self.points.extend((x*.001, y*.001, z*.001) for x,y,z in pts)
        return tuple(range(start, len(self.points)))

    def face(self, indices, mat=0, smooth=False):
        self.faces.append(indices)
        self.ids.append(mat)
        self.smooth.append(smooth)

    def patch(self, pts, mat=0):
        self.face(self.points_of(pts), mat)

    def box(self, x0,x1,y0,y1,z0,z1,mat=0):
        a,b,c,d,e,f,g,h = self.points_of([(x,y,z) for z in (z0,z1) for x,y in
                                          ((x0,y0), (x1,y0), (x1,y1), (x0,y1))])
        for face in ((a,d,c,b),(e,f,g,h),(a,b,f,e),(b,c,g,f),(c,d,h,g),(d,a,e,h)):
            self.face(face, mat)

    def bake(self, name, parent, materials, bevel=0):
        data = bpy.data.meshes.new(name)
        data.from_pydata(self.points, [], self.faces)
        for mat in materials:
            data.materials.append(mat)
        data.polygons.foreach_set('material_index', self.ids)
        data.polygons.foreach_set('use_smooth', self.smooth)
        obj = bpy.data.objects.new(name, data)
        parent.users_collection[0].objects.link(obj)
        obj.parent = parent
        if bevel:
            b = obj.modifiers.new('Turned edges','BEVEL')
            b.width = bevel * .001
            b.segments = 3
            b.harden_normals = True
        return obj


def _arc(cx, cy, rx, ry, a=0., b=2*pi, n=18):
    return [(cx + rx*cos(a + (b-a)*i/n), cy + ry*sin(a + (b-a)*i/n)) for i in range(n+1)]


def _curve(a, b, c, d, n=12):
    pts = []
    for j in range(n + 1):
        t = j/n
        s = 1-t
        pts.append(tuple(s*s*s*A + 3*s*s*t*B + 3*s*t*t*C + t*t*t*D for A,B,C,D in zip(a,b,c,d)))
    return pts


class _Tool:
    """Gold leaf dies, parameterised over a flat board or a rounded spine."""
    def __init__(self, mesh, transform, rounded=False):
        self.rounded = rounded
        self.mesh, self.transform = mesh, transform

    def stamp(self, path, mat=1, raised=.1):
        fwd = sum(x*v - u*y for (x,y),(u,v) in zip(path,path[1:]+path[:1])) >= 0
        self.mesh.patch([self.transform(x,y,raised) for x,y in (path if fwd else reversed(path))],mat)

    def stroke(self, path, width=.88, mat=1, raised=.13):
        if self.rounded:
            # Subdivide long vertical strokes so the die hugs the curve.
            points = [path[0]]
            for (x,y),(u,v) in zip(path,path[1:]):
                n = max(1,ceil(abs(v-y)/2))
                points.extend((x+(u-x)*j/n,y+(v-y)*j/n) for j in range(1,n+1))
            path = points
        prev = None
        for i,(x,y) in enumerate(path):
            a,b = path[max(i-1,0)], path[min(i+1,len(path)-1)]
            dx,dy = b[0]-a[0], b[1]-a[1]
            k = .5*width/max(.00001,hypot(dx,dy))
            pair = self.mesh.points_of([self.transform(x-s*dy*k,y+s*dx*k,raised) for s in (-1,1)])
            if prev:
                self.mesh.face((prev[0],pair[0],pair[1],prev[1]),mat)
            prev = pair

    def star(self, x, y, w, h=None):
        h = h or w*1.3
        self.stamp([(x+w*a,y+h*b) for a,b in ((0,1),(-.22,.2),(-1,0),(-.22,-.2),(0,-1),
                                                 (.22,-.2),(1,0),(.22,.2))])

    def bead(self, x, y, r):
        self.stamp(_arc(x,y,r,r,n=9)[:-1],raised=.14)

    def sprig(self, x,y, dx,dy, r):
        m = hypot(dx,dy)
        nx,ny = -dy/m*r,dx/m*r
        self.stamp([(x+dx*t+nx*k,y+dy*t+ny*k) for t,k in
                    ((0,0),(.2,.64),(.55,1.),(.79,.69),(1,0),(.68,-.46),(.39,-.52),(.15,-.32))])

    def frame(self, a,b,w,mat=1):
        self.stroke([(-a,-b),(a,-b),(a,b),(-a,b),(-a,-b)],w,mat)


def _lunette(t):
    """Original seated cat, crescent moon, constellations and laurel tooling."""
    t.frame(71.5,114,3,2)
    t.frame(71.5,114,1.32)
    t.frame(67.7,110,.7)
    for s in (-1,1):
        for u in (-1,1):
            t.star(s*65,u*107,5.8)
            t.sprig(s*66,u*105,-s*15,-u*2.5,2.5)
            t.sprig(s*66,u*105,-s*3,-u*18,2.5)
            t.bead(s*55,u*96,1.45)
            t.stroke(_arc(s*64,u*106,-s*17,-u*17,0,pi/2,8),.92)
            t.stroke([(s*35,u*103),(s*49,u*103)],1.15)
            t.bead(s*31,u*103,1.25)
    # The arch, capped by a finial, echoes the library's large windows.
    t.stroke([(-56,-26)] + _arc(0,27,56,57,pi,0,40) + [(56,-26)],1.64)
    t.stroke(_arc(0,27,52,53,pi*.83,pi*.17,24),.64)
    t.star(0,89,7.2,13)
    for s in (-1,1):
        t.star(s*14,88,2.7)
        t.bead(s*21,88,.97)
        t.star(s*57,1,4)
        t.stroke(_curve((s*2,-83),(s*40,-82),(s*59,-57),(s*57,-8)),1.52)
        for x,y,dx,dy in ((11,-82,15,-12),(23,-79,16,-5),(36,-71,19,-5),(45,-61,15,2),
                          (51,-47,13,7),(55,-34,10,11),(56,-21,7,12),(27,-77,6,13),
                          (39,-67,3,16),(48,-54,-3,15),(54,-40,-7,16),(57,-24,-9,11)):
            t.sprig(x*s,y,s*dx,dy,3.05)
        for x,y in ((43,-86),(60,-66),(35,-85),(18,-95),(54,-82)):
            t.bead(x*s,y,1.48)
    t.star(0,-85,6,12)
    t.star(0,-69,2)
    # Crescent and small stars.
    t.stamp(_arc(-15,41,24,24,.92,2*pi-.78,34) +
            _arc(-5,43,21,21,4.79,1.73,28))
    for x,y,w in ((5,44,5.5),(24,25,6),(28,51,2.6),(-36,13,3.4),(38,-4,3.8),
                  (18,62,2.7),(-44,-20,2.6),(36,-32,2.9),(-5,70,2.2)):
        t.star(x,y,w)
    for x,y,r in ((-32,4,1.35),(-3,20,1.5),(17,38,1.4),(32,15,1.42),(-44,30,1.73),
                  (-37,-9,1.52),(8,57,1.),(12,26,1.),(11,12,1.6),(42,30,1.65),
                  (24,3,1.),(36,-18,1.1),(-22,71,1.1)):
        t.bead(x,y,r)
    # Silhouette looking at the moon, with an expressive curling tail.
    outline = _curve((-20,-54),(-34,-42),(-7,-31),(-17,-19)) + [
        (-24,-14),(-25,-8),(-22,-3),(-23,10),(-13,4),(-6,5),(-1,4),(9,12),(9,0)]
    outline += _curve((11,-2),(16,-10),(7,-17),(3,-19))
    outline += _curve((4,-29),(26,-46),(13,-54),(11,-55))
    t.stamp(outline,raised=.22)
    t.stroke(_curve((5,-52),(20,-54),(34,-50),(26,-35))+
             _curve((26,-35),(19,-16),(29,-11),(34,-16))[1:],5.4,raised=.28)
    t.bead(34,-16,2.7)
    t.stroke(_curve((-13,-19),(-9,-21),(-2,-22),(3,-19)),1.7,mat=2,raised=.5)
    for s in (-1,1):
        for j in range(2):
            t.stroke([(-6+s*13,-10-j*2),(-6+s*(25-2*j),-8-j*5)],.87)
    t.stroke([(-31,-55),(31,-55)],1.7)
    t.stroke([(-22,-59),(20,-59)],.75)


def _binding(length, depth, thick, mats, root, index):
    target = index == 4
    a,b,c = length/2,depth/2,thick/2 - (.5 if target else .065)
    boards, details = _Mesh(), _Mesh()
    slab = 3.75
    for lo,hi in ((-c,-c+slab),(c-slab,c)):
        boards.box(-a,a,-b+9,b,lo,hi)
    boards.box(-a+4,a-4,-b+10,b-5,-c+slab,c-slab,3)
    boards.bake('Boards & text block', root, mats, 1.18)
    # The spine is a swept oval with raised sewing cords and gilded rules.
    bands = (-a+27,-a+39,a-39,a-27) if target else (-a+27,-a+61,a-61,a-27)
    def surface(x,z,relief=0):
        h = z/(c-.28)
        y = -b + 2.15 + 8.25*(1.-max(0.,1-h*h)**.5)
        return (x, y-relief, z)
    def cross(x,relief):
        return details.points_of([surface(x,(c-.28)*sin(pi*i/24),relief) for i in range(-12,13)])
    stations = [(-a,0),(-a+3,0),(-a+4,0),(-a+5.2,0),(-a+8,0),(-a+8.85,0)]
    stations += [(mid+x,h) for mid in bands for x,h in
                 ((-6,0),(-5,0),(-4,0),(-2.8,1),(-1.7,1.95),(-.8,2.15),
                  (.8,2.15),(1.7,1.95),(2.8,1),(4,0),(5,0),(6,0))]
    stations += [(-x,h) for x,h in stations[:6][::-1]]
    prev, last_x = None, None
    for x,h in stations:
        if last_x == x:
            continue
        curr = cross(x,h)
        if prev:
            dist = min(abs((last_x+x)/2 - m) for m in bands)
            end = a-abs((last_x+x)/2)
            gold = dist<.7 or dist>4 and dist<5 or 4<end<5.2 or 8<end<8.85
            for j in range(len(curr)-1):
                details.face((prev[j],curr[j],curr[j+1],prev[j+1]),int(gold),True)
        else:
            details.face(tuple(reversed(curr)))
        prev, last_x = curr, x
    details.face(prev)
    t = _Tool(details,surface,rounded=True)
    # Fine blind and gilt decoration, varied between the four spines.
    if not target:
        panel = a-69
        if index in (0,2):
            for i in range(-9,9):
                lo,hi = c*.69*i/9,c*.69*(i+1)/9
                t.stamp([(-panel,lo),(panel,lo),(panel,hi),(-panel,hi)],2,.035)
        t.frame(panel-2,c*.63,1.08)
        t.frame(panel-5,c*.52,.53)
        for side in (-1,1):
            x = side*(a-44)
            t.star(x,0,7.85,11.7)
            t.stroke(_arc(x,0,8,12,n=20),.81)
            t.bead(x,c*.68,1.1)
            t.bead(x,-c*.68,1.1)
            t.stroke([(side*(a-15),v*c/10) for v in range(-8,9)],1.6)
            if index == 3:
                for sign in (-1,1):
                    t.sprig(side*18,0,side*10,sign*5,1.96)
                    t.sprig(side*32,0,side*11,sign*5,1.98)
                    t.sprig(side*46,0,side*14,sign*4,2.)
                t.stroke([(side*14,0),(side*(panel-18),0)],1.1)
                t.star(side*(panel-13),0,4,6.3)
            elif index == 2:
                for k in range(3):
                    x = side*(22+k*23)
                    t.star(x,0,4.4,5.8)
                    t.bead(x+side*10,0,1.25)
            elif index == 1:
                t.stroke([(side*24,0),(side*(panel-14),0)],1.14)
                for sign in (-1,1):
                    t.stroke([(side*30,sign*4),(side*(panel-20),sign*4)],.9)
                t.bead(side*18,0,2)
                t.star(side*(panel-12),0,3.3)
            else:
                for k in range(3):
                    x = side*(26+k*23)
                    t.stroke([(x-11,0),(x,7),(x+11,0),(x,-7),(x-11,0)],1.15)
                    t.star(x,0,4.1,5.1)
        t.star(0,0,8,9)
        if index%2:
            t.stroke(_arc(0,0,11,10,n=20),1.2)
        else:
            t.stroke([(-13,0),(0,-10),(13,0),(0,10),(-13,0)],1.15)
    # Lay out the cover in reading coordinates, spines on the left.
    cover = _Tool(details,lambda u,v,d:(-v,u,c+d))
    if target:
        from editions import dies
        dies(_Tool(details,lambda u,v,d:(-v,u+4.5,c+d)),_arc,_lunette)
        for offset,width,mat in ((11,1.2,1),(14,2.,2)):
            cover.stroke([(-b+offset,-a+2),(-b+offset,a-2)],width,mat)
        back = _Tool(details,lambda u,v,d:(v,u+4.5,-c-d-.37))
        back.frame(71.5,114,1.32)
        back.frame(67.7,110,.7)
        back.stroke(_arc(0,0,21,21,n=32),1.28)
        back.stroke(_arc(0,0,25,25,n=32),.62)
        back.star(0,0,9,15)
        for s in (-1,1):
            back.star(s*12,0,3.1)
            back.star(0,s*26,3.6)
            for k in (-1,1):
                back.star(s*64,k*106,5.8)
                back.stroke(_arc(s*64,k*106,-s*17,-k*17,0,pi/2,8),.92)
    else:
        cover.frame(b-14,a-14,1.14)
        cover.frame(b-17,a-17,.62)
        for s in (-1,1):
            for k in (-1,1):
                cover.star(s*(b-22),k*(a-22),6.5)
                cover.stroke(_arc(s*(b-17),k*(a-17),-s*22,-k*22,0,pi/2),1.2)
        cover.stroke(_arc(0,0,38,53,n=40),1.45)
        cover.star(0,0,22,38)
    # Signatures visible at the fore edge and narrow blind lines where the
    # rolled-in cover meets the paper block.
    for s in (-1,1):
        z = s*(c-slab-.37)
        details.box(-a+3.92,a-3.92,-b+10,b-4.89,z-.31,z+.31,2)
    for k in range(1,6):
        z = (c-slab)*(k/3-1)
        details.box(-a+3.95,a-3.95,-b+10,b-4.92,z-.085,z+.085,1)
    details.bake('Morocco & gold tooling',root,mats)


def build_folio(cols):
    collection = cols['Props']
    stack = _parent(collection, 'The reading pile')
    book = _parent(collection, 'Moonlit folio')
    foil = _finish('Gilding','bd7629','ffe39a',.34,.55,.21)
    ink = _finish('Blind tooling','220d09','57231a')
    stock = _finish('Deckled paper','815031','f7d493',.8,paper=True)
    specs = (
        # colourway, light and shadow, size, offset X/Y and rotation
        ('Marine','09262e','275568',338,234,58,-1,0,-2),
        ('Russet','631f11','a84526',316,221,49,4,-1,4.6),
        ('Walnut','2f1511','68402d',325,223,43,-6,-4,-3.2),
        ('Malachite','07342f','24604d',321,216,55,3,2,1.4),
        ('Raspberry','700a1b','c32944',251,173,45,0,0,0),
    )
    z = 0
    for i,(name,lo,hi,length,depth,thick,x,y,angle) in enumerate(specs):
        cover = _finish(name,lo,hi,.48)
        parent = _parent(collection,name,stack if i<4 else book)
        if i == 4:
            parent.location.z = length*.0005
            parent.rotation_euler = (0.,pi/2,-pi/2)
        else:
            parent.location = (.001*x,.001*y,.001*(z+thick/2-.065))
            parent.rotation_euler.z = radians(angle)
            z += thick
        _binding(length,depth,thick,[cover,foil,ink,stock],parent,i)
    return stack,book
