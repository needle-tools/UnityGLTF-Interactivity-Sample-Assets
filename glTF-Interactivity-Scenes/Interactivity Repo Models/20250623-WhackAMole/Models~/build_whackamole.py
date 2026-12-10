"""Cozy, Needle-branded look for the WhackAMole interactivity sample.

Run headless (Blender 4.5):
  blender --background --factory-startup --python build_whackamole.py [-- --preview <dir>] [--skip-html] [--no-export]

Reads   source/WhackAMole_original.glb   (the original mole; node names / hierarchy / TRS are kept 1:1)
        source/logo_needle_lockup.svg    (Needle lockup: color symbol + wordmark, from the brand guide)
Writes  textures/mole_atlas.jpg          (baked fur / skin / soil + 4 colour cells for the glossy parts)
        textures/lawn.jpg, soil.jpg (tiles horizontally), garden_palette.png, sign.png (HTML via headless Edge)
        ../WhackAMole.glb                (the mole: 2 materials "Mole" (fur, sheen) + "Mole Gloss", one shared texture)
        ../WhackAMole_Garden.glb         (the static diorama: lawn slab, picket fence, decor, Needle sign)

Node contract of WhackAMole.glb (used by the prefab, the animator clips and the graph -- do not rename):
  Mole (EyeLeft, EyeRight, HandLeft, HandRight, Mouth), Hill (HillTransition)
Spawning (Mole.asset graph + WhackAMole.unity): the field x [-0.6, 0.6] m, z [-0.4, 0.4] m is split into 4 x 2 cells,
one mole instance (root scale 0.025) per cell, placed at the cell centre (CELL_X / CELL_Z). At Start the graph stores that
localPosition as graph variable "home" and spawns at home + random(+-JITTER_X, 0, +-JITTER_Z), so two moles are always
>= 2 * MOLE_GAP apart. Keep these numbers in sync with the graph's Random.Range values and the scene positions.
So the garden lawn is perfectly flat at y = 0 over that square (+ hill radius) and all decor stays outside it.
Coordinates: Blender (x, y, z) -> Unity (-x, z, -y). The garden is modelled facing Blender +Y and then turned 180 deg,
so its front (sign, open side) faces glTF/Unity +Z, the glTF front; the moles (rotated 180 deg in the scene) face +Z too.
Main Camera: Unity (0.30, 1.50, 2.48) looking at (0, 0.04, -0.10).
"""
import bpy, bmesh, math, os, sys, subprocess, random
import numpy as np
from mathutils import Vector, Matrix, Quaternion

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_GLB = os.path.join(HERE, "source", "WhackAMole_original.glb")
LOGO_SVG = os.path.join(HERE, "source", "logo_needle_lockup.svg")
TEX_DIR = os.path.join(HERE, "textures")
MOLE_JPG = os.path.join(TEX_DIR, "mole_atlas.jpg")
LAWN_JPG = os.path.join(TEX_DIR, "lawn.jpg")
PAL_PNG = os.path.join(TEX_DIR, "garden_palette.png")
SOIL_JPG = os.path.join(TEX_DIR, "soil.jpg")
SIGN_PNG = os.path.join(TEX_DIR, "sign.png")
OUT_MOLE = os.path.join(HERE, "..", "WhackAMole.glb")
OUT_GARDEN = os.path.join(HERE, "..", "WhackAMole_Garden.glb")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
NUNITO = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts",
                      "NunitoSans-VariableFont_YTLC,opsz,wdth,wght.ttf")

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
PREVIEW_DIR = argv[argv.index("--preview") + 1] if "--preview" in argv else None
SKIP_HTML = "--skip-html" in argv
NO_EXPORT = "--no-export" in argv

# ---------------------------------------------------------------- brand palette (needle brand guide)
C = {
    "dark_green": "#74AF52", "green": "#99CC33", "light_green": "#D7DB0A",
    "teal": "#0BA398", "purple": "#826AED",
    "page": "#F0F4EF", "panel": "#FFFFFF", "info": "#DBEBE1",
    "ink": "#1A1A1A", "ink2": "#4A4E4A", "muted": "#767A76",
    "border": "#D9E2D7", "border_strong": "#C6D0C4",
    "charcoal": "#2B282A", "charcoal_light": "#40393B",
    # named brand gradients, used as cozy accents
    "lavender": "#CAB3ED", "coral": "#FE5A46", "coral_light": "#FEAC8B", "sand": "#F6DDBB", "rose": "#EF8E89",
}
GRAD = ("#62D399", "#D7DB0A")  # brand gradient stops

# ---------------------------------------------------------------- layout (metres, Blender axes)
MOLE_GAP = 0.075             # half the minimum distance between two moles
CELL_W, CELL_D = (1.2 + 2 * MOLE_GAP) / 4, (0.8 + 2 * MOLE_GAP) / 2
CELL_X = [-1.5 * CELL_W, -0.5 * CELL_W, 0.5 * CELL_W, 1.5 * CELL_W]   # Unity x of the cell centres
CELL_Z = [-0.5 * CELL_D, 0.5 * CELL_D]                                 # Unity z (back row, front row)
JITTER_X, JITTER_Z = CELL_W / 2 - MOLE_GAP, CELL_D / 2 - MOLE_GAP     # 0.09375, 0.1625
FIELD_X = 0.60 + 0.06        # graph: moles spawn in x +-0.60 (left/right), hill radius ~0.054 -> keep flat & free
FIELD_Y = 0.40 + 0.06        #        and z +-0.40 (depth)
SLAB_X = 0.92                # lawn half width
SLAB_Y0, SLAB_Y1 = -0.88, 0.70   # back / front edge of the lawn
SLAB_R = 0.14                # corner radius
SLAB_H = 0.11                # soil thickness below the lawn
FENCE_X, FENCE_Y = 0.80, -0.60   # side fences at +-FENCE_X, back fence at FENCE_Y
FENCE_FRONT = 0.22           # side fences end here (front stays open towards the camera)
SIGN_Y = -0.76
LAWN_BOX = (-0.96, -1.05, 0.96, 0.87)   # lawn texture covers this x0, y0, x1, y1 (square)


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def srgb_to_lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def lin_rgb(h):
    return tuple(srgb_to_lin(c) for c in hex_rgb(h))


# ---------------------------------------------------------------- numpy noise helpers (textures)
def vnoise(h, w, cells, rng, wrap=False):
    """Smooth value noise in [0,1], `cells` lattice cells across the width. wrap: seamless left/right."""
    ch = max(1, int(round(cells * h / w)))
    g = rng.random((ch + 2, cells + 2))
    if wrap:
        g[:, cells:cells + 2] = g[:, 0:2]
    ys = np.linspace(0, ch, h, endpoint=False)
    xs = np.linspace(0, cells, w, endpoint=False)
    yi, xi = ys.astype(int), xs.astype(int)
    fy, fx = ys - yi, xs - xi
    fy, fx = fy * fy * (3 - 2 * fy), fx * fx * (3 - 2 * fx)
    a = g[yi][:, xi]
    b = g[yi][:, xi + 1]
    c = g[yi + 1][:, xi]
    d = g[yi + 1][:, xi + 1]
    fx, fy = fx[None, :], fy[:, None]
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def fbm(h, w, cells, octaves, rng, gain=0.5, wrap=False):
    out, amp, tot = np.zeros((h, w)), 1.0, 0.0
    for o in range(octaves):
        out += vnoise(h, w, cells * 2 ** o, rng, wrap) * amp
        tot += amp
        amp *= gain
    return out / tot


def smooth(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def save_np_image(arr, path, name, fmt="PNG", quality=90):
    """arr: HxWx3 sRGB floats, row 0 = top of the image."""
    h, w = arr.shape[:2]
    img = bpy.data.images.new(name, w, h, alpha=False)
    img.colorspace_settings.name = "sRGB"
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = np.clip(arr[::-1], 0, 1)
    img.pixels.foreach_set(rgba.ravel())
    save_image(img, path, fmt, quality)
    return img


def save_image(img, path, fmt, quality=90):
    scn = bpy.context.scene
    scn.view_settings.view_transform = "Standard"
    scn.view_settings.look = "None"
    scn.render.image_settings.file_format = fmt
    scn.render.image_settings.color_mode = "RGB"
    if fmt == "JPEG":
        scn.render.image_settings.quality = quality
    else:
        scn.render.image_settings.compression = 100
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save_render(path, scene=scn)
    print("saved", path, os.path.getsize(path))


# ---------------------------------------------------------------- HTML -> PNG (headless Edge)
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


SIGN_W, SIGN_H = 0.50, 0.215          # printed face of the sign board (metres)
SIGN_PX = (1280, int(1280 * SIGN_H / SIGN_W))


def build_sign_png():
    """White panel: colour Needle lockup, game title and a small hint. Lockup untouched, with clear space."""
    W, H = SIGN_PX
    font_url = "file:///" + NUNITO.replace("\\", "/")
    html = f'''<!DOCTYPE html><html><head><style>
@font-face {{ font-family: "Nunito Sans"; src: url("{font_url}"); font-weight: 200 1000; }}
html, body {{ margin: 0; padding: 0; width: {W}px; height: {H}px; background: {C["panel"]}; overflow: hidden; }}
.wrap {{ position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }}
.logo {{ height: 118px; margin-bottom: 26px; }}
.title {{ font-family: "Nunito Sans"; font-weight: 900; font-size: 150px; line-height: 1; color: {C["ink"]};
          letter-spacing: -0.01em; white-space: nowrap; }}
.title span {{ color: {C["dark_green"]}; }}
.hint {{ margin-top: 30px; display: flex; align-items: center; gap: 22px; font-family: "Nunito Sans"; font-weight: 800;
         font-size: 40px; letter-spacing: 0.22em; color: {C["ink2"]}; text-transform: uppercase; }}
.dot {{ width: 30px; height: 30px; border-radius: 50%; background: linear-gradient(90deg, {GRAD[0]}, {GRAD[1]}); }}
.edge {{ position: absolute; inset: 14px; border: 5px solid {C["border"]}; border-radius: 30px; }}
</style></head><body><div class="edge"></div><div class="wrap">
<img class="logo" src="{os.path.basename(LOGO_SVG)}">
<div class="title">Whack<span>-a-</span>Mole</div>
<div class="hint"><div class="dot"></div>Click the moles<div class="dot"></div></div>
</div></body></html>'''
    render_html(html, W, H, SIGN_PNG)


# ---------------------------------------------------------------- garden palette texture (cells + wood)
PAL_W = PAL_H = 512
CELL = 32
PAL_CELLS = ["panel", "page", "dark_green", "green", "light_green", "purple", "lavender", "coral",
             "coral_light", "sand", "cream", "stone1", "stone2", "stone3", "charcoal_light", "grass_dark",
             "teal", "rose", "border", "leaf"]
EXTRA = {"cream": "#F6EEDD", "stone1": "#BDB6AA", "stone2": "#A39C90", "stone3": "#D6D1C6",
         "grass_dark": "#5E9A3E", "leaf": "#6BAA45"}
REGIONS = {"wood": (0, 256, 512, 384), "wood_dark": (0, 384, 512, 512)}
SOIL_LIP = 0.16      # top part of the soil texture is the grass lip
SOIL_TILE = 0.25     # metres of slab edge per horizontal repeat of soil.jpg


def col(name):
    return C.get(name) or EXTRA[name]


def build_palette_png():
    rng = np.random.default_rng(7)
    img = np.zeros((PAL_H, PAL_W, 3))
    for i, name in enumerate(PAL_CELLS):
        x, y = (i % 16) * CELL, (i // 16) * CELL
        img[y:y + CELL, x:x + CELL] = hex_rgb(col(name))
    # wood strips: horizontal grain
    for reg, base in (("wood", "#D9A86C"), ("wood_dark", "#A8703F")):
        x0, y0, x1, y1 = REGIONS[reg]
        h, w = y1 - y0, x1 - x0
        nn = fbm(h, w, 6, 3, rng)
        yy = np.linspace(0, 1, h)[:, None]
        grain = 0.5 + 0.5 * np.sin((yy * 60 + nn * 9) * math.pi)
        fine = vnoise(h, w, 3, rng) * 0.5 + fbm(h, w, 120, 2, rng) * 0.5
        shade = 0.86 + 0.12 * grain + 0.06 * (fine - 0.5)
        img[y0:y1, x0:x1] = np.array(hex_rgb(base))[None, None] * shade[..., None]
    return save_np_image(img, PAL_PNG, "garden_palette", "PNG")


def build_soil_jpg():
    """Slab side: grass lip on top, warm layered soil below, small pebbles. Seamless left/right (REPEAT)."""
    rng = np.random.default_rng(9)
    h, w = 256, 512
    t = np.linspace(0, 1, h)[:, None] * np.ones((1, w))
    n = fbm(h, w, 6, 4, rng, wrap=True)
    lip = t < SOIL_LIP + (fbm(h, w, 16, 2, rng, wrap=True) - 0.5) * 0.08
    soil_top, soil_bot = np.array(hex_rgb("#8A5D38")), np.array(hex_rgb("#5A3B24"))
    soil = soil_top[None, None] * (1 - t[..., None]) + soil_bot[None, None] * t[..., None]
    layers = 0.92 + 0.08 * np.sin(t * 38 + n * 6)
    soil = soil * (layers * (0.85 + 0.3 * n))[..., None]
    peb = vnoise(h, w, 48, rng, wrap=True) > 0.84
    soil[peb] = soil[peb] * 0.6 + np.array(hex_rgb("#C9B79C")) * 0.4
    grass = np.array(hex_rgb("#7DB84A"))[None, None] * (0.85 + 0.3 * fbm(h, w, 32, 2, rng, wrap=True))[..., None]
    img = np.where(lip[..., None], grass, soil)
    return save_np_image(img, SOIL_JPG, "soil_tmp", "JPEG", 88)


def soil_uv(s, t):
    """s: metres along the slab edge (repeats), t: 0 = lawn edge .. 1 = bottom."""
    return Vector((s / SOIL_TILE, 1 - (0.02 + 0.96 * min(max(t, 0.0), 1.0))))


def pal_uv(name):
    i = PAL_CELLS.index(name)
    cx, cy = (i % 16) * CELL + CELL / 2, (i // 16) * CELL + CELL / 2
    return Vector((cx / PAL_W, 1 - cy / PAL_H))


def region_uv(reg, s, t):
    x0, y0, x1, y1 = REGIONS[reg]
    s, t = min(max(s, 0.01), 0.99), min(max(t, 0.01), 0.99)
    return Vector(((x0 + s * (x1 - x0)) / PAL_W, 1 - (y0 + t * (y1 - y0)) / PAL_H))


# ---------------------------------------------------------------- mesh helpers (as in build_sundial.py)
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

    def lathe(self, profile, segments, mat, uv_of, center=(0, 0, 0), rot=None, smooth=True):
        """Revolve an (r, z) profile around local +Z; uv_of(i, r, z) -> uv. rot: Matrix (3x3) applied before center."""
        rot = rot or Matrix.Identity(3)
        c = Vector(center)
        rings = []
        for (r, z) in profile:
            rings.append([self.bm.verts.new(c + rot @ Vector((r * math.cos(2 * math.pi * k / segments),
                                                                  r * math.sin(2 * math.pi * k / segments), z)))
                          for k in range(segments)])
        for i in range(len(profile) - 1):
            ra, rb = rings[i], rings[i + 1]
            for k in range(segments):
                k2 = (k + 1) % segments
                quad, pr = [ra[k], ra[k2], rb[k2], rb[k]], [profile[i], profile[i], profile[i + 1], profile[i + 1]]
                if profile[i][0] < 1e-6:
                    quad, pr = [ra[k], rb[k2], rb[k]], [pr[0], pr[2], pr[3]]
                elif profile[i + 1][0] < 1e-6:
                    quad, pr = [ra[k], ra[k2], rb[k]], pr[:3]
                if profile[i][1] > profile[i + 1][1]:       # keep normals outward for profiles going down
                    quad, pr = quad[::-1], pr[::-1]
                f = self.face(quad, mat, [uv_of(i, p[0], p[1]) for p in pr])
                f.smooth = smooth
        return rings

    def box(self, center, size, rot, mat, uv=None, bevel=0.0, bevel_segs=2, uv_fn=None):
        """Box of `size`; rot: Matrix(3x3). uv_fn(local_co) -> uv (local co in box space), else constant uv."""
        tmp = bmesh.new()
        bmesh.ops.create_cube(tmp, size=1.0)
        for v in tmp.verts:
            v.co = Vector((v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]))
        if bevel > 0:
            bmesh.ops.bevel(tmp, geom=list(tmp.edges), offset=bevel, segments=bevel_segs, affect="EDGES",
                            profile=0.5, clamp_overlap=True)
        m = Matrix.Translation(center) @ rot.to_4x4()
        vmap = {v: self.bm.verts.new(m @ v.co) for v in tmp.verts}
        for f in tmp.faces:
            uvs = [uv_fn(v.co) if uv_fn else uv for v in f.verts]
            nf = self.face([vmap[v] for v in f.verts], mat, uvs)
            nf.smooth = bevel > 0
        tmp.free()

    def sphere(self, center, radius, mat, uv, segs=16, rings=8, scale=(1, 1, 1), rot=None, jitter=0.0, rng=None):
        tmp = bmesh.new()
        bmesh.ops.create_uvsphere(tmp, u_segments=segs, v_segments=rings, radius=radius)
        rot = rot or Matrix.Identity(3)
        vmap = {}
        for v in tmp.verts:
            co = Vector((v.co.x * scale[0], v.co.y * scale[1], v.co.z * scale[2]))
            if jitter and rng:
                co *= 1 + (rng.random() - 0.5) * jitter
            vmap[v] = self.bm.verts.new(Vector(center) + rot @ co)
        for f in tmp.faces:
            nf = self.face([vmap[v] for v in f.verts], mat, [uv] * len(f.verts))
            nf.smooth = True
        tmp.free()

    def ico(self, center, radius, mat, uv, scale=(1, 1, 1), rot=None, jitter=0.25, rng=None, subdiv=2):
        tmp = bmesh.new()
        bmesh.ops.create_icosphere(tmp, subdivisions=subdiv, radius=radius)
        rot = rot or Matrix.Identity(3)
        vmap = {}
        for v in tmp.verts:
            co = v.co * (1 + (rng.random() - 0.5) * jitter if rng else 1)
            co = Vector((co.x * scale[0], co.y * scale[1], co.z * scale[2]))
            vmap[v] = self.bm.verts.new(Vector(center) + rot @ co)
        for f in tmp.faces:
            nf = self.face([vmap[v] for v in f.verts], mat, [uv] * 3)
            nf.smooth = True
        tmp.free()

    def to_object(self, name, mats, sharp_angle=None, merge=True):
        me = bpy.data.meshes.new(name)
        if merge:
            bmesh.ops.remove_doubles(self.bm, verts=self.bm.verts, dist=1e-6)
        self.bm.to_mesh(me)
        self.bm.free()
        for m in mats:
            me.materials.append(m)
        if sharp_angle is not None:
            me.set_sharp_from_angle(angle=math.radians(sharp_angle))
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        return ob


def make_mat(name, image=None, rgba=None, rough=0.6, metal=0.0, closest=False, sheen=None, repeat=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if image is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.interpolation = "Closest" if closest else "Linear"
        tex.extension = "REPEAT" if repeat else "EXTEND"
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    if rgba is not None:
        bsdf.inputs["Base Color"].default_value = (*[srgb_to_lin(c) for c in rgba[:3]], 1.0)
    if sheen is not None:
        bsdf.inputs["Sheen Weight"].default_value = sheen[0]
        bsdf.inputs["Sheen Roughness"].default_value = sheen[1]
        bsdf.inputs["Sheen Tint"].default_value = (1, 1, 1, 1)
    return m


def clean_unused():
    for coll in (bpy.data.materials, bpy.data.meshes, bpy.data.images):
        for d in list(coll):
            if d.users == 0:
                coll.remove(d)


def export_glb(path, objects, vertex_color="NONE"):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objects:
        o.select_set(True)
    kw = dict(filepath=os.path.abspath(path), export_format="GLB", export_yup=True, use_selection=True,
              export_apply=False, export_animations=False, export_image_format="AUTO", export_extras=False,
              export_lights=False, export_cameras=False, export_vertex_color=vertex_color)
    bpy.ops.export_scene.gltf(**kw)
    print("exported", os.path.abspath(path), os.path.getsize(path))


# ================================================================= MOLE
ATLAS = 512
MOLE_REG = (0.0, 0.25, 0.75)        # u0, v0, size: smart-projected fur/skin islands
HILL_REG = (0.75, 0.0, 0.25)        # top-projected hill soil
MOLE_CELLS = {"eye_black": "#1C1716", "eye_white": "#FBF8F1", "nose": "#4A2A22", "teeth": "#F7F1E1"}  # bottom strip
CELL_PX = 64


def mole_cell_uv(name):
    i = list(MOLE_CELLS).index(name)
    return Vector(((i * CELL_PX + CELL_PX / 2) / ATLAS, (CELL_PX / 2) / ATLAS))


def emission_mat(mat, build):
    """Replace a material's node tree with an emission shader for baking; build(nt) returns the colour socket."""
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(build(nt), em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return nt


def node(nt, typ, **inputs):
    n = nt.nodes.new(typ)
    for k, v in inputs.items():
        if k.startswith("_"):
            setattr(n, k[1:], v)
        else:
            n.inputs[k].default_value = v
    return n


def mix(nt, a, b, fac, blend="MIX"):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type = "RGBA"
    m.blend_type = blend
    for sock, val in ((m.inputs[0], fac), (m.inputs[6], a), (m.inputs[7], b)):
        if isinstance(val, bpy.types.NodeSocket):
            nt.links.new(val, sock)
        else:
            sock.default_value = val
    return m.outputs[2]


def ramp(nt, src, stops):
    r = nt.nodes.new("ShaderNodeValToRGB")
    els = r.color_ramp.elements
    while len(els) > len(stops):
        els.remove(els[-1])
    while len(els) < len(stops):
        els.new(0.5)
    for e, (p, c) in zip(els, stops):
        e.position = p
        e.color = (*c, 1.0) if len(c) == 3 else c
    nt.links.new(src, r.inputs["Fac"])
    return r.outputs["Color"]


def ao_factor(nt, strength, dist):
    ao = node(nt, "ShaderNodeAmbientOcclusion", Distance=dist, _samples=16)
    return ramp(nt, ao.outputs["AO"], [(0.0, (1 - strength,) * 3), (1.0, (1.0, 1.0, 1.0))])


def fur_color(nt):
    """Caramel fur: soft mottling, downward fur streaks, darker back and base, AO."""
    tc = node(nt, "ShaderNodeTexCoord")
    big = node(nt, "ShaderNodeTexNoise", Scale=2.2, Detail=4.0, Roughness=0.55)
    nt.links.new(tc.outputs["Object"], big.inputs["Vector"])
    stretch = node(nt, "ShaderNodeVectorMath", _operation="MULTIPLY")
    stretch.inputs[1].default_value = (16.0, 16.0, 3.0)
    nt.links.new(tc.outputs["Object"], stretch.inputs[0])
    streak = node(nt, "ShaderNodeTexNoise", Scale=3.0, Detail=6.0, Roughness=0.6)
    nt.links.new(stretch.outputs[0], streak.inputs["Vector"])
    base = ramp(nt, big.outputs["Fac"], [(0.3, lin_rgb("#B7773C")), (0.7, lin_rgb("#D3995A"))])
    c = mix(nt, base, ramp(nt, streak.outputs["Fac"], [(0.35, (0.82,) * 3), (0.65, (1.12,) * 3)]), 1.0, "MULTIPLY")
    # darker along the back (-Y) and the top of the head, lighter towards the face (+Y)
    sep = node(nt, "ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    m = node(nt, "ShaderNodeMapRange", **{"From Min": -1.0, "From Max": 0.6})
    nt.links.new(sep.outputs["Y"], m.inputs["Value"])
    back = ramp(nt, m.outputs["Result"], [(0.0, (0.72, 0.66, 0.62)), (1.0, (1.0, 1.0, 1.0))])
    c = mix(nt, c, back, 1.0, "MULTIPLY")
    zr = node(nt, "ShaderNodeMapRange", **{"From Min": 0.0, "From Max": 0.7})
    nt.links.new(sep.outputs["Z"], zr.inputs["Value"])
    base_dark = ramp(nt, zr.outputs["Result"], [(0.0, (0.55, 0.5, 0.47)), (1.0, (1.0, 1.0, 1.0))])
    c = mix(nt, c, base_dark, 1.0, "MULTIPLY")
    return mix(nt, c, ao_factor(nt, 0.45, 0.35), 1.0, "MULTIPLY")


def skin_color(nt):
    tc = node(nt, "ShaderNodeTexCoord")
    n = node(nt, "ShaderNodeTexNoise", Scale=5.0, Detail=3.0)
    nt.links.new(tc.outputs["Object"], n.inputs["Vector"])
    c = ramp(nt, n.outputs["Fac"], [(0.35, lin_rgb("#EDB98A")), (0.65, lin_rgb("#F6CFA0"))])
    return mix(nt, c, ao_factor(nt, 0.4, 0.25), 1.0, "MULTIPLY")


def soil_color(nt):
    """Fresh mound soil; the original vertex colours (dark hole in the middle) are multiplied in."""
    tc = node(nt, "ShaderNodeTexCoord")
    n = node(nt, "ShaderNodeTexNoise", Scale=3.0, Detail=5.0, Roughness=0.6)
    nt.links.new(tc.outputs["Object"], n.inputs["Vector"])
    c = ramp(nt, n.outputs["Fac"], [(0.3, lin_rgb("#5C3A20")), (0.7, lin_rgb("#8C5C33"))])
    vor = node(nt, "ShaderNodeTexVoronoi", Scale=9.0)
    nt.links.new(tc.outputs["Object"], vor.inputs["Vector"])
    crumbs = ramp(nt, vor.outputs["Distance"], [(0.0, (0.62,) * 3), (0.18, (1.0,) * 3), (0.75, (1.0,) * 3),
                                                (1.0, (1.12,) * 3)])
    c = mix(nt, c, crumbs, 1.0, "MULTIPLY")
    va = node(nt, "ShaderNodeVertexColor", _layer_name="Color")
    hole = ramp(nt, va.outputs["Color"], [(0.0, (0.3, 0.27, 0.25)), (0.6, (1.0,) * 3)])
    return mix(nt, c, hole, 1.0, "MULTIPLY")


def build_mole():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=SRC_GLB)
    ob = bpy.data.objects
    A_parts = {"Mole": {"Body", "LightSkin"}, "Mouth": {"LightSkin"}, "HandLeft": {"LightSkin"},
               "HandRight": {"LightSkin"}}
    cell_of = {"EyeWhite": "eye_white", "Teeth": "teeth", "Nose": "nose", "EyeBlack": "eye_black"}

    # ---- UVs: smart project fur/skin faces of all mole parts together, hill from the top, glossy parts -> cells
    bpy.ops.object.select_all(action="DESELECT")
    for name in A_parts:
        ob[name].select_set(True)
    bpy.context.view_layer.objects.active = ob["Mole"]
    bpy.ops.object.mode_set(mode="EDIT")
    for name, keep in A_parts.items():
        me = ob[name].data
        bm = bmesh.from_edit_mesh(me)
        for f in bm.faces:
            f.select = me.materials[f.material_index].name in keep
        bmesh.update_edit_mesh(me)
    bpy.ops.uv.smart_project(angle_limit=math.radians(55), island_margin=0.012, area_weight=0.0,
                             correct_aspect=True, scale_to_bounds=True)
    bpy.ops.object.mode_set(mode="OBJECT")

    u0, v0, s = MOLE_REG
    for name in ["Mole", "Mouth", "HandLeft", "HandRight", "EyeLeft", "EyeRight"]:
        me = ob[name].data
        uvl = me.uv_layers.active.data
        for p in me.polygons:
            mname = me.materials[p.material_index].name
            for li in p.loop_indices:
                if mname in cell_of:
                    uvl[li].uv = mole_cell_uv(cell_of[mname])
                else:
                    u, v = uvl[li].uv
                    uvl[li].uv = (u0 + u * s, v0 + v * s)
    hill = ob["Hill"]
    me = hill.data
    xs = [v.co.x for v in me.vertices]
    rmax = max(abs(x) for x in xs) * 1.02
    u0, v0, s = HILL_REG
    uvl = me.uv_layers.active.data
    for p in me.polygons:
        for li in p.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co
            uvl[li].uv = (u0 + (0.5 + co.x / (2 * rmax)) * s, v0 + (0.5 + co.y / (2 * rmax)) * s)

    # ---- bake (Cycles, emission) into one atlas
    atlas = bpy.data.images.new("mole_atlas", ATLAS, ATLAS, alpha=False)
    atlas.colorspace_settings.name = "sRGB"
    shaders = {"Body": fur_color, "LightSkin": skin_color, "Hill": soil_color}
    for m in bpy.data.materials:
        if m.name == "HillTransition":
            continue
        nt = emission_mat(m, shaders.get(m.name, lambda nt: node(nt, "ShaderNodeRGB").outputs[0]))
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = atlas
        nt.nodes.active = tex
    scn = bpy.context.scene
    scn.render.engine = "CYCLES"
    scn.cycles.device = "CPU"
    scn.cycles.samples = 64
    scn.render.bake.margin = 6
    bpy.ops.object.select_all(action="DESELECT")
    bake_objs = ["Mole", "Mouth", "HandLeft", "HandRight", "Hill"]
    for name in bake_objs:
        ob[name].select_set(True)
    bpy.context.view_layer.objects.active = ob["Mole"]
    bpy.ops.object.bake(type="EMIT", use_clear=True)

    # colour cells for the glossy parts (bottom strip, row 0 = bottom in Blender pixel order)
    px = np.array(atlas.pixels[:], dtype=np.float32).reshape(ATLAS, ATLAS, 4)
    for i, name in enumerate(MOLE_CELLS):
        px[0:CELL_PX, i * CELL_PX:(i + 1) * CELL_PX, :3] = hex_rgb(MOLE_CELLS[name])
    rgb = px[::-1, :, :3]
    bpy.data.images.remove(atlas)
    save_np_image(rgb, MOLE_JPG, "mole_atlas_tmp", "JPEG", 90)
    tex_img = bpy.data.images.load(MOLE_JPG)
    tex_img.name = "mole_atlas"

    # ---- final materials: matte fur with sheen + glossy parts, both sampling the same atlas
    m_fur = make_mat("Mole", image=tex_img, rough=0.78, sheen=(0.6, 0.45))
    m_gloss = make_mat("Mole Gloss", image=tex_img, rough=0.2)
    remap = {"Body": 0, "LightSkin": 0, "Hill": 0, "EyeWhite": 1, "Teeth": 1, "Nose": 1, "EyeBlack": 1}
    for name in ["Mole", "Mouth", "HandLeft", "HandRight", "EyeLeft", "EyeRight", "Hill"]:
        me = ob[name].data
        old = [m.name for m in me.materials]
        idx = [remap[old[p.material_index]] for p in me.polygons]
        used = sorted(set(idx))
        me.materials.clear()
        for u in used:
            me.materials.append([m_fur, m_gloss][u])
        for p, i in zip(me.polygons, idx):
            p.material_index = used.index(i)
    # the hill's dark hole is baked now: drop its colour attribute. HillTransition keeps its material + alpha ring.
    hill.data.color_attributes.remove(hill.data.color_attributes["Color"])
    clean_unused()

    for o in bpy.data.objects:
        print("MOLE", o.name, "parent=", o.parent.name if o.parent else None,
              "mats=", [m.name for m in o.data.materials])
    if not NO_EXPORT:
        export_glb(OUT_MOLE, list(bpy.data.objects), vertex_color="ACTIVE")


# ================================================================= GARDEN
def rounded_rect(x0, y0, x1, y1, r, seg=10):
    """CCW outline (from +X side), plus cumulative perimeter parameter."""
    pts = []
    for cx, cy, a0 in ((x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180), (x1 - r, y0 + r, 270)):
        for k in range(seg + 1):
            a = math.radians(a0 + 90 * k / seg)
            pts.append(Vector((cx + r * math.cos(a), cy + r * math.sin(a))))
    return pts


def build_lawn_jpg(shadows, lines):
    """Lawn top: brand greens, mowing stripes, blade specks, tiny daisies, soft edge + contact shadows."""
    rng = np.random.default_rng(3)
    S = 1024
    x0, y0, x1, y1 = LAWN_BOX
    xs = np.linspace(x0, x1, S)[None, :] * np.ones((S, 1))
    ys = np.linspace(y1, y0, S)[:, None] * np.ones((1, S))     # row 0 = top of image = +Y (front)
    n1 = fbm(S, S, 6, 4, rng)
    n2 = fbm(S, S, 40, 3, rng)
    c_dark, c_light = np.array(hex_rgb("#6FA845")), np.array(hex_rgb("#9CCB48"))
    t = np.clip(0.15 + 0.7 * n1 + 0.25 * (n2 - 0.5), 0, 1)[..., None]
    img = c_dark * (1 - t) + c_light * t
    # mowing stripes along Y (towards the camera)
    soft = np.tanh(np.sin(xs / 0.155 * math.pi) * 6)
    img *= (1 + 0.045 * soft)[..., None]
    # grass blade specks
    mult = np.ones((S, S))
    for k, f in ((90000, 0.86), (60000, 1.12)):
        px, py = rng.integers(0, S, k), rng.integers(0, S - 3, k)
        for d in range(3):
            np.multiply.at(mult, (py + d, px), f ** (1 - d * 0.25))
    img *= np.clip(mult, 0.7, 1.25)[..., None]
    # tiny daisies / clover flowers
    for _ in range(230):
        cx, cy = rng.integers(4, S - 4, 2)
        colr = hex_rgb("#FFFFFF") if rng.random() < 0.7 else hex_rgb(C["light_green"])
        rr = 2 if rng.random() < 0.7 else 3
        yy, xx = np.ogrid[-rr:rr + 1, -rr:rr + 1]
        mask = xx * xx + yy * yy <= rr * rr
        img[cy - rr:cy + rr + 1, cx - rr:cx + rr + 1][mask] = colr
        img[cy, cx] = hex_rgb(C["light_green"]) if colr[0] == 1.0 else hex_rgb("#FFFFFF")
    # soft darkening towards the lawn edge (distance to the rounded rect)
    qx = np.abs(xs) - (SLAB_X - SLAB_R)
    cyc = (SLAB_Y0 + SLAB_Y1) / 2
    qy = np.abs(ys - cyc) - ((SLAB_Y1 - SLAB_Y0) / 2 - SLAB_R)
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - SLAB_R
    d = -outside
    shade = 0.8 + 0.2 * smooth(0.0, 0.05, d)
    # contact shadows of decor (blobs) and fences (segments)
    for (sx, sy, r, k) in shadows:
        shade *= 1 - k * np.exp(-((xs - sx) ** 2 + (ys - sy) ** 2) / (r * r))
    for (ax, ay, bx, by, r, k) in lines:
        abx, aby = bx - ax, by - ay
        tt = np.clip(((xs - ax) * abx + (ys - ay) * aby) / (abx * abx + aby * aby), 0, 1)
        dd2 = (xs - ax - tt * abx) ** 2 + (ys - ay - tt * aby) ** 2
        shade *= 1 - k * np.exp(-dd2 / (r * r))
    img *= shade[..., None]
    return save_np_image(img, LAWN_JPG, "lawn_tmp", "JPEG", 82)


def lawn_uv(x, y):
    x0, y0, x1, y1 = LAWN_BOX
    return Vector(((x - x0) / (x1 - x0), (y - y0) / (y1 - y0)))


def wood_uv_fn(size, reg="wood", seed=0.0):
    """Grain along the longest box axis; maps local box coords into a wood strip of the palette."""
    ax = max(range(3), key=lambda i: size[i])
    others = [i for i in range(3) if i != ax]
    L = size[ax]
    s_span = min(0.95, L / 0.6)
    s0 = (seed * 0.61803) % max(0.01, 1 - s_span)

    def fn(co):
        s = s0 + (co[ax] / L + 0.5) * s_span
        t = 0.5 + (co[others[0]] * 3.0 + co[others[1]] * 2.0) + (seed * 0.37) % 0.3 - 0.15
        return region_uv(reg, s, t)
    return fn


def build_garden():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rng = random.Random(11)
    if not SKIP_HTML or not os.path.exists(SIGN_PNG):
        build_sign_png()
    pal = build_palette_png()

    shadows, lines = [], []
    PAL = 0

    # ---------------- Fence (white pickets, back + sides; front open)
    mb = MB()
    PH, PW, PT = 0.10, 0.022, 0.010

    def picket(x, y, rot_z, h=PH):
        prof = [(-PW / 2, 0), (PW / 2, 0), (PW / 2, h - 0.009), (0, h), (-PW / 2, h - 0.009)]
        R = Matrix.Rotation(rot_z, 3, "Z")
        front = [mb.bm.verts.new(Vector((x, y, 0)) + R @ Vector((px, -PT / 2, pz))) for px, pz in prof]
        back = [mb.bm.verts.new(Vector((x, y, 0)) + R @ Vector((px, PT / 2, pz))) for px, pz in prof]
        uv = pal_uv("panel")
        mb.face(front, PAL, [uv] * 5)
        mb.face(back[::-1], PAL, [uv] * 5)
        for i in range(5):
            j = (i + 1) % 5
            mb.face([front[j], front[i], back[i], back[j]], PAL, [pal_uv("page")] * 4)

    def fence_run(a, b, outward):
        a, b = Vector(a), Vector(b)
        d = b - a
        L = d.length
        rot = math.atan2(d.y, d.x)
        n = int(L / 0.042)
        for i in range(n + 1):
            p = a + d * (i / n)
            picket(p.x, p.y, rot)
        R = Matrix.Rotation(rot, 3, "Z")
        mid = (a + b) / 2 + Vector(outward) * (PT / 2 + 0.004)
        for z in (0.032, 0.072):
            mb.box(Vector((mid.x, mid.y, z)), (L + 0.01, 0.008, 0.012), R, PAL, pal_uv("page"))
        lines.append((a.x, a.y, b.x, b.y, 0.022, 0.32))

    fence_run((-FENCE_X, FENCE_Y), (FENCE_X, FENCE_Y), (0, -1))
    fence_run((-FENCE_X, FENCE_Y), (-FENCE_X, FENCE_FRONT), (-1, 0))
    fence_run((FENCE_X, FENCE_Y), (FENCE_X, FENCE_FRONT), (1, 0))
    for x, y in ((-FENCE_X, FENCE_Y), (FENCE_X, FENCE_Y), (-FENCE_X, FENCE_FRONT), (FENCE_X, FENCE_FRONT)):
        mb.box(Vector((x, y, 0.06)), (0.024, 0.024, 0.12), Matrix.Identity(3), PAL, pal_uv("panel"),
               bevel=0.004, bevel_segs=1)
        mb.sphere((x, y, 0.124), 0.014, PAL, pal_uv("green"), 12, 6)
        shadows.append((x, y, 0.03, 0.35))
    fence = mb.to_object("Fence", [], sharp_angle=40)

    # ---------------- Decor: flowers, mushrooms, stones, grass tufts, mallet (all outside the play square)
    mb = MB()

    def tuft(x, y, n=7, h=0.05, colname=None):
        for i in range(n):
            a = rng.uniform(0, 2 * math.pi)
            r = rng.uniform(0, 0.014)
            bx, by = x + r * math.cos(a), y + r * math.sin(a)
            hh = h * rng.uniform(0.6, 1.1)
            lean = Vector((math.cos(a), math.sin(a), 0)) * hh * rng.uniform(0.15, 0.4)
            w = 0.006
            b = [mb.bm.verts.new((bx + w * math.cos(a + k * 2.09), by + w * math.sin(a + k * 2.09), 0)) for k in range(3)]
            tip = mb.bm.verts.new(Vector((bx, by, hh)) + lean)
            cn = colname or rng.choice(["dark_green", "leaf", "grass_dark", "green"])
            for k in range(3):
                f = mb.face([b[k], b[(k + 1) % 3], tip], PAL, [pal_uv(cn)] * 3)
                f.smooth = True
        shadows.append((x, y, 0.03, 0.25))

    def flower(x, y, h, petal, center="light_green"):
        # stem
        mb.lathe([(0.0025, 0), (0.002, h)], 6, PAL, lambda *a: pal_uv("grass_dark"), center=(x, y, 0))
        # leaves
        for a in (rng.uniform(0, 3), rng.uniform(3, 6)):
            R = Matrix.Rotation(a, 3, "Z") @ Matrix.Rotation(math.radians(55), 3, "Y")
            mb.sphere((x + 0.012 * math.cos(a), y + 0.012 * math.sin(a), h * 0.35), 0.012, PAL, pal_uv("leaf"),
                      8, 4, scale=(1.0, 0.45, 0.12), rot=Matrix.Rotation(a, 3, "Z") @ Matrix.Rotation(math.radians(-25), 3, "Y"))
        # blossom
        top = Vector((x, y, h))
        tilt = Matrix.Rotation(math.radians(18), 3, "X") @ Matrix.Rotation(rng.uniform(0, 6), 3, "Z")
        for k in range(5):
            a = 2 * math.pi * k / 5
            off = tilt @ Vector((0.011 * math.cos(a), 0.011 * math.sin(a), 0))
            mb.sphere(top + off, 0.009, PAL, pal_uv(petal), 8, 4, scale=(1.0, 0.62, 0.3),
                      rot=tilt @ Matrix.Rotation(a, 3, "Z"))
        mb.sphere(top + tilt @ Vector((0, 0, 0.002)), 0.0065, PAL, pal_uv(center), 8, 4, scale=(1, 1, 0.7))
        shadows.append((x, y, 0.02, 0.2))

    def mushroom(x, y, h, r, cap="coral"):
        mb.lathe([(r * 0.32, 0), (r * 0.28, h * 0.6), (r * 0.22, h)], 10, PAL, lambda *a: pal_uv("cream"),
                 center=(x, y, 0))
        prof = [(r * 0.18, h - 0.002), (r * 0.9, h - 0.004), (r * 1.0, h + r * 0.15)] + \
               [(r * math.cos(math.radians(a)), h + r * 0.15 + r * 0.65 * math.sin(math.radians(a))) for a in (30, 55, 75)] + \
               [(0.0, h + r * 0.8)]
        mb.lathe(prof, 16, PAL, lambda i, rr, zz: pal_uv(cap if i > 0 else "sand"), center=(x, y, 0))
        for k in range(5):
            a = rng.uniform(0, 2 * math.pi)
            el = math.radians(rng.uniform(30, 70))
            p = Vector((x + r * 0.92 * math.cos(el) * math.cos(a), y + r * 0.92 * math.cos(el) * math.sin(a),
                        h + r * 0.15 + r * 0.6 * math.sin(el)))
            mb.sphere(p, r * 0.16, PAL, pal_uv("panel"), 8, 4, scale=(1, 1, 0.45),
                      rot=(p - Vector((x, y, h))).to_track_quat("Z", "Y").to_matrix())
        shadows.append((x, y, r * 1.2, 0.35))

    def stone(x, y, r, cn):
        mb.ico((x, y, r * 0.25), r, PAL, pal_uv(cn), scale=(1, rng.uniform(0.7, 1.0), 0.55),
               rot=Matrix.Rotation(rng.uniform(0, 6), 3, "Z"), jitter=0.3, rng=rng, subdiv=1)
        shadows.append((x, y, r * 1.3, 0.4))

    # back-left: mushroom patch
    mushroom(-0.72, -0.52, 0.045, 0.030)
    mushroom(-0.675, -0.545, 0.030, 0.021)
    mushroom(-0.745, -0.47, 0.024, 0.016, cap="coral_light")
    tuft(-0.71, -0.56, 6, 0.035)
    # back-right: flower bed
    for (x, y, h, p) in ((0.69, -0.53, 0.07, "purple"), (0.73, -0.50, 0.055, "lavender"), (0.66, -0.555, 0.05, "panel"),
                         (0.745, -0.545, 0.065, "purple"), (0.705, -0.485, 0.04, "panel")):
        flower(x, y, h, p)
    tuft(0.72, -0.535, 6, 0.04)
    # sides: tufts along the fences
    for y in (-0.32, -0.05, 0.16):
        tuft(-0.74, y, 7, 0.045)
        tuft(0.74, y + 0.08, 7, 0.045)
    # front-left: flowers, stones
    for (x, y, h, p) in ((-0.77, 0.53, 0.06, "panel"), (-0.725, 0.575, 0.05, "purple"), (-0.81, 0.585, 0.045, "lavender"),
                         (-0.75, 0.62, 0.035, "panel")):
        flower(x, y, h, p, center="light_green")
    stone(-0.62, 0.60, 0.022, "stone1")
    stone(-0.86, 0.45, 0.016, "stone3")
    tuft(-0.66, 0.53, 6, 0.035)
    # front-right: the mallet resting in the grass + a few stones
    mx, my, ma = 0.60, 0.60, math.radians(70)   # handle points right, away from the field
    R = Matrix.Rotation(ma, 3, "Z")
    head_r, head_l, handle_l = 0.026, 0.07, 0.20
    head_c = Vector((mx, my, head_r))
    Rh = R @ Matrix.Rotation(math.pi / 2, 3, "Y")                   # head axis along local X
    hp = [(0.0, -head_l / 2), (head_r * 0.85, -head_l / 2), (head_r, -head_l / 2 + 0.006),
          (head_r, head_l / 2 - 0.006), (head_r * 0.85, head_l / 2), (0.0, head_l / 2)]
    mb.lathe(hp, 20, PAL, lambda i, rr, zz: pal_uv("green" if i == 2 else "dark_green"), center=head_c, rot=Rh)
    for zz in (-head_l * 0.28, head_l * 0.28):                          # thin bands
        mb.lathe([(head_r * 1.004, zz - 0.003), (head_r * 1.004, zz + 0.003)], 20, PAL, lambda *a: pal_uv("light_green"),
                 center=head_c, rot=Rh)
    end = Vector((mx, my, 0)) + R @ Vector((0, -handle_l, 0.008))
    hd = end - head_c
    Rhd = hd.to_track_quat("Z", "X").to_matrix()
    mb.lathe([(0.0075, 0), (0.0075, hd.length - 0.01), (0.0085, hd.length - 0.004), (0.0, hd.length)], 10, PAL,
             lambda i, rr, zz: region_uv("wood", 0.1 + zz / 0.3, 0.5 + rr * 4), center=head_c, rot=Rhd)
    shadows.append((mx, my, 0.045, 0.45))
    shadows.append(((mx + end.x) / 2, (my + end.y) / 2, 0.03, 0.25))
    stone(0.84, 0.47, 0.020, "stone2")
    stone(0.86, 0.60, 0.014, "stone1")
    tuft(0.43, 0.62, 5, 0.03)
    # around the sign posts
    for x in (-0.3, 0.3):
        tuft(x, SIGN_Y + 0.01, 8, 0.05)
    flower(-0.36, SIGN_Y - 0.02, 0.06, "purple")
    flower(0.355, SIGN_Y - 0.01, 0.05, "lavender")
    decor = mb.to_object("Decor", [], sharp_angle=50)

    # ---------------- Needle sign: wooden posts + frame + green roof, printed face (lockup + title)
    sign_img = bpy.data.images.load(SIGN_PNG)
    sign_img.name = "sign"
    m_sign = make_mat("Sign", image=sign_img, rough=0.75)
    mb = MB()
    SIGN = 1
    tilt_deg = 6
    T = Matrix.Rotation(math.radians(tilt_deg), 3, "X")        # top leans back, away from the camera (+Y here)
    BZ = 0.235                                                  # board centre height
    board_c = Vector((0, SIGN_Y, BZ))
    fw = 0.018                                                  # frame width
    BW, BH, BT = SIGN_W + 2 * fw, SIGN_H + 2 * fw, 0.022
    # posts
    for i, x in enumerate((-(BW / 2 - 0.012), BW / 2 - 0.012)):
        h = BZ + BH / 2 + 0.035
        mb.box(Vector((x, SIGN_Y - 0.04, h / 2)), (0.026, 0.026, h), Matrix.Identity(3), PAL,
               bevel=0.003, bevel_segs=1, uv_fn=wood_uv_fn((0.026, 0.026, h), "wood_dark", i + 1))
        shadows.append((x, SIGN_Y - 0.04, 0.03, 0.4))
    # frame (4 bars) + back plate
    bars = [((0, (BH - fw) / 2), (BW, fw)), ((0, -(BH - fw) / 2), (BW, fw)),
            ((-(BW - fw) / 2, 0), (fw, BH - 2 * fw)), (((BW - fw) / 2, 0), (fw, BH - 2 * fw))]
    for i, ((bx, bz), (sx, sz)) in enumerate(bars):
        c = board_c + T @ Vector((bx, 0.004, bz))
        size = (sx, BT, sz)
        mb.box(c, size, T, PAL, bevel=0.004, bevel_segs=2, uv_fn=wood_uv_fn(size, "wood", i + 3))
    mb.box(board_c + T @ Vector((0, -0.006, 0)), (BW - 0.01, 0.01, BH - 0.01), T, PAL,
           uv_fn=wood_uv_fn((BW, 0.01, BH), "wood", 9))
    # printed face (front = +Y, towards the camera). Seen from +Y, screen-right is -X.
    fy = BT / 2 - 0.004
    corners = [(SIGN_W / 2, -SIGN_H / 2), (-SIGN_W / 2, -SIGN_H / 2), (-SIGN_W / 2, SIGN_H / 2), (SIGN_W / 2, SIGN_H / 2)]
    vs = [mb.bm.verts.new(board_c + T @ Vector((x, fy, z))) for x, z in corners]
    mb.face(vs, SIGN, [Vector((0, 0)), Vector((1, 0)), Vector((1, 1)), Vector((0, 1))])
    # little gable roof in Needle green (apex in the middle, eaves just above the board)
    rz = BZ + BH / 2 + 0.03
    ang = math.radians(22)
    L = (BW / 2 + 0.035) / math.cos(ang)
    apex = rz + L * math.sin(ang)
    for side in (-1, 1):
        Rr = Matrix.Rotation(ang * side, 3, "Y")      # plank's +X runs from the apex down to the eave
        c = Vector((side * L / 2 * math.cos(ang), SIGN_Y - 0.03, apex - L / 2 * math.sin(ang)))
        mb.box(c, (L + 0.012, 0.075, 0.012), Rr, PAL, pal_uv("dark_green"), bevel=0.003, bevel_segs=1)
    mb.sphere((0, SIGN_Y - 0.03, apex + 0.012), 0.012, PAL, pal_uv("light_green"), 12, 6)
    sign = mb.to_object("NeedleSign", [], sharp_angle=40)

    # ---------------- Ground: flat lawn (y = 0) + grass lip + soil sides
    build_lawn_jpg(shadows, lines)
    lawn_img = bpy.data.images.load(LAWN_JPG)
    lawn_img.name = "lawn"
    m_lawn = make_mat("Lawn", image=lawn_img, rough=0.9)
    m_pal = make_mat("Garden", image=pal, rough=0.8, closest=True)
    build_soil_jpg()
    soil_img = bpy.data.images.load(SOIL_JPG)
    soil_img.name = "soil"
    m_soil = make_mat("Soil", image=soil_img, rough=0.9, repeat=True)
    mb = MB()
    LAWN, SOIL = 0, 1
    out = rounded_rect(-SLAB_X, SLAB_Y0, SLAB_X, SLAB_Y1, SLAB_R)
    top = [mb.bm.verts.new((p.x, p.y, 0.0)) for p in out]
    mb.face(top, LAWN, [lawn_uv(p.x, p.y) for p in out])
    # rings below the lawn edge: (outward offset, z, soil strip t)
    rings_def = [(0.0, 0.0, 0.0), (0.008, -0.006, SOIL_LIP * 0.5), (0.010, -0.016, SOIL_LIP),
                 (0.012, -SLAB_H * 0.55, 0.6), (0.010, -SLAB_H, 0.97), (-0.02, -SLAB_H - 0.004, 0.99)]
    perim = [0.0]
    for i in range(1, len(out) + 1):
        perim.append(perim[-1] + (out[i % len(out)] - out[i - 1]).length)
    total = perim[-1]
    tile = total / max(1, round(total / SOIL_TILE))      # whole number of repeats -> no seam at the start
    perim = [p * SOIL_TILE / tile for p in perim]

    def offset_pt(i, d):
        p = out[i % len(out)]
        a, b = out[(i - 1) % len(out)], out[(i + 1) % len(out)]
        t = (b - a).normalized()
        n = Vector((t.y, -t.x))
        return p + n * d

    rings = []
    for (d, z, tt) in rings_def:
        rings.append([mb.bm.verts.new((*offset_pt(i, d), z)) for i in range(len(out) + 1)])
    for r in range(len(rings) - 1):
        for i in range(len(out)):
            q = [rings[r][i], rings[r][i + 1], rings[r + 1][i + 1], rings[r + 1][i]]
            uvs = [soil_uv(perim[i], rings_def[r][2]), soil_uv(perim[i + 1], rings_def[r][2]),
                   soil_uv(perim[i + 1], rings_def[r + 1][2]), soil_uv(perim[i], rings_def[r + 1][2])]
            f = mb.face(q[::-1], SOIL, uvs[::-1])
            f.smooth = True
    bottom = rings[-1][:-1]
    mb.face(bottom[::-1], SOIL, [soil_uv(0.5 * SOIL_TILE, 1.0)] * len(bottom))
    ground = mb.to_object("Ground", [m_lawn, m_soil], sharp_angle=50)
    # the lip ring shares the outline verts with the lawn: keep the lawn flat-shaded, lip smooth
    for p in ground.data.polygons:
        if p.material_index == LAWN:
            p.use_smooth = False

    for o, mats in ((fence, [m_pal]), (decor, [m_pal]), (sign, [m_pal, m_sign])):
        for m in mats:
            o.data.materials.append(m)

    # front of the diorama -> glTF +Z (Blender -Y): turn the meshes, node transforms stay identity
    for o in (ground, fence, decor, sign):
        o.data.transform(Matrix.Rotation(math.pi, 4, "Z"))
    # several root nodes on purpose: UnityGLTF keeps the "Scene" root (main asset id "scenes/Scene"),
    # a single wrapper node would be collapsed and change the prefab's file id
    clean_unused()
    for o in bpy.data.objects:
        if o.type == "MESH":
            print("GARDEN", o.name, "mats=", [m.name for m in o.data.materials], "verts=", len(o.data.vertices),
                  "tris=", sum(len(p.vertices) - 2 for p in o.data.polygons))
    zmax = max(v.co.z for v in ground.data.vertices)
    assert abs(zmax) < 1e-9, zmax
    if not NO_EXPORT:
        export_glb(OUT_GARDEN, list(bpy.data.objects))


# ================================================================= preview (camera = Unity Main Camera)
def unity_to_blender(v):
    return Vector((-v[0], -v[2], v[1]))


def unity_quat_rotate(q, v):
    x, y, z, w = q
    return Quaternion((w, x, y, z)) @ Vector(v)


def look_rotation_unity(fwd_u, up_u):
    """Unity Quaternion.LookRotation (x, y, z, w) from forward/up in Unity space."""
    f = Vector(fwd_u).normalized()
    r = Vector(up_u).cross(f).normalized()
    u = f.cross(r)
    m = Matrix((r, u, f)).transposed()          # columns: right, up, forward
    q = m.to_quaternion()
    return (q.x, q.y, q.z, q.w)


LIGHT_EULER = (50.0, 150.0, 0.0)   # Unity Directional Light (x, y, z); key light from behind the camera, left
CAM_UNITY = None   # filled by preview(): (position, rotation xyzw)


def preview(out_dir):
    global CAM_UNITY
    os.makedirs(out_dir, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=os.path.abspath(OUT_GARDEN))
    rng = random.Random(5)
    # one mole per cell, pushed towards random cell corners (worst case for spacing)
    spots = [(cx + rng.choice((-1, 1)) * JITTER_X, cz + rng.choice((-1, 1)) * JITTER_Z) for cz in CELL_Z for cx in CELL_X]
    for i, (x, z) in enumerate(spots):                 # Unity x/z
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=os.path.abspath(OUT_MOLE))
        new = [o for o in bpy.data.objects if o not in before]
        root = bpy.data.objects.new(f"MoleRoot{i}", None)
        bpy.context.scene.collection.objects.link(root)
        for o in new:
            if o.parent is None:
                o.parent = root
        root.scale = (0.025,) * 3
        root.rotation_euler = (0, 0, math.pi)          # the scene's 180 deg Y rotation of every mole instance
        root.location = unity_to_blender((x, 0, z))
    scn = bpy.context.scene
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scn.render.engine = eng
            break
        except TypeError:
            continue
    scn.render.resolution_x, scn.render.resolution_y = 1600, 900
    scn.render.image_settings.file_format = "PNG"
    scn.view_settings.view_transform = "Standard"
    world = bpy.data.worlds.new("w")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (*lin_rgb("#DCE8F0"), 1)
    bg.inputs["Strength"].default_value = 1.0
    scn.world = world
    sun = bpy.data.objects.new("key", bpy.data.lights.new("key", "SUN"))
    sun.data.energy = 3.2
    sun.data.angle = math.radians(6)
    qlight = Quaternion(Vector((0, 1, 0)), math.radians(LIGHT_EULER[1])) @ Quaternion(Vector((1, 0, 0)), math.radians(LIGHT_EULER[0]))
    ldir_u = qlight @ Vector((0, 0, 1))
    ldir = unity_to_blender(ldir_u)
    sun.rotation_euler = ldir.to_track_quat("-Z", "Y").to_euler()
    scn.collection.objects.link(sun)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.sensor_fit = "VERTICAL"
    cam.data.angle_y = math.radians(30)
    scn.collection.objects.link(cam)
    scn.camera = cam
    views = {}
    # proposed new Main Camera (Unity space): framed on the whole diorama incl. the sign
    eye_u, target_u = Vector((0.30, 1.50, 2.48)), Vector((0.0, 0.04, -0.10))
    rot_u = look_rotation_unity(target_u - eye_u, (0, 1, 0))
    CAM_UNITY = (tuple(eye_u), rot_u)
    views["main"] = (eye_u, rot_u)
    for name, (pos_u, q_u) in views.items():
        f_b = unity_to_blender(unity_quat_rotate(q_u, (0, 0, 1)))
        u_b = unity_to_blender(unity_quat_rotate(q_u, (0, 1, 0)))
        cam.location = unity_to_blender(pos_u)
        x_b = f_b.cross(u_b)
        cam.matrix_world = Matrix.Translation(cam.location) @ Matrix((x_b, u_b, -f_b)).transposed().to_4x4()
        scn.render.filepath = os.path.join(out_dir, f"whack_{name}.png")
        bpy.ops.render.render(write_still=True)
    cam.data.angle_y = math.radians(12)
    tgt = unity_to_blender((-0.05, 0.035, 0.05))
    eye = tgt + Vector((-0.08, -0.42, 0.2))
    cam.matrix_world = Matrix.Translation(eye) @ (tgt - eye).to_track_quat("-Z", "Y").to_matrix().to_4x4()
    scn.render.filepath = os.path.join(out_dir, "whack_mole.png")
    bpy.ops.render.render(write_still=True)
    cam.data.angle_y = math.radians(35)
    eye, tgt = Vector((0.0, -2.6, 1.3)), Vector((0.0, 0.0, 0.1))          # glTF front (+Z), like a default viewer
    cam.matrix_world = Matrix.Translation(eye) @ (tgt - eye).to_track_quat("-Z", "Y").to_matrix().to_4x4()
    scn.render.filepath = os.path.join(out_dir, "whack_gltf_front.png")
    bpy.ops.render.render(write_still=True)
    lq = Quaternion(Vector((0, 1, 0)), math.radians(LIGHT_EULER[1])) @ Quaternion(Vector((1, 0, 0)), math.radians(LIGHT_EULER[0]))
    print("UNITY_LIGHT rot", tuple(round(v, 7) for v in (lq.x, lq.y, lq.z, lq.w)))
    print("UNITY_CAMERA pos", tuple(round(v, 4) for v in CAM_UNITY[0]), "rot", tuple(round(v, 6) for v in CAM_UNITY[1]))


def main():
    os.makedirs(TEX_DIR, exist_ok=True)
    build_mole()
    build_garden()
    if PREVIEW_DIR:
        preview(PREVIEW_DIR)


main()
