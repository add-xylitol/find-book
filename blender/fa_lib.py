# fa_lib.py — shared builders for the 找一切 "library cat" Blender scene (Blender 5.3)
import bpy, bmesh, math, random, os, time, traceback
import numpy as np
from mathutils import Vector, Matrix, Euler, Quaternion

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BLEND = os.path.join(ROOT, "blender", "library.blend")
CAT_GLB = os.path.join(ROOT, "ref", "cat.glb")
RENDER = os.path.join(ROOT, "render")

# corridor dimensions (metres)
AISLE, DEPTH, BAY = 1.15, 0.32, 2.4
Z0, STEP, NROW = 0.18, 0.42, 6
TOP = Z0 + NROW * STEP          # 2.70 top board
CASE_H = TOP + 0.08             # 2.78
CEIL = 3.6
Y_A, Y_B = -4.8, 28.8
NBAY = int(round((Y_B - Y_A) / BAY))
Y_END = Y_B + 0.6
Y_START = -7.0
CAT_SCALE = 0.54
FPS = 24
# target book position (right-hand shelf, third row)
TGT = Vector((AISLE + 0.115, 5.75, Z0 + 2 * STEP))
TGT_ZONE = (5.36, 6.12)


class Log:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.f = open(path, "w", buffering=1)

    def __call__(self, *a):
        s = " ".join(str(x) for x in a)
        print("[FA]", s, flush=True)
        self.f.write(s + "\n")


# ---------------------------------------------------------------- math helpers
def smoothstep(a, b, x):
    if a == b:
        return 1.0 if x >= b else 0.0
    t = max(0.0, min(1.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def ease_out_back(t, s=1.70158):
    t = max(0.0, min(1.0, t))
    return 1 + (s + 1) * (t - 1) ** 3 + s * (t - 1) ** 2


def ease_in_out(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def C(h, a=1.0):
    """sRGB hex -> linear RGBA"""
    h = h.lstrip("#")
    return (_lin(int(h[0:2], 16) / 255), _lin(int(h[2:4], 16) / 255), _lin(int(h[4:6], 16) / 255), a)


def try_set(ob, key, val):
    try:
        setattr(ob, key, val)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- scene basics
def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.name = "Library"
    sc.render.fps = FPS
    sc.frame_start, sc.frame_end = 1, 100
    cols = {}
    for n in ("Corridor", "Props", "Lights", "Cat", "Cams", "FX"):
        c = bpy.data.collections.new(n)
        sc.collection.children.link(c)
        cols[n] = c
    return sc, cols


def get_cols():
    sc = bpy.context.scene
    return sc, {c.name: c for c in sc.collection.children}


# ---------------------------------------------------------------- materials
def new_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes.get("Principled BSDF")
    return m, nt, b


_SET = {"base": "Base Color", "rough": "Roughness", "metal": "Metallic", "coat": "Coat Weight",
        "coat_r": "Coat Roughness", "sheen": "Sheen Weight", "sheen_r": "Sheen Roughness",
        "sheen_t": "Sheen Tint", "spec": "Specular IOR Level", "ecol": "Emission Color",
        "estr": "Emission Strength", "alpha": "Alpha", "ior": "IOR"}


def setb(b, **kw):
    for k, v in kw.items():
        s = b.inputs.get(_SET[k])
        if s is not None:
            s.default_value = v


def mat_basic(name, color, rough=0.6, metal=0.0, **kw):
    m, nt, b = new_mat(name)
    setb(b, base=color, rough=rough, metal=metal, **kw)
    return m


def mat_emission(name, color, strength):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.type != "OUTPUT_MATERIAL":
            nt.nodes.remove(n)
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs["Color"].default_value = color
    e.inputs["Strength"].default_value = strength
    nt.links.new(e.outputs["Emission"], nt.nodes["Material Output"].inputs["Surface"])
    return m


def _noise(nt, vec, scale=1.0, detail=6.0, rough=0.55, distort=0.0):
    nz = nt.nodes.new("ShaderNodeTexNoise")
    nz.inputs["Scale"].default_value = scale
    nz.inputs["Detail"].default_value = detail
    nz.inputs["Roughness"].default_value = rough
    nz.inputs["Distortion"].default_value = distort
    if vec is not None:
        nt.links.new(vec, nz.inputs["Vector"])
    return nz


def _ramp(nt, fac, stops, interp="EASE"):
    r = nt.nodes.new("ShaderNodeValToRGB")
    r.color_ramp.interpolation = interp
    els = r.color_ramp.elements
    els[0].position, els[0].color = stops[0]
    els[1].position, els[1].color = stops[-1]
    for p, col in stops[1:-1]:
        e = els.new(p)
        e.color = col
    nt.links.new(fac, r.inputs["Fac"])
    return r


def mat_wood(name, dark, mid, light, scale=(14.0, 1.1, 14.0), rough=0.36, coat=0.35, coat_r=0.1, bump=0.3):
    m, nt, b = new_mat(name)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = scale
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nz = _noise(nt, mp.outputs["Vector"], 1.0, 7.0, 0.6, 0.9)
    r = _ramp(nt, nz.outputs["Fac"], [(0.30, dark), (0.52, mid), (0.74, light)])
    nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    setb(b, rough=rough, coat=coat, coat_r=coat_r, spec=0.5)
    if bump > 0:
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = bump
        bp.inputs["Distance"].default_value = 0.01
        nt.links.new(nz.outputs["Fac"], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])
    return m


def mat_noise_mix(name, c1, c2, scale=3.0, rough=0.6, detail=4.0, **kw):
    """two colours blended by large-scale noise (walls, plaster, canvas)"""
    m, nt, b = new_mat(name)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nz = _noise(nt, tc.outputs["Object"], scale, detail, 0.5)
    r = _ramp(nt, nz.outputs["Fac"], [(0.35, c1), (0.7, c2)], "LINEAR")
    nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    setb(b, rough=rough, **kw)
    return m


def mat_floor(name):
    m, nt, b = new_mat(name)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Rotation"].default_value = (0, 0, math.radians(90))   # planks run along Y
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.inputs["Scale"].default_value = 1.0
    br.inputs["Mortar Size"].default_value = 0.0035
    br.inputs["Mortar Smooth"].default_value = 0.3
    br.inputs["Brick Width"].default_value = 1.15
    br.inputs["Row Height"].default_value = 0.125
    br.inputs["Color1"].default_value = C("#6a4224")
    br.inputs["Color2"].default_value = C("#8c5a2d")
    br.inputs["Mortar"].default_value = C("#1a0d05")
    br.offset = 0.37
    nt.links.new(mp.outputs["Vector"], br.inputs["Vector"])
    mp2 = nt.nodes.new("ShaderNodeMapping")
    mp2.inputs["Scale"].default_value = (22.0, 1.0, 22.0)
    nt.links.new(tc.outputs["Object"], mp2.inputs["Vector"])
    nz = _noise(nt, mp2.outputs["Vector"], 1.0, 7.0, 0.62, 0.8)
    gr = _ramp(nt, nz.outputs["Fac"], [(0.3, C("#5a5a5a")), (0.7, C("#d8d8d8"))], "LINEAR")
    mx = nt.nodes.new("ShaderNodeMix")
    mx.data_type = "RGBA"
    mx.blend_type = "MULTIPLY"
    mx.inputs[0].default_value = 0.5
    nt.links.new(br.outputs["Color"], mx.inputs[6])
    nt.links.new(gr.outputs["Color"], mx.inputs[7])
    nt.links.new(mx.outputs[2], b.inputs["Base Color"])
    setb(b, rough=0.2, coat=0.75, coat_r=0.05, spec=0.5)
    return m


def mat_pages(name):
    m, nt, b = new_mat(name)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    wv = nt.nodes.new("ShaderNodeTexWave")
    wv.wave_type = "BANDS"
    wv.bands_direction = "Z"
    wv.wave_profile = "SAW"
    wv.inputs["Scale"].default_value = 420.0
    wv.inputs["Distortion"].default_value = 1.2
    wv.inputs["Detail"].default_value = 1.0
    nt.links.new(tc.outputs["Object"], wv.inputs["Vector"])
    r = _ramp(nt, wv.outputs["Fac"], [(0.0, C("#b9a67c")), (0.35, C("#ecdfbd")), (1.0, C("#d9c99f"))], "LINEAR")
    nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    setb(b, rough=0.92, spec=0.2)
    return m


def mat_book(name, hexcol, leather=False, glow=None):
    m, nt, b = new_mat(name)
    setb(b, base=C(hexcol), rough=0.5 if leather else 0.74, coat=0.12 if leather else 0.0,
         coat_r=0.25, sheen=0.0 if leather else 0.35, sheen_r=0.5, spec=0.35)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nz = _noise(nt, tc.outputs["Object"], 90.0, 3.0, 0.5)
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 0.3
    mr.inputs["From Max"].default_value = 0.7
    mr.inputs["To Min"].default_value = 0.62 if leather else 0.66
    mr.inputs["To Max"].default_value = 0.56 if leather else 0.86
    nt.links.new(nz.outputs["Fac"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], b.inputs["Roughness"])
    if glow is not None:
        setb(b, ecol=glow, estr=0.0)
    return m


def mat_rug_field(name):
    m, nt, b = new_mat(name)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (2.3, 4.6, 1.0)
    vo = nt.nodes.new("ShaderNodeTexVoronoi")
    vo.feature = "DISTANCE_TO_EDGE"
    vo.distance = "MANHATTAN"
    vo.inputs["Randomness"].default_value = 0.0
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], vo.inputs["Vector"])
    r = _ramp(nt, vo.outputs["Distance"], [(0.0, C("#b8964f")), (0.09, C("#b8964f")), (0.17, C("#6e1b21"))])
    nz = _noise(nt, tc.outputs["Object"], 12.0, 5.0, 0.6)
    mx = nt.nodes.new("ShaderNodeMix")
    mx.data_type = "RGBA"
    mx.blend_type = "MULTIPLY"
    mx.inputs[0].default_value = 0.35
    nt.links.new(r.outputs["Color"], mx.inputs[6])
    nt.links.new(nz.outputs["Color"], mx.inputs[7])
    nt.links.new(mx.outputs[2], b.inputs["Base Color"])
    setb(b, rough=0.95, sheen=1.0, sheen_r=0.3, sheen_t=(1, 1, 1, 1), spec=0.1)
    return m


BOOK_HEX = ["#5a1f1f", "#6e2a33", "#8c3b2a", "#7a3b1e", "#a8562f", "#1f4a33", "#23503c", "#1d5a4a",
            "#1f4f55", "#2d5a63", "#1f2d52", "#2b3568", "#3f5378", "#5a7590", "#a9782b", "#b98a2f",
            "#8a6420", "#a9804f", "#c2a06b", "#3d2436", "#502e45", "#8f5f5f", "#2f3033", "#4b5a3c",
            "#73604a", "#946b3a"]
LEATHER_HEX = ["#4a3222", "#3a2a1e", "#5c452f", "#6b3b22", "#2b1a12"]


def make_mats():
    mats, M = [], {}

    def add(key, m):
        mats.append(m)
        if key:
            M[key] = len(mats) - 1
        return len(mats) - 1

    add("wood", mat_wood("Walnut", C("#1c0f07"), C("#33200f"), C("#52331a")))
    add("wood_l", mat_wood("WalnutLight", C("#3a2514"), C("#5a3b20"), C("#7a5630"), rough=0.42, coat=0.15))
    add("wood_d", mat_basic("WalnutDark", C("#140b05"), rough=0.5, coat=0.2))
    add("back", mat_wood("ShelfBack", C("#120a05"), C("#1f120a"), C("#2c1b0e"), rough=0.6, coat=0.0, bump=0.15))
    add("wall", mat_noise_mix("TealWall", C("#13322f"), C("#1d4440"), 2.5, 0.58))
    add("plaster", mat_noise_mix("Plaster", C("#9a8a70"), C("#b3a186"), 6.0, 0.85))
    add("gold", mat_basic("GoldFoil", C("#e3aa3c"), rough=0.3, metal=1.0))
    add("brass", mat_basic("Brass", C("#c98f36"), rough=0.27, metal=1.0))
    add("brass_d", mat_basic("BrassDark", C("#8a6224"), rough=0.4, metal=1.0))
    add("label", mat_basic("Label", C("#e6dab8"), rough=0.9, spec=0.2))
    add("pages", mat_pages("Pages"))
    add("canvas", mat_noise_mix("Canvas", C("#2a1c12"), C("#6a4a2a"), 2.0, 0.7))
    add("rug_f", mat_rug_field("RugField"))
    add("rug_b", mat_basic("RugBorder", C("#c9b07c"), rough=0.95, sheen=1.0, spec=0.1))
    add("rug_o", mat_basic("RugOuter", C("#1f2340"), rough=0.95, sheen=1.0, spec=0.1))
    add("velvet", mat_basic("Velvet", C("#6a1a22"), rough=0.85, sheen=1.0, sheen_r=0.25, spec=0.2))
    add("glass_f", mat_emission("FrostedGlass", (1.0, 0.78, 0.5, 1.0), 5.0))
    add("bulb", mat_emission("Bulb", (1.0, 0.86, 0.62, 1.0), 28.0))
    add("mote", mat_emission("Mote", (1.0, 0.9, 0.72, 1.0), 9.0))
    M["books"] = [add(None, mat_book("Book%02d" % i, h)) for i, h in enumerate(BOOK_HEX)]
    M["leather"] = [add(None, mat_book("Leather%02d" % i, h, True)) for i, h in enumerate(LEATHER_HEX)]
    return M, mats


def pick_cover(rng, M):
    if rng.random() < 0.22:
        return M["leather"][rng.randrange(len(M["leather"]))]
    return M["books"][rng.randrange(len(M["books"]))]


# ---------------------------------------------------------------- bmesh helpers
def face_normal(f):
    vs = f.verts
    return (vs[1].co - vs[0].co).cross(vs[2].co - vs[0].co)


def _faces_of(verts):
    fs = set()
    for v in verts:
        for f in v.link_faces:
            fs.add(f)
    return fs


def bm_box(bm, c, s, mi, rot=None):
    """box with centre c and size s; returns (verts, faces)"""
    Mx = Matrix.Translation(c)
    if rot is not None:
        Mx = Mx @ rot
    Mx = Mx @ Matrix.Diagonal((s[0], s[1], s[2], 1.0))
    r = bmesh.ops.create_cube(bm, size=1.0, matrix=Mx)
    fs = _faces_of(r["verts"])
    for f in fs:
        f.material_index = mi
    return r["verts"], fs


def bm_cone(bm, Mx, r1, r2, depth, mi, segs=24, caps=True, smooth=False):
    r = bmesh.ops.create_cone(bm, cap_ends=caps, cap_tris=False, segments=segs,
                              radius1=r1, radius2=r2, depth=depth, matrix=Mx)
    fs = _faces_of(r["verts"])
    for f in fs:
        f.material_index = mi
        f.smooth = smooth
    return r["verts"], fs


def bm_sphere(bm, Mx, r, mi, segs=24, rings=12):
    r_ = bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=r, matrix=Mx)
    fs = _faces_of(r_["verts"])
    for f in fs:
        f.material_index = mi
        f.smooth = True
    return r_["verts"], fs


def bm_quad(bm, cx, cy, sx, sy, z, mi):
    Mx = Matrix.Translation((cx, cy, z)) @ Matrix.Diagonal((sx, sy, 1.0, 1.0))
    r = bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.5, matrix=Mx)
    fs = _faces_of(r["verts"])
    for f in fs:
        f.material_index = mi
    return fs


def bm_arch(bm, Mx, half, z0, zr, mi, n=32):
    """filled arch polygon in local XY (x across, y up), transformed by Mx"""
    pts = [(-half, z0), (half, z0)]
    for i in range(n + 1):
        a = math.pi * i / n
        pts.append((half * math.cos(a), zr + half * math.sin(a)))
    verts = [bm.verts.new(Mx @ Vector((p[0], p[1], 0.0))) for p in pts]
    edges = [bm.edges.new((verts[i], verts[(i + 1) % len(verts)])) for i in range(len(verts))]
    r = bmesh.ops.contextual_create(bm, geom=edges)
    for f in r["faces"]:
        f.material_index = mi
    return r["faces"]


def obj_from_bm(bm, name, mats, coll, bevel=None, loc=None):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for m in mats:
        me.materials.append(m)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    if bevel:
        b = ob.modifiers.new("Bevel", "BEVEL")
        b.width, b.segments = bevel
        b.limit_method = "ANGLE"
        b.angle_limit = math.radians(30)
    if loc is not None:
        ob.location = loc
    return ob


def make_obj(name, fn, mats, coll, bevel=None, loc=None):
    bm = bmesh.new()
    fn(bm)
    return obj_from_bm(bm, name, mats, coll, bevel, loc)


def book_geometry(bm, w, h, d, mi, M, style="full"):
    """one standing book with its spine on the plane x=0 facing -X; occupies x 0..d, y -w/2..w/2, z 0..h"""
    vs, fs = bm_box(bm, (d / 2, 0, h / 2), (d, w, h), mi)
    for f in fs:
        if face_normal(f).z > 0.5:
            f.material_index = M["pages"]
    if style == "full":
        for t in (0.12, 0.88):
            bm_box(bm, (-0.0012, 0, h * t), (0.0032, w * 0.84, 0.0065), M["gold"])
        bm_box(bm, (-0.0012, 0, h * 0.64), (0.0032, w * 0.74, h * 0.2), M["gold"])
    elif style == "bands":
        for t in (0.13, 0.87):
            bm_box(bm, (-0.0012, 0, h * t), (0.0032, w * 0.84, 0.0055), M["gold"])
        if M.get("_rng") is not None and M["_rng"].random() < 0.6:
            bm_box(bm, (-0.0012, 0, h * 0.62), (0.0032, w * 0.78, h * 0.16), M["label"])


# ---------------------------------------------------------------- books on shelves
def add_book(bm, sx, y, z, w, h, d, mi, rng, M, xf=None, decor=True):
    if xf is None:
        xf = AISLE + rng.uniform(-0.003, 0.028)
    d = min(d, AISLE + DEPTH - 0.03 - xf)
    cx, cy, cz = sx * (xf + d / 2), y + w / 2, z + h / 2
    vs, fs = bm_box(bm, (cx, cy, cz), (d, w, h), mi)
    for f in fs:
        if face_normal(f).z > 0.5:
            f.material_index = M["pages"]
    if decor:
        r = rng.random()
        if r < 0.42:
            for t in (0.13, 0.87):
                bm_box(bm, (sx * (xf - 0.0012), cy, z + h * t), (0.0032, w * 0.84, 0.0055), M["gold"])
            if rng.random() < 0.5:
                bm_box(bm, (sx * (xf - 0.0012), cy, z + h * 0.62), (0.0032, w * 0.78, h * 0.16),
                       M["label"] if rng.random() < 0.5 else M["gold"])
        elif r < 0.62:
            bm_box(bm, (sx * (xf - 0.0012), cy, z + h * rng.uniform(0.55, 0.72)), (0.0032, w * 0.8, h * 0.13),
                   M["label"] if rng.random() < 0.7 else M["gold"])
        elif r < 0.74:
            for t in (0.2, 0.215):
                bm_box(bm, (sx * (xf - 0.0012), cy, z + h * t), (0.0032, w * 0.84, 0.003), M["gold"])
    return y + w


def add_stack(bm, sx, y, z, rng, M, hmin, hmax):
    n = rng.randint(3, 6)
    L = rng.uniform(hmin, hmax)
    zz, x0 = z, AISLE + rng.uniform(0.0, 0.03)
    for i in range(n):
        t = rng.uniform(0.02, 0.05)
        Li, di = L * rng.uniform(0.9, 1.0), rng.uniform(0.15, 0.21)
        rot = Matrix.Rotation(math.radians(rng.uniform(-3.5, 3.5)), 4, "Z")
        cx = sx * (x0 + di / 2 + rng.uniform(-0.012, 0.012))
        cy = y + Li / 2 + rng.uniform(-0.015, 0.015)
        mi = pick_cover(rng, M)
        vs, fs = bm_box(bm, (cx, cy, zz + t / 2), (di, Li, t), mi, rot=rot)
        for f in fs:
            nr = face_normal(f)
            if abs(nr.z) < 0.5:
                f.material_index = mi if nr.x * sx < -0.5 else M["pages"]
        zz += t
    return y + L + 0.02


def add_leaner(bm, sx, y, z, rng, M, hmin, hmax):
    """a tall upright book followed by one leaning against it"""
    h_up = max(hmax - 0.02, hmin + 0.02)
    y = add_book(bm, sx, y + 0.002, z, rng.uniform(0.03, 0.05), h_up, rng.uniform(0.17, 0.22), pick_cover(rng, M), rng, M)
    w, h, d = rng.uniform(0.025, 0.05), rng.uniform(hmin, hmax), rng.uniform(0.16, 0.22)
    phi = math.radians(rng.uniform(9, 17))
    g = w * math.cos(phi) + h * math.sin(phi)
    xf = AISLE + rng.uniform(0.0, 0.025)
    pivot = Vector((sx * (xf + d / 2), y + g, z))
    Mx = (Matrix.Translation(pivot) @ Matrix.Rotation(phi, 4, "X")
          @ Matrix.Translation((0, -w / 2, h / 2)) @ Matrix.Diagonal((d, w, h, 1.0)))
    r = bmesh.ops.create_cube(bm, size=1.0, matrix=Mx)
    mi = pick_cover(rng, M)
    for f in _faces_of(r["verts"]):
        f.material_index = mi
    return y + g + 0.012


def fill_row(bm, sx, ya, yb, z, rng, M, skip=None):
    y = ya
    lvl = int(round((z - Z0) / STEP))
    hmin, hmax = (0.25, 0.335) if lvl < 2 else ((0.21, 0.30) if lvl < 4 else (0.17, 0.26))
    guard = 0
    while yb - y > 0.03 and guard < 400:
        guard += 1
        if skip and skip[0] - 0.07 < y < skip[1]:
            y = skip[1]
            continue
        r = rng.random()
        rem = yb - y
        if r < 0.03 and rem > 0.16:
            y += rng.uniform(0.035, 0.09)
            continue
        if r < 0.065 and rem > 0.34:
            y = add_stack(bm, sx, y, z, rng, M, hmin, hmax)
            continue
        if r < 0.105 and rem > 0.3:
            y = add_leaner(bm, sx, y, z, rng, M, hmin, hmax)
            continue
        n = rng.choice([1, 1, 2, 3, 4, 5, 6, 8])
        h, d = rng.uniform(hmin, hmax), rng.uniform(0.16, 0.235)
        mi = pick_cover(rng, M)
        for i in range(n):
            if yb - y < 0.03:
                break
            w = min(0.068, max(0.014, rng.lognormvariate(math.log(0.034), 0.3)))
            if w > yb - y:
                break
            hh = h if n > 2 else h + rng.uniform(-0.006, 0.006)
            add_book(bm, sx, y, z, w, hh, d, mi, rng, M)
            y += w + rng.choice([0.0006, 0.0006, 0.001, 0.0025])
            if skip and skip[0] - 0.07 < y < skip[1]:
                break


# ---------------------------------------------------------------- corridor
def build_frame(cols, M, mats):
    bm = bmesh.new()
    L, ymid = Y_B - Y_A, (Y_A + Y_B) / 2
    for sx in (-1, 1):
        xc = sx * (AISLE + DEPTH / 2)
        bm_box(bm, (sx * (AISLE + DEPTH + 0.01), ymid, CASE_H / 2), (0.02, L, CASE_H), M["back"])
        bm_box(bm, (sx * (AISLE + DEPTH / 2 + 0.012), ymid, 0.07), (DEPTH + 0.024, L, 0.14), M["wood"])
        bm_box(bm, (sx * (AISLE + 0.03), ymid, 0.018), (0.012, L, 0.036), M["wood_d"])
        bm_box(bm, (sx * (AISLE + DEPTH / 2 - 0.01), ymid, TOP + 0.05), (DEPTH + 0.04, L, 0.10), M["wood"])
        bm_box(bm, (sx * (AISLE + DEPTH / 2 - 0.03), ymid, TOP + 0.125), (DEPTH + 0.08, L, 0.05), M["wood"])
        bm_box(bm, (sx * (AISLE + DEPTH / 2 - 0.05), ymid, TOP + 0.165), (DEPTH + 0.12, L, 0.03), M["wood_l"])
        bm_box(bm, (sx * (AISLE + DEPTH + 0.03), ymid, (TOP + 0.18 + CEIL) / 2), (0.06, L, CEIL - TOP - 0.18), M["wall"])
        bm_box(bm, (sx * (AISLE + DEPTH - 0.03), ymid, CEIL - 0.05), (0.14, L, 0.10), M["wood"])
        bm_box(bm, (sx * (AISLE + DEPTH - 0.005), ymid, CEIL - 0.14), (0.03, L, 0.03), M["brass_d"])
        for k in range(NBAY + 1):
            py = Y_A + k * BAY
            bm_box(bm, (xc, py, CASE_H / 2), (DEPTH, 0.075, CASE_H), M["wood"])
            bm_box(bm, (sx * (AISLE - 0.012), py, 0.10), (0.06, 0.21, 0.20), M["wood_l"])
            sh0, sh1 = 0.20, CASE_H - 0.14
            bm_box(bm, (sx * (AISLE - 0.018), py, (sh0 + sh1) / 2), (0.036, 0.15, sh1 - sh0), M["wood"])
            bm_box(bm, (sx * (AISLE - 0.011), py, CASE_H - 0.07), (0.062, 0.21, 0.14), M["wood_l"])
            bm_box(bm, (sx * (AISLE - 0.012), py, CASE_H - 0.17), (0.05, 0.18, 0.025), M["wood_l"])
            for j in (-0.036, 0.0, 0.036):
                bm_box(bm, (sx * (AISLE - 0.0365), py + j, (sh0 + sh1) / 2), (0.003, 0.012, sh1 - sh0 - 0.12), M["wood_d"])
        Mx = Matrix.Translation((sx * (AISLE - 0.07), ymid, TOP + 0.10)) @ Matrix.Rotation(math.radians(90), 4, "X")
        bm_cone(bm, Mx, 0.013, 0.013, L, M["brass"], 16, True, True)
        for k in range(NBAY + 1):
            py = Y_A + k * BAY
            Mx = Matrix.Translation((sx * (AISLE - 0.035), py, TOP + 0.10)) @ Matrix.Rotation(math.radians(90), 4, "Y")
            bm_cone(bm, Mx, 0.009, 0.009, 0.08, M["brass"], 12, True, True)
    return obj_from_bm(bm, "Frame", mats, cols["Corridor"], bevel=(0.003, 2))


def build_bays(cols, M, mats, seed=7):
    rng = random.Random(seed)
    objs = []
    for sx, sname in ((1, "R"), (-1, "L")):
        for k in range(NBAY):
            y0 = Y_A + k * BAY
            bm = bmesh.new()
            xc = sx * (AISLE + DEPTH / 2)
            for i in range(NROW + 1):
                z = Z0 + i * STEP
                bm_box(bm, (xc, y0 + BAY / 2, z - 0.0175), (DEPTH - 0.012, BAY - 0.012, 0.035), M["wood"])
                bm_box(bm, (sx * (AISLE + 0.012), y0 + BAY / 2, z - 0.024), (0.026, BAY, 0.05), M["wood_l"])
            for i in range(NROW):
                z = Z0 + i * STEP
                skip = TGT_ZONE if (sx == 1 and k == 4 and i == 2) else None
                fill_row(bm, sx, y0 + 0.09, y0 + BAY - 0.02, z, rng, M, skip)
            objs.append(obj_from_bm(bm, "Books_%s%02d" % (sname, k), mats, cols["Corridor"], bevel=(0.002, 2)))
    return objs


def build_shell(cols, M, mats):
    out = []
    Lm = Y_END - Y_START
    ymid = (Y_END + Y_START) / 2
    fl = mat_floor("Floor")
    out.append(make_obj("Floor", lambda bm: bm_quad(bm, 0, ymid, 3.5, Lm, 0.0, 0), [fl], cols["Corridor"]))
    ry0, ry1 = -6.6, Y_END - 0.45

    def rug(bm):
        yf0, yf1 = ry0 + 0.4, ry1 - 0.4
        yc, yl = (yf0 + yf1) / 2, yf1 - yf0
        bm_quad(bm, 0, yc, 1.12, yl, 0.006, 0)
        for sx in (-1, 1):
            bm_quad(bm, sx * 0.605, yc, 0.09, yl, 0.006, 1)
            bm_quad(bm, sx * 0.685, yc, 0.07, yl, 0.006, 2)
            bm_quad(bm, sx * 0.64, ry0 + 0.25, 0.16, 0.3, 0.006, 1)
            bm_quad(bm, sx * 0.64, ry1 - 0.25, 0.16, 0.3, 0.006, 1)
            bm_quad(bm, sx * 0.64, ry0 + 0.05, 0.16, 0.1, 0.006, 2)
            bm_quad(bm, sx * 0.64, ry1 - 0.05, 0.16, 0.1, 0.006, 2)
        for yy, h, mi in ((ry0 + 0.25, 0.3, 1), (ry1 - 0.25, 0.3, 1), (ry0 + 0.05, 0.1, 2), (ry1 - 0.05, 0.1, 2)):
            bm_quad(bm, 0, yy, 1.12, h, 0.006, mi)
    out.append(make_obj("Rug", rug, [bpy.data.materials["RugField"], bpy.data.materials["RugBorder"],
                                      bpy.data.materials["RugOuter"]], cols["Corridor"]))

    def ceil(bm):
        bm_quad(bm, 0, ymid, 3.5, Lm, CEIL, 0)
        bm_box(bm, (0, ymid, CEIL - 0.10), (0.2, Lm, 0.2), 1)
        y = Y_START + 0.6
        while y < Y_END:
            bm_box(bm, (0, y, CEIL - 0.07), (3.3, 0.14, 0.14), 1)
            y += 1.2
    out.append(make_obj("Ceiling", ceil, [bpy.data.materials["Plaster"], bpy.data.materials["Walnut"]], cols["Corridor"]))

    def walls(bm):
        bm_box(bm, (0, Y_START - 0.1, CEIL / 2), (3.5, 0.2, CEIL), 0)
        bm_box(bm, (0, Y_END + 0.1, CEIL / 2), (3.5, 0.2, CEIL), 1)
        bm_box(bm, (0, Y_END - 0.012, 0.46), (3.3, 0.02, 0.92), 0)
        bm_box(bm, (0, Y_END - 0.05, 0.925), (2.2, 0.16, 0.05), 0)
        Mw = Matrix.Translation((0, Y_END - 0.03, 0)) @ Matrix.Rotation(math.radians(90), 4, "X")
        bm_arch(bm, Mw, 0.95, 0.88, 2.45, 0)
        Mw2 = Matrix.Translation((0, Y_END - 0.06, 0)) @ Matrix.Rotation(math.radians(90), 4, "X")
        bm_arch(bm, Mw2, 0.84, 0.95, 2.45, 2)
        for x in (-0.42, 0.0, 0.42):
            bm_box(bm, (x, Y_END - 0.08, 1.70), (0.03, 0.03, 1.5), 0)
        for z in (1.45, 1.95):
            bm_box(bm, (0, Y_END - 0.08, z), (1.7, 0.03, 0.03), 0)
    win = mat_window("WindowGlow")
    out.append(make_obj("Walls", walls, [bpy.data.materials["Walnut"], bpy.data.materials["TealWall"], win],
                        cols["Corridor"], bevel=(0.003, 2)))
    return out


def mat_window(name):
    m, nt, b = new_mat(name)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    r = _ramp(nt, sep.outputs["Z"], [(0.0, C("#ffd79a")), (0.45, C("#ffb067")), (0.75, C("#e97a63")), (1.0, C("#6b4a7a"))], "EASE")
    nt.links.new(r.outputs["Color"], b.inputs["Emission Color"])
    setb(b, base=(0, 0, 0, 1), estr=5.0, rough=0.5)
    return m


def build_props(cols, M, mats):
    rng = random.Random(21)
    coll = cols["Props"]
    wm, bm_, gm = bpy.data.materials["Walnut"], bpy.data.materials["Brass"], bpy.data.materials["GoldFoil"]
    out = []

    # ---- library ladder hanging on the right-hand rail
    def ladder(bm):
        top = Vector((1.08, 0, 2.80))
        ang = math.radians(9)
        length = 2.98
        mid = top + Vector((-math.sin(ang) * length / 2, 0, -math.cos(ang) * length / 2 + 0.09))
        for oy in (-0.22, 0.22):
            Mx = (Matrix.Translation((mid.x, 8.3 + oy, mid.z)) @ Matrix.Rotation(ang, 4, "Y")
                  @ Matrix.Diagonal((0.05, 0.04, length, 1.0)))
            for f in _faces_of(bmesh.ops.create_cube(bm, size=1.0, matrix=Mx)["verts"]):
                f.material_index = 0
        for i in range(1, 9):
            z = 0.28 + i * 0.29
            x = 1.08 - math.tan(ang) * (2.80 - z)
            Mx = Matrix.Translation((x, 8.3, z)) @ Matrix.Rotation(math.radians(90), 4, "X")
            bm_cone(bm, Mx, 0.017, 0.017, 0.47, 0, 14, True, True)
        for oy in (-0.22, 0.22):
            Mx = Matrix.Translation((1.08, 8.3 + oy, 2.80)) @ Matrix.Rotation(math.radians(90), 4, "X")
            bm_cone(bm, Mx, 0.034, 0.034, 0.05, 1, 16, True, True)
        for oy in (-0.22, 0.22):
            bm_sphere(bm, Matrix.Translation((0.64, 8.3 + oy, 0.02)), 0.02, 1, 12, 8)
    out.append(make_obj("Ladder", ladder, [wm, bm_], coll, bevel=(0.002, 2)))

    # ---- velvet footstool on the left
    def stool(bm):
        bm_cone(bm, Matrix.Translation((0, 0, 0.2)), 0.24, 0.24, 0.14, 0, 32, False, True)
        bm_sphere(bm, Matrix.Translation((0, 0, 0.265)) @ Matrix.Diagonal((1.0, 1.0, 0.32, 1.0)), 0.245, 0)
        bm_sphere(bm, Matrix.Translation((0, 0, 0.343)), 0.016, 1, 12, 8)
        for a in range(4):
            an = math.radians(45 + 90 * a)
            bm_cone(bm, Matrix.Translation((0.17 * math.cos(an), 0.17 * math.sin(an), 0.075)), 0.016, 0.022, 0.13, 2, 12, True, True)
    out.append(make_obj("Stool", stool, [bpy.data.materials["Velvet"], gm, wm], coll, loc=(-0.66, 8.9, 0)))

    # ---- globe on top of the left case
    glob = mat_noise_mix("Globe", C("#1c4a5e"), C("#b08a52"), 5.0, 0.45, coat=0.6, coat_r=0.05)

    def globe(bm):
        bm_sphere(bm, Matrix.Translation((0, 0, 0.2)), 0.17, 0)
        Mx = Matrix.Translation((0, 0, 0.2)) @ Matrix.Rotation(math.radians(66.5), 4, "X")
        bm_cone(bm, Mx, 0.2, 0.2, 0.012, 1, 48, False, True)
        bm_cone(bm, Mx, 0.012, 0.012, 0.38, 1, 12, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.03)), 0.09, 0.05, 0.06, 2, 24, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.09)), 0.02, 0.02, 0.08, 2, 12, True, True)
    out.append(make_obj("Globe", globe, [glob, bm_, wm], coll, loc=(-(AISLE + DEPTH / 2), 3.9, TOP + 0.18)))

    # ---- vases, candlesticks, stacks on top of the cases
    def vase(bm):
        bm_cone(bm, Matrix.Translation((0, 0, 0.02)), 0.07, 0.05, 0.04, 0, 24, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.13)), 0.05, 0.10, 0.18, 0, 24, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.26)), 0.10, 0.05, 0.08, 0, 24, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.33)), 0.05, 0.07, 0.06, 0, 24, True, True)
    out.append(make_obj("Vase", vase, [mat_basic("VaseGlaze", C("#274a4d"), rough=0.15, coat=0.8, coat_r=0.03)], coll,
                        loc=(AISLE + DEPTH / 2, 6.4, TOP + 0.18)))
    out.append(make_obj("Vase", vase, [mat_basic("VaseGlaze2", C("#7a2a22"), rough=0.15, coat=0.8, coat_r=0.03)], coll,
                        loc=(-(AISLE + DEPTH / 2), 10.6, TOP + 0.18)))

    def candle(bm):
        bm_cone(bm, Matrix.Translation((0, 0, 0.01)), 0.045, 0.03, 0.02, 0, 20, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.13)), 0.012, 0.022, 0.22, 0, 20, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 0.26)), 0.025, 0.018, 0.04, 0, 20, True, True)
    for i, (x, y) in enumerate(((-(AISLE + DEPTH / 2) + 0.05, 8.3), (-(AISLE + DEPTH / 2) - 0.05, 8.55),
                                (AISLE + DEPTH / 2, 1.3), (AISLE + DEPTH / 2 - 0.02, 13.1))):
        out.append(make_obj("Candle%d" % i, candle, [bm_], coll, loc=(x, y, TOP + 0.18)))

    rng2 = random.Random(5)
    for i, (sx, y, n) in enumerate(((-1, 1.4, 5), (1, 9.9, 4), (-1, 12.6, 6), (1, 16.2, 4), (-1, 6.3, 3), (1, 2.9, 5))):
        bm = bmesh.new()
        add_stack(bm, sx, y, TOP + 0.18, rng2, M, 0.22, 0.3)
        out.append(obj_from_bm(bm, "TopStack%d" % i, mats, coll, bevel=(0.002, 2)))

    # ---- framed paintings on the upper wall
    def painting(bm):
        for dz in (-0.255, 0.255):
            bm_box(bm, (0, 0, dz), (0.05, 1.0, 0.05), 0)
        for dy in (-0.475, 0.475):
            bm_box(bm, (0, dy, 0), (0.05, 0.05, 0.46), 0)
        bm_box(bm, (-0.01, 0, 0), (0.012, 0.9, 0.46), 1)
    for i, (sx, y) in enumerate(((1, 1.0), (-1, 4.6), (1, 8.2), (-1, 11.8), (1, 15.4), (-1, 19.0), (1, 22.6), (-1, 26.2))):
        ob = make_obj("Painting%d" % i, painting, [gm, bpy.data.materials["Canvas"]], coll,
                      loc=(sx * (AISLE + DEPTH - 0.03), y, 3.24))
        if sx == -1:
            ob.rotation_euler = (0, 0, math.pi)
        out.append(ob)
    return out


def build_target(cols):
    """the book the cat knocks out + its neighbours + a glow light"""
    coll = cols["Props"]
    M = {"gold": 1, "label": 2, "pages": 3}
    glow = mat_book("TargetCloth", "#7a1420", False, glow=(1.0, 0.72, 0.3, 1.0))
    gold, label, pages = bpy.data.materials["GoldFoil"], bpy.data.materials["Label"], bpy.data.materials["Pages"]
    mats = [glow, gold, label, pages]
    out = {}
    # target: w h d, centre-y offset from TGT
    out["target"] = make_obj("TargetBook", lambda bm: book_geometry(bm, 0.046, 0.27, 0.20, 0, M, "full"),
                             mats, coll, bevel=(0.002, 2), loc=TGT)
    left = [(-0.0405, 0.034, 0.252, 0.19), (-0.0725, 0.030, 0.238, 0.2), (-0.104, 0.033, 0.262, 0.185),
            (-0.137, 0.032, 0.245, 0.2), (-0.1685, 0.030, 0.255, 0.19)]
    right = [(0.0385, 0.030, 0.236, 0.2), (0.0715, 0.036, 0.248, 0.19), (0.1075, 0.035, 0.24, 0.2), (0.143, 0.032, 0.258, 0.19)]
    covers = [bpy.data.materials["Book%02d" % i] for i in (3, 6, 10, 20, 7, 1, 15, 4, 12)]

    def plain(dy, w, h, d, mi):
        Mx = {"gold": 1, "label": 2, "pages": 3, "_rng": None}

        def fn(bm):
            vs, fs = bm_box(bm, (d / 2, 0, h / 2), (d, w, h), 0)
            for f in fs:
                if face_normal(f).z > 0.5:
                    f.material_index = 3
            for t in (0.14, 0.86):
                bm_box(bm, (-0.0012, 0, h * t), (0.0032, w * 0.84, 0.005), 1)
        return fn
    for i, (dy, w, h, d) in enumerate(left):
        out["L%d" % i] = make_obj("TgtL%d" % i, plain(dy, w, h, d, i), [covers[i], gold, label, pages], coll,
                                  bevel=(0.002, 2), loc=TGT + Vector((0, dy, 0)))
    for i, (dy, w, h, d) in enumerate(right):
        out["R%d" % i] = make_obj("TgtR%d" % i, plain(dy, w, h, d, i), [covers[i + 5], gold, label, pages], coll,
                                  bevel=(0.002, 2), loc=TGT + Vector((0, dy, 0)))
    # brass bookend holding the right-hand run
    def bookend(bm):
        bm_box(bm, (0.06, 0.003, 0.08), (0.12, 0.006, 0.16), 0)
        bm_box(bm, (0.06, -0.045, 0.0015), (0.12, 0.09, 0.003), 0)
    out["bookend"] = make_obj("Bookend", bookend, [bpy.data.materials["Brass"]], coll,
                              loc=TGT + Vector((0, 0.163, 0)))
    g = add_light("TargetGlow", "POINT", (AISLE - 0.22, TGT.y, TGT.z + 0.15), 0.0, (1.0, 0.72, 0.35), 0.08, False,
                  cols["Lights"], 4.0)
    out["glow"] = g
    return out


# ---------------------------------------------------------------- fixtures + lights
def build_fixtures(cols):
    coll = cols["Lights"]
    brass, frosted, bulb = bpy.data.materials["Brass"], bpy.data.materials["FrostedGlass"], bpy.data.materials["Bulb"]
    lights = []

    def pendant(bm):
        bm_cone(bm, Matrix.Translation((0, 0, 3.30)), 0.006, 0.006, 0.20, 0, 10, True, True)
        bm_cone(bm, Matrix.Translation((0, 0, 3.12)), 0.20, 0.055, 0.16, 0, 40, False, True)
        bm_cone(bm, Matrix.Translation((0, 0, 3.205)), 0.058, 0.05, 0.02, 0, 24, True, True)
        bm_sphere(bm, Matrix.Translation((0, 0, 3.065)), 0.038, 1, 16, 10)
    pend_me = None
    for k in range(NBAY):
        y = Y_A + (k + 0.5) * BAY
        if pend_me is None:
            ob = make_obj("Pendant", pendant, [brass, bulb], coll, loc=(0, y, 0))
            pend_me = ob.data
        else:
            ob = bpy.data.objects.new("Pendant", pend_me)
            ob.location = (0, y, 0)
            coll.objects.link(ob)
        lights.append(add_light("PendLight", "POINT", (0, y, 3.03), 120.0, (1.0, 0.76, 0.5), 0.07, True, coll, 16.0))

    def sconce(bm):
        bm_box(bm, (-0.006, 0, 0), (0.012, 0.06, 0.13), 0)
        Mx = Matrix.Translation((-0.065, 0, -0.03)) @ Matrix.Rotation(math.radians(90), 4, "Y")
        bm_cone(bm, Mx, 0.008, 0.008, 0.12, 0, 10, True, True)
        bm_sphere(bm, Matrix.Translation((-0.125, 0, -0.025)), 0.02, 0, 12, 8)
        bm_cone(bm, Matrix.Translation((-0.125, 0, 0.075)), 0.052, 0.052, 0.15, 1, 28, False, True)
        bm_cone(bm, Matrix.Translation((-0.125, 0, 0.153)), 0.056, 0.045, 0.012, 0, 28, True, True)
        bm_cone(bm, Matrix.Translation((-0.125, 0, -0.003)), 0.045, 0.056, 0.012, 0, 28, True, True)
    sc_me = None
    for k in range(0, NBAY + 1, 2):
        py = Y_A + k * BAY
        for sx in (1, -1):
            rot = math.pi if sx == -1 else 0.0
            loc = (sx * (AISLE - 0.036), py, 2.38)
            if sc_me is None:
                ob = make_obj("Sconce", sconce, [brass, frosted], coll, loc=loc)
                ob.rotation_euler = (0, 0, rot)
                sc_me = ob.data
            else:
                ob = bpy.data.objects.new("Sconce", sc_me)
                ob.location = loc
                ob.rotation_euler = (0, 0, rot)
                coll.objects.link(ob)
            lights.append(add_light("SconceLight", "POINT", (sx * (AISLE - 0.16), py, 2.45), 9.0, (1.0, 0.7, 0.42), 0.05, False, coll, 5.0))
    wl = add_light("WindowLight", "AREA", (0, Y_END - 0.12, 2.1), 650.0, (1.0, 0.8, 0.56), 0.2, True, coll, 60.0)
    wl.data.shape = "RECTANGLE"
    wl.data.size, wl.data.size_y = 1.6, 2.2
    wl.rotation_euler = (math.radians(-90), 0, 0)
    lights.append(wl)
    return lights


def add_light(name, kind, loc, energy, color, radius, shadow, coll, dist=None):
    ld = bpy.data.lights.new(name, kind)
    ld.energy = energy
    ld.color = color[:3]
    ld.use_shadow = shadow
    if kind in ("POINT", "SPOT"):
        ld.shadow_soft_size = radius
    if dist is not None:
        ld.use_custom_distance = True
        ld.cutoff_distance = dist
    ob = bpy.data.objects.new(name, ld)
    ob.location = loc
    coll.objects.link(ob)
    return ob


def build_fx(cols, n_motes=170, seed=3):
    rng = random.Random(seed)
    coll = cols["FX"]
    vol = bpy.data.materials.new("Haze")
    vol.use_nodes = True
    nt = vol.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    pv = nt.nodes.new("ShaderNodeVolumePrincipled")
    pv.inputs["Color"].default_value = (1.0, 0.93, 0.86, 1.0)
    pv.inputs["Density"].default_value = 0.016
    pv.inputs["Anisotropy"].default_value = 0.4
    nt.links.new(pv.outputs["Volume"], out.inputs["Volume"])
    Lm, ymid = Y_END - Y_START, (Y_END + Y_START) / 2
    bm = bmesh.new()
    bm_box(bm, (0, ymid, CEIL / 2), (3.4, Lm, CEIL), 0)
    vob = obj_from_bm(bm, "HazeVolume", [vol], coll)
    vob.display_type = "WIRE"
    try_set(vob, "visible_shadow", False)
    mm = bpy.data.materials["Mote"]
    bm = bmesh.new()
    bm_sphere(bm, Matrix.Identity(4), 0.0032, 0, 8, 6)
    me = bpy.data.meshes.new("Mote")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mm)
    motes = []
    for i in range(n_motes):
        ob = bpy.data.objects.new("Mote%03d" % i, me)
        ob.location = (rng.uniform(-1.05, 1.05), rng.uniform(-6.0, Y_END - 0.6), rng.uniform(0.15, 3.0))
        s = rng.uniform(0.6, 1.7)
        ob.scale = (s, s, s)
        try_set(ob, "visible_shadow", False)
        coll.objects.link(ob)
        motes.append(ob)
    return vob, motes


# ---------------------------------------------------------------- cat + rig
HEAD_PIVOT = Vector((0.0, -0.065, 0.255))
HEAD_Y = (0.035, -0.055)     # weight 0 at y>=0.035, 1 at y<=-0.055
HEAD_Z = (0.13, 0.27)        # weight 0 below z 0.13, 1 above 0.27


def cat_weights(me):
    n = len(me.vertices)
    co = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    y0, y1 = HEAD_Y
    z0, z1 = HEAD_Z

    def ss(a, b, x):
        t = np.clip((x - a) / (b - a), 0.0, 1.0)
        return t * t * (3 - 2 * t)
    wy = 1.0 - ss(y1, y0, co[:, 1])
    wz = ss(z0, z1, co[:, 2])
    return wy * wz


def build_cat(cols):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=CAT_GLB)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    for o in new:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    cat = meshes[0]
    for o in meshes[1:]:
        bpy.data.objects.remove(o, do_unlink=True)
    mw = cat.matrix_world.copy()
    cat.parent = None
    cat.data.transform(mw)
    cat.matrix_world = Matrix.Identity(4)
    for c in list(cat.users_collection):
        c.objects.unlink(cat)
    cols["Cat"].objects.link(cat)
    cat.name, cat.data.name = "Cat", "CatMesh"
    # bounds straight from the vertex data (bound_box is stale right after import)
    co = np.empty(len(cat.data.vertices) * 3, dtype=np.float32)
    cat.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    mn, mx = co.min(axis=0), co.max(axis=0)
    # scale about the origin, then move the bottom-centre of the bounds onto (0, 0, 0)
    T = (Matrix.Scale(CAT_SCALE, 4)
         @ Matrix.Translation((-(mn[0] + mx[0]) / 2, -(mn[1] + mx[1]) / 2, -mn[2])))
    cat.data.transform(T)
    for slot in cat.material_slots:
        m = slot.material
        if not m or not m.use_nodes:
            continue
        for n in m.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                for nm in ("Metallic", "Roughness"):
                    for l in list(n.inputs[nm].links):
                        m.node_tree.links.remove(l)
                setb(n, metal=0.0, rough=0.74, sheen=0.55, sheen_r=0.45, sheen_t=(1.0, 0.96, 0.9, 1.0), spec=0.3)
                try:
                    n.inputs["Subsurface Weight"].default_value = 0.0
                except Exception:
                    pass
    co = np.empty(len(cat.data.vertices) * 3, dtype=np.float32)
    cat.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    bounds = (Vector(co.min(axis=0)), Vector(co.max(axis=0)))
    # ---- rig
    arm = bpy.data.armatures.new("CatArm")
    rig = bpy.data.objects.new("CatRig", arm)
    cols["Cat"].objects.link(rig)
    prev_active = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    res = bpy.ops.object.mode_set(mode="EDIT")
    if "FINISHED" not in res or rig.mode != "EDIT":
        raise RuntimeError("could not enter armature edit mode: %s mode=%s" % (res, rig.mode))
    eb = arm.edit_bones
    root = eb.new("root")
    root.head, root.tail = (0, 0, 0), (0, 0.12, 0)
    root.use_deform = False
    hd = eb.new("head")
    hd.head, hd.tail = HEAD_PIVOT, HEAD_PIVOT + Vector((0, 0, 0.12))
    hd.parent = root
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.select_set(False)
    bpy.context.view_layer.objects.active = prev_active
    mod = cat.modifiers.new("Armature", "ARMATURE")
    mod.object = rig
    cat.parent = rig
    w = cat_weights(cat.data)
    vg = cat.vertex_groups.new(name="head")
    for b in range(1, 21):
        lo, val = (b - 1) / 20.0, b / 20.0
        idx = np.nonzero(w > lo)[0] if b == 20 else np.nonzero((w > lo) & (w <= val))[0]
        if len(idx):
            vg.add([int(i) for i in idx], float(w[idx].mean()), "REPLACE")
    return cat, rig, bounds


def set_head(rig, pitch=0.0, yaw=0.0, roll=0.0):
    """head rotation in cat-local space: pitch>0 looks up, yaw>0 turns to the cat's left, roll>0 tilts left"""
    pb = rig.pose.bones["head"]
    pb.rotation_mode = "QUATERNION"
    B = pb.bone.matrix_local.to_3x3()
    R = (Matrix.Rotation(yaw, 3, "Z") @ Matrix.Rotation(-pitch, 3, "X") @ Matrix.Rotation(roll, 3, "Y"))
    pb.rotation_quaternion = (B.inverted() @ R @ B).to_quaternion()


# ---------------------------------------------------------------- cameras
def build_cameras(cols):
    coll = cols["Cams"]
    camd = bpy.data.cameras.new("Cam")
    camd.sensor_width = 36.0
    camd.lens = 30.0
    camd.dof.use_dof = True
    camd.dof.aperture_fstop = 2.2
    camd.dof.aperture_blades = 7
    cam = bpy.data.objects.new("Cam", camd)
    coll.objects.link(cam)
    tgt = bpy.data.objects.new("CamTarget", None)
    foc = bpy.data.objects.new("Focus", None)
    coll.objects.link(tgt)
    coll.objects.link(foc)
    camd.dof.focus_object = foc
    con = cam.constraints.new("TRACK_TO")
    con.target = tgt
    con.track_axis = "TRACK_NEGATIVE_Z"
    con.up_axis = "UP_Y"
    bpy.context.scene.camera = cam
    fill = add_light("CamFill", "AREA", (0, 0, 0), 22.0, (1.0, 0.9, 0.78), 0.0, False, cols["Lights"])
    fill.data.shape = "DISK"
    fill.data.size = 1.6
    fill.parent = cam
    fill.location = (0.0, 0.25, 0.0)
    return cam, tgt, foc, fill


def aim(cam, tgt, foc, loc, look, focus=None, lens=None, fstop=None):
    cam.location = loc
    tgt.location = look
    foc.location = focus if focus is not None else look
    if lens is not None:
        cam.data.lens = lens
    if fstop is not None:
        cam.data.dof.aperture_fstop = fstop
    bpy.context.view_layer.update()


# ---------------------------------------------------------------- render setup
def setup_render(sc, samples=48, rx=1200, ry=1200):
    sc.render.engine = "BLENDER_EEVEE"
    r = sc.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = rx, ry, 100
    r.film_transparent = False
    r.use_motion_blur = True
    r.motion_blur_shutter = 0.45
    e = sc.eevee
    for k, v in (("taa_render_samples", samples), ("use_raytracing", True), ("ray_tracing_method", "SCREEN"),
                 ("use_shadows", True), ("shadow_ray_count", 2), ("shadow_step_count", 6),
                 ("use_volumetric_shadows", True), ("volumetric_tile_size", "4"), ("volumetric_samples", 64),
                 ("volumetric_start", 0.1), ("volumetric_end", 70.0), ("use_fast_gi", True),
                 ("light_threshold", 0.005), ("motion_blur_steps", 1)):
        try:
            setattr(e, k, v)
        except Exception as ex:
            print("[FA] eevee set failed", k, repr(ex)[:120])
    try:
        o = e.ray_tracing_options
        o.resolution_scale = "1"
        o.screen_trace_quality = 0.6
        o.screen_trace_thickness = 0.25
        o.trace_max_roughness = 0.6
        o.use_denoise = True
    except Exception as ex:
        print("[FA] rto failed", repr(ex)[:120])
    vs = sc.view_settings
    try:
        vs.view_transform = "AgX"
        vs.look = "AgX - Medium High Contrast"
    except Exception as ex:
        print("[FA] view failed", repr(ex)[:120])
    vs.exposure = 0.0
    vs.gamma = 1.0
    w = sc.world or bpy.data.worlds.new("World")
    sc.world = w
    w.use_nodes = True
    bg = w.node_tree.nodes.get("Background")
    bg.inputs[0].default_value = (0.02, 0.016, 0.013, 1.0)
    bg.inputs[1].default_value = 1.0
    try:
        if "FloorProbe" not in bpy.data.objects:
            bpy.ops.object.lightprobe_add(type="PLANE", location=(0, (Y_START + Y_END) / 2, 0.0035))
            pr = bpy.context.object
            pr.name = "FloorProbe"
            pr.scale = (1.7, (Y_END - Y_START) / 2, 1.0)
            for c in list(pr.users_collection):
                c.objects.unlink(pr)
            sc.collection.objects.link(pr)
    except Exception as ex:
        print("[FA] probe failed", repr(ex)[:160])


def setup_compositor(sc, bloom=0.22, threshold=1.3):
    try:
        ng = bpy.data.node_groups.new("FA_Comp", "CompositorNodeTree")
        ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        sc.compositing_node_group = ng
        rl = ng.nodes.new("CompositorNodeRLayers")
        rl.scene = sc
        gl = ng.nodes.new("CompositorNodeGlare")
        out = ng.nodes.new("NodeGroupOutput")
        chosen = None
        for t in ("Bloom", "Fog Glow", "BLOOM"):
            try:
                gl.inputs["Type"].default_value = t
                chosen = t
                break
            except Exception:
                continue
        for q in ("High", "Medium"):
            try:
                gl.inputs["Quality"].default_value = q
                break
            except Exception:
                continue
        gl.inputs["Threshold"].default_value = threshold
        gl.inputs["Strength"].default_value = bloom
        s = gl.inputs["Size"]
        s.default_value = 0.6 if (hasattr(s, "default_max") and s.default_max <= 1.0) else 7
        gl.location = (300, 0)
        out.location = (600, 0)
        ng.links.new(rl.outputs["Image"], gl.inputs["Image"])
        ng.links.new(gl.outputs["Image"], out.inputs[0])
        sc.render.use_compositing = True
        print("[FA] glare type:", chosen, "size:", s.default_value)
        return True
    except Exception as ex:
        print("[FA] compositor skipped", repr(ex)[:200])
        return False


def render_still(sc, path, rx=640, ry=640, samples=24, frame=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = rx, ry, 100
    sc.eevee.taa_render_samples = samples
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.filepath = path
    if frame is not None:
        sc.frame_set(frame)
    t = time.time()
    bpy.ops.render.render(write_still=True)
    return time.time() - t


def build_all(seed=7):
    sc, cols = reset_scene()
    M, mats = make_mats()
    build_frame(cols, M, mats)
    build_bays(cols, M, mats, seed)
    build_shell(cols, M, mats)
    build_props(cols, M, mats)
    build_fixtures(cols)
    build_fx(cols)
    tgt = build_target(cols)
    cat, rig, bounds = build_cat(cols)
    cam, tgt_e, foc, fill = build_cameras(cols)
    setup_render(sc)
    comp = setup_compositor(sc)
    return sc, cols, (cat, rig, bounds), (cam, tgt_e, foc, fill), comp, tgt
