"""Needle-branded Sundial model for the Sundial interactivity sample.

Run headless (Blender 4.5):
  blender --background --factory-startup --python build_sundial.py [-- --preview <dir>] [--skip-face]

Reads   source/sundial_original.glb    (the original sample model; the Sun mesh/material and node names are reused)
        source/logo_needle_lockup.svg  (Needle lockup: color symbol + wordmark, from the brand guide)
Writes  textures/dial_face.png/.jpg    (dial face, rendered from HTML with headless Edge)
        ../sundial.glb

A horizontal sundial at latitude LAT on the equinox:
  * the gnomon (Rod) points at the celestial pole: tilted LAT degrees up, towards north (-Y, the camera side)
  * the sun moves on a circle around that polar axis, 15 deg per hour (low in the morning/evening, high at noon)
  * the shadow of the polar rod on the dial has the azimuth  tan(theta) = sin(LAT) * tan(hour angle)

Node contract used by Sundial.unity's graph:
  Targets/SunPosition*          click targets (7..17 h). Their rotation = rotation of Center about the polar axis.
  Targets/SunPosition*/ShadowAngle_*   child 0: world rotation = yaw of the shadow for that hour
  Center/Sun                    Center is rotated by the graph (Slerp to the clicked target's rotation)
  ShadowPivot/Shadow            ShadowPivot is rotated by the graph (Slerp to the target's child 0 rotation)
  SunMain                       marker for the noon sun position
  Hint                          billboard label; the graph copies Camera.main's rotation onto it each frame
Coordinates: Blender (x, y, z) -> Unity (-x, z, -y). South (noon sun) is +Y, the camera looks from the north (-Y).
"""
import bpy, bmesh, math, os, sys, subprocess
from mathutils import Vector, Matrix, Quaternion

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_GLB = os.path.join(HERE, "source", "sundial_original.glb")
LOGO_SVG = os.path.join(HERE, "source", "logo_needle_lockup.svg")
TEX_DIR = os.path.join(HERE, "textures")
FACE_PNG = os.path.join(TEX_DIR, "dial_face.png")
PALETTE_PNG = os.path.join(TEX_DIR, "palette.png")
HINT_PNG = os.path.join(TEX_DIR, "hint.png")
OUT_GLB = os.path.join(HERE, "..", "sundial.glb")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
NUNITO = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts",
                      "NunitoSans-VariableFont_YTLC,opsz,wdth,wght.ttf")

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
PREVIEW_DIR = argv[argv.index("--preview") + 1] if "--preview" in argv else None
SKIP_FACE = "--skip-face" in argv
NO_EXPORT = "--no-export" in argv

# ---------------------------------------------------------------- brand palette (needle brand guide)
C = {
    "dark_green": "#74AF52", "green": "#99CC33", "light_green": "#D7DB0A",
    "teal": "#0BA398", "purple": "#826AED",
    "page": "#F0F4EF", "panel": "#FFFFFF", "info": "#DBEBE1",
    "ink": "#1A1A1A", "ink2": "#4A4E4A", "muted": "#767A76",
    "border": "#D9E2D7", "border_strong": "#C6D0C4",
    "charcoal": "#2B282A", "charcoal_light": "#40393B",
}
GRAD = ("#62D399", "#D7DB0A")  # brand gradient stops

# ---------------------------------------------------------------- layout (Blender units, dial radius 1)
FACE_Z = 0.16          # height of the dial face
FACE_R = 0.93          # radius of the printed face (texture covers this disc)
LAT = math.radians(52.0)    # latitude (northern Germany-ish)
HOURS = list(range(7, 18))  # clickable sun positions, 7:00 .. 17:00
PILL_R0, PILL_R1 = 0.80, 0.90
NUM_R = 0.715
ROD_R, ROD_LEN = 0.016, 0.53   # polar rod; its noon tip shadow lands on the hour ring
BALL_R = 0.038
SUN_R = 1.35                # radius of the sun circle around the polar axis
SHADOW_LEN = 0.885
PIVOT = Vector((0.0, 0.0, FACE_Z))           # rod foot = centre of the sun circle
AXIS = Vector((0.0, -math.cos(LAT), math.sin(LAT)))  # polar axis (points north and up)
# hint pill floating above the sun arc, turned towards the scene's default camera
HINT_W, HINT_H, HINT_T = 2.2, 0.275, 0.03
HINT_POS = Vector((0.0, 0.95, 1.62))
DEFAULT_CAMERA = Vector((-1.333, -4.998, 3.127))    # Sundial.unity Main Camera in sundial space (Blender axes)


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def srgb_to_lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hour_angle(hour):
    return math.radians((hour - 12) * 15)


def sun_dir(hour=None, H=None):
    """Equinox sun direction (Blender). Morning sun is east (-X), noon sun is south (+Y) at 90-LAT altitude."""
    H = hour_angle(hour) if H is None else H
    return Vector((math.sin(H), math.cos(H) * math.sin(LAT), math.cos(H) * math.cos(LAT)))


def shadow_angle(hour):
    """Azimuth of the polar rod's shadow, measured from north; negative (west, +X) in the morning."""
    H = hour_angle(hour)
    return math.atan2(math.sin(LAT) * math.sin(H), math.cos(H))


def shadow_dir(hour):
    """Unit vector (Blender XY) the rod shadow points to at this hour."""
    th = shadow_angle(hour)
    return Vector((-math.sin(th), -math.cos(th)))


def hour_label(h):
    return str(h if h <= 12 else h - 12)


# ---------------------------------------------------------------- dial face texture (HTML -> PNG via Edge)
def build_face_png():
    S = 2048
    s = (S / 2) / FACE_R          # px per unit
    cx = cy = S / 2

    def P(x, y):                  # Blender XY -> svg px (top view, +Y up)
        return cx + x * s, cy - y * s

    els = []
    # soft radial face
    els.append(f'<rect width="{S}" height="{S}" fill="{C["page"]}"/>')
    els.append(f'<circle cx="{cx}" cy="{cy}" r="{FACE_R * s}" fill="url(#face)"/>')
    # engraved inner edge
    els.append(f'<circle cx="{cx}" cy="{cy}" r="{0.912 * s}" fill="none" stroke="{C["border"]}" stroke-width="6"/>')

    # hour scale arcs (only where the shadow can go)
    a0, a1 = math.degrees(shadow_angle(HOURS[0] - 0.45)), math.degrees(shadow_angle(HOURS[-1] + 0.45))
    for r, w in ((0.775, 5), (0.925 - 0.008, 0)):
        if w == 0:
            continue
        pts = []
        for i in range(121):
            th = math.radians(a0 + (a1 - a0) * i / 120)
            pts.append(P(-math.sin(th) * r, -math.cos(th) * r))
        d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        els.append(f'<path d="{d}" fill="none" stroke="{C["border_strong"]}" stroke-width="{w}" stroke-linecap="round"/>')

    # quarter-hour ticks (whole hours get 3D pills)
    for q in range((HOURS[-1] - HOURS[0]) * 4 + 1):
        if q % 4 == 0:
            continue
        h = HOURS[0] + q / 4
        d = shadow_dir(h)
        r0, r1, w, col = (0.815, 0.885, 7, C["ink2"]) if q % 2 == 0 else (0.83, 0.87, 5, C["muted"])
        (x0, y0), (x1, y1) = P(*(d * r0)), P(*(d * r1))
        els.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" stroke="{col}" stroke-width="{w}" stroke-linecap="round"/>')

    # numerals, upright for the default camera
    for h in HOURS:
        x, y = P(*(shadow_dir(h) * NUM_R))
        col = C["dark_green"] if h == 12 else C["ink"]
        size = 0.098 * s if h == 12 else 0.082 * s
        els.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{col}" font-size="{size:.0f}" class="num">{hour_label(h)}</text>')

    # AM / PM micro labels
    for h, txt in ((9.5, "AM"), (14.5, "PM")):
        x, y = P(*(shadow_dir(h) * 0.42))
        els.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{C["muted"]}" font-size="{0.042 * s:.0f}" class="micro">{txt}</text>')

    # Needle lockup on the south half: the shadow never gets there and the rod leans away from it
    logo_w = 0.58 * s
    logo_h = logo_w * 154 / 509
    lx, ly = P(0, 0.65)
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{S}" height="{S}" viewBox="0 0 {S} {S}">
<defs><radialGradient id="face" cx="50%" cy="50%" r="50%">
<stop offset="0" stop-color="#F8FAF7"/><stop offset="0.8" stop-color="{C["page"]}"/><stop offset="1" stop-color="#E6ECE4"/>
</radialGradient></defs>
{chr(10).join(els)}
<image href="{os.path.basename(LOGO_SVG)}" x="{lx - logo_w / 2:.1f}" y="{ly - logo_h / 2:.1f}" width="{logo_w:.1f}" height="{logo_h:.1f}"/>
</svg>'''
    font_url = "file:///" + NUNITO.replace("\\", "/")
    html = f'''<!DOCTYPE html><html><head><style>
@font-face {{ font-family: "Nunito Sans"; src: url("{font_url}"); font-weight: 200 1000; }}
html, body {{ margin: 0; padding: 0; background: {C["page"]}; overflow: hidden; }}
.num {{ font-family: "Nunito Sans"; font-weight: 800; text-anchor: middle; dominant-baseline: central; }}
.micro {{ font-family: "Nunito Sans"; font-weight: 700; letter-spacing: 0.18em; text-anchor: middle; dominant-baseline: central; }}
</style></head><body>{svg}</body></html>'''
    render_html(html, S, S, FACE_PNG)


def render_html(html, w, h, out_png):
    html_path = os.path.join(HERE, "source", "_render.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    os.makedirs(TEX_DIR, exist_ok=True)
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                    "--allow-file-access-from-files", "--virtual-time-budget=3000",
                    f"--window-size={w},{h}", f"--screenshot={out_png}", "file:///" + html_path.replace("\\", "/")],
                   check=True, capture_output=True, timeout=120)
    os.remove(html_path)
    print("rendered", out_png)


def build_hint_png():
    """White pill label: gradient dot + 'Click a green sphere to move the sun'. Text is shrunk to fit if needed."""
    W, H = 2048, 256
    font_url = "file:///" + NUNITO.replace("\\", "/")
    html = f'''<!DOCTYPE html><html><head><style>
@font-face {{ font-family: "Nunito Sans"; src: url("{font_url}"); font-weight: 200 1000; }}
html, body {{ margin: 0; padding: 0; width: {W}px; height: {H}px; background: {C["panel"]}; overflow: hidden; }}
.row {{ position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 40px; }}
.dot {{ width: 92px; height: 92px; border-radius: 50%; flex: none;
        background: radial-gradient(circle at 35% 30%, #FFFFFF 0%, {GRAD[1]} 18%, {GRAD[0]} 100%); }}
.txt {{ font-family: "Nunito Sans"; font-weight: 700; font-size: 100px; color: {C["ink"]}; white-space: nowrap; }}
.txt b {{ font-weight: 900; color: {C["dark_green"]}; }}
</style></head><body><div class="row"><div class="dot"></div>
<div class="txt" id="t">Click a <b>green sphere</b> to move the sun</div></div>
<script>
  const t = document.getElementById("t"); let fs = 100;
  while (t.getBoundingClientRect().width + 132 > {W - H - 220} && fs > 40) {{ fs -= 2; t.style.fontSize = fs + "px"; }}
</script></body></html>'''
    render_html(html, W, H, HINT_PNG)


# ---------------------------------------------------------------- palette texture (16 px cells + gradient strip)
PAL_W, PAL_H, CELL = 256, 64, 16
PAL_CELLS = ["charcoal", "charcoal_light", "ink", "green", "dark_green", "light_green", "panel", "page",
             "info", "border_strong", "purple", "teal"]


def build_palette_png():
    px = [0.0] * (PAL_W * PAL_H * 4)

    def put(x, y, rgb):
        i = ((PAL_H - 1 - y) * PAL_W + x) * 4   # y from the top in image space
        px[i:i + 4] = [*rgb, 1.0]

    for idx, name in enumerate(PAL_CELLS):
        cx, cy = (idx % 8) * CELL, (idx // 8) * CELL
        rgb = hex_rgb(C[name])
        for y in range(cy, cy + CELL):
            for x in range(cx, cx + CELL):
                put(x, y, rgb)
    # right half: horizontal brand gradient GRAD[0] -> GRAD[1]
    g0, g1 = hex_rgb(GRAD[0]), hex_rgb(GRAD[1])
    for x in range(128, 256):
        t = (x - 128) / 127
        rgb = tuple(a + (b - a) * t for a, b in zip(g0, g1))
        for y in range(PAL_H):
            put(x, y, rgb)
    img = bpy.data.images.new("palette", PAL_W, PAL_H, alpha=False)
    img.colorspace_settings.name = "sRGB"
    img.pixels = px
    img.filepath_raw = PALETTE_PNG
    img.file_format = "PNG"
    img.save()
    return img


def pal_uv(name):
    idx = PAL_CELLS.index(name)
    cx, cy = (idx % 8) * CELL + CELL / 2, (idx // 8) * CELL + CELL / 2
    return Vector((cx / PAL_W, 1 - cy / PAL_H))


def grad_uv(t):
    t = max(0.0, min(1.0, t))
    return Vector(((128 + 4 + t * 119) / PAL_W, 0.5))


# ---------------------------------------------------------------- materials
def make_mat(name, image=None, rgba=None, blend=False, rough=0.6, metal=0.0, clamp=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if image is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.interpolation = "Closest" if clamp else "Linear"
        tex.extension = "EXTEND"
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    if rgba is not None:
        bsdf.inputs["Base Color"].default_value = (*[srgb_to_lin(c) for c in rgba[:3]], 1.0)
        bsdf.inputs["Alpha"].default_value = rgba[3]
    if blend:
        m.blend_method = "BLEND"
        if hasattr(m, "surface_render_method"):
            m.surface_render_method = "BLENDED"
    return m


def make_unlit_mat(name, image):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.type != "OUTPUT_MATERIAL":
            nt.nodes.remove(n)
    out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    bg = nt.nodes.new("ShaderNodeBackground")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "EXTEND"
    nt.links.new(tex.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    return m


# ---------------------------------------------------------------- mesh helpers
class MB:
    """Tiny mesh builder: bmesh + per-face material index + uv."""

    def __init__(self):
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.new("UVMap")

    def face(self, verts, mat, uvs):
        f = self.bm.faces.new(verts)
        f.material_index = mat
        for loop, uv in zip(f.loops, uvs):
            loop[self.uv].uv = uv
        return f

    def lathe(self, profile, segments, shade, mat_of, uv_of, cx=0.0, cy=0.0, z0=0.0, a0=0.0, a1=2 * math.pi):
        """Revolve a (r, z) profile. mat_of(i) / uv_of(i, r, z, x, y) choose material + uv per profile segment."""
        full = abs(a1 - a0 - 2 * math.pi) < 1e-6
        n = segments if full else segments + 1
        rings = []
        for (r, z) in profile:
            ring = []
            for k in range(n):
                a = a0 + (a1 - a0) * k / segments
                ring.append(self.bm.verts.new((cx + r * math.cos(a), cy + r * math.sin(a), z0 + z)))
            rings.append(ring)
        for i in range(len(profile) - 1):
            ra, rb = rings[i], rings[i + 1]
            for k in range(segments):
                k2 = (k + 1) % n
                quad = [ra[k], rb[k], rb[k2], ra[k2]]
                pr = [profile[i], profile[i + 1], profile[i + 1], profile[i]]
                if profile[i][0] < 1e-6:
                    quad, pr = [ra[k], rb[k], rb[k2]], pr[:3]
                elif profile[i + 1][0] < 1e-6:
                    quad, pr = [ra[k], rb[k], ra[k2]], [pr[0], pr[1], pr[3]]
                uvs = [uv_of(i, p[0], p[1], v.co.x, v.co.y) for v, p in zip(quad, pr)]
                f = self.face(quad, mat_of(i), uvs)
                f.smooth = shade(i)
        return rings

    def box(self, center, size, rot_z, mat, uv, bevel=0.0, bevel_segs=3):
        tmp = bmesh.new()
        bmesh.ops.create_cube(tmp, size=1.0)
        for v in tmp.verts:
            v.co = Vector((v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]))
        if bevel > 0:
            bmesh.ops.bevel(tmp, geom=list(tmp.edges), offset=bevel, segments=bevel_segs, affect="EDGES",
                            profile=0.5, clamp_overlap=True)
        mat_w = Matrix.Translation(center) @ Matrix.Rotation(rot_z, 4, "Z")
        vmap = {}
        for v in tmp.verts:
            vmap[v] = self.bm.verts.new(mat_w @ v.co)
        for f in tmp.faces:
            nf = self.face([vmap[v] for v in f.verts], mat, [uv] * len(f.verts))
            nf.smooth = True
        tmp.free()

    def sphere(self, center, radius, mat, uv, segs=24, rings=12):
        tmp = bmesh.new()
        bmesh.ops.create_uvsphere(tmp, u_segments=segs, v_segments=rings, radius=radius)
        vmap = {v: self.bm.verts.new(v.co + Vector(center)) for v in tmp.verts}
        for f in tmp.faces:
            nf = self.face([vmap[v] for v in f.verts], mat, [uv] * len(f.verts))
            nf.smooth = True
        tmp.free()

    def to_object(self, name, mats, existing=None, sharp_angle=None):
        me = bpy.data.meshes.new(name)
        bmesh.ops.remove_doubles(self.bm, verts=self.bm.verts, dist=1e-6)
        self.bm.to_mesh(me)
        self.bm.free()
        for m in mats:
            me.materials.append(m)
        if sharp_angle is not None:
            me.set_sharp_from_angle(angle=math.radians(sharp_angle))
        if existing is not None:
            old = existing.data
            existing.data = me
            if old.users == 0:
                bpy.data.meshes.remove(old)
            return existing
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        return ob


def arc_pts(cr, cz, rad, a0, a1, n):
    """Profile arc around (cr, cz), angles in degrees (0 = +r, 90 = +z)."""
    return [(cr + rad * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cz + rad * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


# ---------------------------------------------------------------- build
def main():
    if not SKIP_FACE or not os.path.exists(FACE_PNG):
        build_face_png()
    if not SKIP_FACE or not os.path.exists(HINT_PNG):
        build_hint_png()

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=SRC_GLB)
    ob = bpy.data.objects
    for m in bpy.data.materials:          # keep only "Sun" by name, free the other names
        if m.name != "Sun":
            m.name = "_old_" + m.name

    pal_img = build_palette_png()
    # store the face as JPEG in the glb (no alpha needed, ~4x smaller than the PNG)
    png = bpy.data.images.load(FACE_PNG)
    face_jpg = os.path.join(TEX_DIR, "dial_face.jpg")
    scn = bpy.context.scene
    scn.render.image_settings.file_format = "JPEG"
    scn.render.image_settings.quality = 92
    png.save_render(face_jpg, scene=scn)
    bpy.data.images.remove(png)
    face_img = bpy.data.images.load(face_jpg)
    face_img.name = "dial_face"
    m_pal = make_mat("Needle Palette", image=pal_img, rough=0.55, clamp=True)
    m_face = make_mat("Dial Face", image=face_img, rough=0.7)
    m_shadow = make_mat("Shadow", rgba=(*hex_rgb(C["ink"]), 0.62), blend=True, rough=1.0)

    # ---------------- SundialBase: plinth + dial body + face + hour pills + centre boss
    mb = MB()
    PAL, FACE = 0, 1
    lip_pts = arc_pts(0.955, FACE_Z + 0.008, 0.025, 180, 90, 4) + arc_pts(0.985, FACE_Z + 0.0055, 0.0275, 90, 0, 4)
    side_top = lip_pts[-1][1]
    body_profile = [(0.0, FACE_Z), (FACE_R, FACE_Z)] + lip_pts
    i_side = len(body_profile) - 1
    body_profile += [(1.0125, 0.085)]
    i_plinth = len(body_profile) - 1
    body_profile += [(1.0125, 0.075)] + arc_pts(1.08, 0.055, 0.02, 90, 0, 3) \
        + arc_pts(1.085, 0.015, 0.015, 0, -90, 3) + [(0.0, 0.0)]
    side_z0, side_z1 = 0.085, side_top

    def b_mat(i):
        return FACE if i < 1 else PAL

    def b_uv(i, r, z, x, y):
        if i < 1:
            return Vector((0.5 + x / (2 * FACE_R), 0.5 + y / (2 * FACE_R)))
        if i < i_side:
            return pal_uv("panel")
        if i < i_plinth:
            return grad_uv((z - side_z0) / (side_z1 - side_z0))
        return pal_uv("charcoal")

    mb.lathe(body_profile, 160, lambda i: i >= 1, b_mat, b_uv)

    # centre boss under the rod
    boss = [(0.0, FACE_Z + 0.07 * math.sin(math.radians(65)))] + arc_pts(0.0, FACE_Z, 0.07, 65, 0, 5)
    mb.lathe(boss, 48, lambda i: True, lambda i: PAL, lambda *a: pal_uv("charcoal_light"))

    # raised hour pills
    for h in HOURS:
        d = shadow_dir(h)
        r_mid = (PILL_R0 + PILL_R1) / 2
        noon = h == 12
        length = (PILL_R1 - PILL_R0) * (1.15 if noon else 1.0)
        width = 0.034 if noon else 0.026
        c = d * r_mid
        mb.box(Vector((c.x, c.y, FACE_Z + 0.006)), (width, length, 0.02), math.atan2(d.y, d.x) - math.pi / 2,
               PAL, pal_uv("green" if noon else "ink"), bevel=width * 0.48, bevel_segs=3)

    base = mb.to_object("SundialBase", [m_pal, m_face], existing=ob["SundialBase"], sharp_angle=40)
    base.location = (0, 0, 0)

    # ---------------- Rod: polar gnomon (slim pole + Needle light-green ball), built along +Z then tilted
    mb = MB()
    rod_profile = [(0.0, ROD_LEN), (ROD_R, ROD_LEN - 0.004), (ROD_R, 0.035), (ROD_R * 1.9, -0.01), (0.0, -0.01)]
    mb.lathe(rod_profile, 24, lambda i: True, lambda i: PAL, lambda *a: pal_uv("charcoal"))
    mb.sphere((0, 0, ROD_LEN + BALL_R * 0.75), BALL_R, PAL, pal_uv("light_green"), 32, 16)
    tilt = Matrix.Translation(PIVOT) @ Matrix.Rotation(math.pi / 2 - LAT, 4, "X")   # +Z -> AXIS
    bmesh.ops.transform(mb.bm, matrix=tilt, verts=mb.bm.verts)
    rod = mb.to_object("Rod", [m_pal], existing=ob["Rod"], sharp_angle=50)
    rod.location = (0, 0, 0)
    assert (tilt.to_3x3() @ Vector((0, 0, 1)) - AXIS).length < 1e-6

    # ---------------- Shadow: own pivot (vertical axis through the rod foot), points north (-Y) at noon
    pivot = bpy.data.objects.new("ShadowPivot", None)
    bpy.context.scene.collection.objects.link(pivot)
    mb = MB()
    z = FACE_Z + 0.0025
    w0, w1, tip = ROD_R * 1.3, ROD_R * 0.95, SHADOW_LEN
    verts = [mb.bm.verts.new(p) for p in ((-w0, 0, z), (-w1, -(tip - w1), z), (0, -tip, z), (w1, -(tip - w1), z), (w0, 0, z))]
    mb.face(verts, 0, [Vector((0, 0))] * 5)
    shadow = mb.to_object("Shadow", [m_shadow], existing=ob["Shadow"])
    shadow.parent = pivot
    shadow.matrix_parent_inverse.identity()
    shadow.location = (0, 0, 0)

    # ---------------- Center (rotates about the polar axis) with the original Sun at the noon position
    center = ob["Center"]
    center.location = PIVOT
    center.rotation_mode = "QUATERNION"
    center.rotation_quaternion = (1, 0, 0, 0)
    sun = ob["Sun"]
    sun.matrix_parent_inverse.identity()
    sun.location = sun_dir(12) * SUN_R
    ob["SunMain"].location = PIVOT + sun_dir(12) * SUN_R

    # ---------------- Sun positions: orbs coloured along the brand gradient (morning -> evening)
    # the original 9 targets keep their names (hours 8..16 by their old position); 7:00 and 17:00 are added
    by_hour = {}
    for o in [o for o in ob if o.name.startswith("SunPosition")]:
        k = round(math.degrees(math.atan2(o.location.x, o.location.y)) / 30)   # old layout: 30 deg per step
        by_hour[12 + k] = o
    targets_root = ob["Targets"]
    for h, name in ((7, "SunPosition.009"), (17, "SunPosition.010")):
        o = by_hour[12].copy()
        o.data = by_hour[12].data.copy()
        o.name = name
        bpy.context.scene.collection.objects.link(o)
        o.parent = targets_root
        by_hour[h] = o
    assert sorted(by_hour) == HOURS, sorted(by_hour)
    z_axis = Vector((0, 0, 1))
    for h, o in by_hour.items():
        o.matrix_parent_inverse.identity()
        o.location = PIVOT + sun_dir(h) * SUN_R
        o.rotation_mode = "QUATERNION"
        o.rotation_quaternion = Quaternion(AXIS, -hour_angle(h))      # Center rotation that brings the Sun here
        assert ((o.rotation_quaternion @ (sun_dir(12) * SUN_R)) + PIVOT - o.location).length < 1e-5
        tip = PIVOT + AXIS * ROD_LEN                                        # physical check of the hour line
        sd = sun_dir(h)
        hit = tip - sd * ((tip.z - FACE_Z) / sd.z)
        assert ((hit - PIVOT).to_2d().normalized() - shadow_dir(h)).length < 1e-5, h
        sa = bpy.data.objects.new(f"ShadowAngle_{h}", None)               # child 0: shadow yaw for this hour
        bpy.context.scene.collection.objects.link(sa)
        sa.parent = o
        sa.matrix_parent_inverse.identity()
        sa.rotation_mode = "QUATERNION"
        sa.rotation_quaternion = o.rotation_quaternion.inverted() @ Quaternion(z_axis, -shadow_angle(h))
        mb = MB()
        mb.sphere((0, 0, 0), 0.07, PAL, grad_uv((h - HOURS[0]) / (HOURS[-1] - HOURS[0])), 32, 16)
        mb.to_object(f"SunOrb_{h}", [m_pal], existing=o)

    # ---------------- Sun path: thin arc through the sun positions (not a click target)
    mb = MB()
    h_lo, h_hi = hour_angle(HOURS[0] - 0.5), hour_angle(HOURS[-1] + 0.5)
    segs, tsegs, tube = 96, 8, 0.0075
    grid = []
    for i in range(segs + 1):
        H = h_lo + (h_hi - h_lo) * i / segs
        rad = sun_dir(H=H)
        c = PIVOT + rad * SUN_R
        row = []
        for j in range(tsegs):
            b = 2 * math.pi * j / tsegs
            row.append(mb.bm.verts.new(c + tube * (math.cos(b) * rad + math.sin(b) * AXIS)))
        grid.append(row)
    for i in range(segs):
        for j in range(tsegs):
            q = [grid[i][j], grid[i + 1][j], grid[i + 1][(j + 1) % tsegs], grid[i][(j + 1) % tsegs]]
            f = mb.face(q, PAL, [pal_uv("panel")] * 4)
            f.smooth = True
    # rounded caps
    for H in (h_lo, h_hi):
        mb.sphere(PIVOT + sun_dir(H=H) * SUN_R, tube * 1.9, PAL, pal_uv("panel"), 12, 6)
    mb.to_object("SunPath", [m_pal])

    # ---------------- Hint: thin pill slab, text texture on the front.
    # The front faces +Y (= Unity -Z), so with identity rotation it reads correctly for a camera looking along
    # Unity +Z: the graph sets Hint.rotation = Camera.main.rotation every frame (billboard). The static rotation
    # below faces the scene's default camera for viewers without interactivity.
    hint_img = bpy.data.images.load(HINT_PNG)
    hint_img.name = "hint"
    m_hint = make_unlit_mat("Hint", hint_img)          # exported as KHR_materials_unlit: readable from any light
    mb = MB()
    r = HINT_H / 2
    outline = []                                   # CCW in (x, z) -> this winding faces -Y, front uses it reversed
    for cx, a0 in ((HINT_W / 2 - r, -90), (-(HINT_W / 2 - r), 90)):
        for k in range(17):
            a = math.radians(a0 + 180 * k / 16)
            outline.append((cx + r * math.cos(a), r * math.sin(a)))
    front = [mb.bm.verts.new((x, HINT_T / 2, z)) for x, z in outline]
    back = [mb.bm.verts.new((x, -HINT_T / 2, z)) for x, z in outline]
    # seen from +Y, screen-right is -X: u runs towards -X
    mb.face(front[::-1], 1, [Vector(((HINT_W / 2 - x) / HINT_W, (z + HINT_H / 2) / HINT_H)) for x, z in outline[::-1]])
    mb.face(back, 0, [pal_uv("panel")] * len(back))
    n = len(outline)
    for i in range(n):
        j = (i + 1) % n
        f = mb.face([back[i], back[j], front[j], front[i]], 0, [pal_uv("border_strong")] * 4)
        f.smooth = True
    hint = mb.to_object("Hint", [m_pal, m_hint], sharp_angle=60)
    hint.location = HINT_POS
    hint.rotation_mode = "QUATERNION"
    hint.rotation_quaternion = (DEFAULT_CAMERA - HINT_POS).to_track_quat("Y", "Z")

    # ---------------- clean up unused data from the source file
    for m in list(bpy.data.materials):
        if m.users == 0:
            bpy.data.materials.remove(m)
    for me in list(bpy.data.meshes):
        if me.users == 0:
            bpy.data.meshes.remove(me)
    for im in list(bpy.data.images):
        if im.users == 0:
            bpy.data.images.remove(im)

    for o in bpy.data.objects:
        print("OBJ", o.name, "parent=", o.parent.name if o.parent else None,
              "mats=", [m.name for m in o.data.materials] if o.type == "MESH" else "",
              "verts=", len(o.data.vertices) if o.type == "MESH" else "")

    if PREVIEW_DIR:
        render_previews(PREVIEW_DIR)

    if NO_EXPORT:
        return
    bpy.ops.export_scene.gltf(filepath=os.path.abspath(OUT_GLB), export_format="GLB", export_yup=True,
                              export_apply=True, export_animations=False, export_image_format="AUTO",
                              export_extras=False, export_lights=False, export_cameras=False)
    print("exported", os.path.abspath(OUT_GLB), os.path.getsize(OUT_GLB))


def render_previews(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    scn = bpy.context.scene
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scn.render.engine = eng
            break
        except TypeError:
            continue
    scn.render.resolution_x, scn.render.resolution_y = 1280, 800
    scn.render.image_settings.file_format = "PNG"
    scn.view_settings.view_transform = "Standard"
    scn.render.film_transparent = False
    world = bpy.data.worlds.new("w")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.36, 0.34, 0.33, 1)
    bg.inputs["Strength"].default_value = 0.9
    scn.world = world
    sun = bpy.data.objects.new("key", bpy.data.lights.new("key", "SUN"))
    sun.data.energy = 3.0
    sun.rotation_euler = (math.radians(40), 0, math.radians(200))
    scn.collection.objects.link(sun)
    try:
        scn.eevee.use_shadows = True
    except Exception:
        pass
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scn.collection.objects.link(cam)
    scn.camera = cam
    views = {"front": (Vector((-1.2, -4.3, 3.2)), Vector((0, 0, 0.3))),
             "top": (Vector((0, -0.01, 4.8)), Vector((0, 0, 0))),
             "close": (Vector((0.6, -1.9, 1.3)), Vector((0, 0.1, 0.2)))}
    for name, (pos, look) in views.items():
        cam.location = pos
        cam.rotation_euler = (look - pos).to_track_quat("-Z", "Y").to_euler()
        cam.data.lens = 40
        scn.render.filepath = os.path.join(out_dir, f"sundial_{name}.png")
        bpy.ops.render.render(write_still=True)
    for o in (sun, cam):
        bpy.data.objects.remove(o)


main()
