"""
Procedurally builds all models of the BowShooting sample and exports them as glb.

Run headless (tested with Blender 4.5):
    blender --background --factory-startup --python build_bowshooting.py
    blender --background --factory-startup --python build_bowshooting.py -- --preview <out_dir>

Outputs (relative to this script):
    ../Models/BowShootingModels.glb - one file (shared textures) with these root nodes, all at the origin:
        Environment - floating grass island, trees, fence, hay bales, bunting, flowers ...
        Shooter     - bow on a stand (BowPivot, StringTop/Bottom, NockedArrow/ShootStart ...)
        Arrow       - flying arrow, tip at the origin, pointing along Unity +Z
        Target      - straw target boss with painted face on an easel (Boss, FaceCenter)
        Popups      - PopupHit, PopupBullseye, PopupMiss badges (face the camera)
        Buttons     - one push-button stand: Button / ButtonBase (the table), ButtonLabelAim/Shoot/Wait (ring + text),
                      ButtonCap / ButtonCapAim/Shoot/Wait (lit caps with a crosshair / arrow, dark cap with an hourglass),
                      and PowerGauge (PowerGaugeStand, PowerFillPivot / PowerFill) on a post beside the table
    Environment children: Island, Vegetation (Trees, Bushes, Flowers, Mushrooms), Props (Fence, HayBales,
    ArrowBarrel, Bunting, Rocks) - one mesh per material (Group_Material) - and NeedleFlag: a flag with the Needle logo
    (source/needle_logo_white.png, rendered from the brand kit's logo_needle_white_no_padding.svg) whose cloth has
    the blend shapes Wave0/90/180/270 and the looping animation FlagWave (the only animation in the file).
    BowShooting.blend          - source file for manual tweaking
    textures/*.png             - generated textures (embedded into the glbs)

Axes: Blender +X = shooting direction (Unity -X), Blender -Y = towards the camera (Unity +Z), Z = up.
The Unity scene is built by Editor/BowShootingSceneBuilder.cs from these files.
"""
import math
import os
import random
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector, noise as mnoise

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.normpath(os.path.join(HERE, "..", "Models"))
TEX_DIR = os.path.join(HERE, "textures")
BLEND_PATH = os.path.join(HERE, "BowShooting.blend")

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
PREVIEW_DIR = ARGS[ARGS.index("--preview") + 1] if "--preview" in ARGS else None

# Layout (Blender coordinates). Keep in sync with BowShootingSceneBuilder.cs
TARGET_X = 22.8          # distance shooter -> target
BOW_PIVOT_Z = 1.9        # height of the bow grip / rotation pivot
FACE_Z = 1.95            # height of the target centre
BOSS_R = 1.15            # straw boss radius (hit radius)
FACE_R = 1.0             # painted face radius (gold = 0.2 * FACE_R)
BOSS_DEPTH = 0.42
ARROW_LEN = 1.78
BOW_HALF = 1.15          # bow tip height above/below the grip
BOW_TIP_X = -0.33        # string plane (x of the limb tips)
ARROW_Y = -0.09          # nocked arrow sits on the camera side of the riser
ARROW_Z = 0.17           # ... on the arrow shelf above the grip (= string nocking point)
STRING_TOP_LEN = BOW_HALF - ARROW_Z
STRING_BOTTOM_LEN = BOW_HALF + ARROW_Z
MAX_DRAW = 0.65          # nock travel at full power
TEX_FACE_EXTENT = 1.15   # target_face texture spans +-1.15 face radii
# the push-button stand in the foreground (Blender coords; Unity x = -x, z = -y)
BUTTON_POS = (9.8, -4.6)
BUTTON_ZONE = (1.6, 0.7)  # keep grass/flowers out of the stand footprint (half extents)
GAUGE_POS = (BUTTON_POS[0] - 2.05, BUTTON_POS[1])  # power gauge beside the button table (bow side)
GAUGE_ZONE = (0.45, 0.5)
AIM_ON = "ffb21f"
SHOOT_ON = "ff3b2b"
WAIT_RING, WAIT_CAP = "5b5048", "4a3f37"

random.seed(7)


# ------------------------------------------------------------------------------------------
# Textures (numpy, FFT-filtered noise => tileable)
# ------------------------------------------------------------------------------------------
def noise(n, seed, power=1.5, aniso=(1.0, 1.0), lo=0.0, m=None):
    m = m or n
    rng = np.random.default_rng(seed)
    F = np.fft.fft2(rng.standard_normal((m, n)))
    KX, KY = np.meshgrid(np.fft.fftfreq(n) * n, np.fft.fftfreq(m) * m)
    k = np.sqrt((KX * aniso[0]) ** 2 + (KY * aniso[1]) ** 2)
    k[0, 0] = 1e9
    amp = np.where(k < lo, 0.0, k ** -power)
    r = np.real(np.fft.ifft2(F * amp))
    a, b = np.percentile(r, [1, 99])
    return np.clip((r - a) / (b - a), 0, 1)


def ramp(x, stops):
    pos = [s[0] for s in stops]
    out = np.zeros(x.shape + (3,))
    for c in range(3):
        out[..., c] = np.interp(x, pos, [s[1][c] for s in stops])
    return out


def hexc(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def normal_from_height(h, strength):
    gx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 0.5 * strength
    gy = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) * 0.5 * strength
    n = np.stack([-gx, -gy, np.ones_like(h)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return n * 0.5 + 0.5


def save_image(name, rgb, noncolor=False):
    """rgb: (rows, cols, 3) in sRGB 0..1, row 0 = bottom of the image."""
    h, w = rgb.shape[:2]
    rgba = np.concatenate([np.clip(rgb, 0, 1), np.ones((h, w, 1))], axis=-1).astype(np.float32)
    img = bpy.data.images.new(name, w, h, alpha=False)
    img.pixels.foreach_set(rgba.ravel())
    os.makedirs(TEX_DIR, exist_ok=True)
    img.filepath_raw = os.path.join(TEX_DIR, name + ".png")
    img.file_format = "PNG"
    img.save()
    if noncolor:
        img.colorspace_settings.name = "Non-Color"
    return img


def tex_wood(name, seed, colors, ring_freq=5, warp=1.2, stretch=12, n=512, nstr=6.0):
    g = noise(n, seed, power=1.1, aniso=(1, stretch))
    w = noise(n, seed + 1, power=1.8, aniso=(1, 5))
    u = np.linspace(0, 1, n, endpoint=False)[None, :]
    rings = 0.5 + 0.5 * np.sin(2 * np.pi * (u * ring_freq + w * warp))
    v = np.clip(0.5 * g + 0.5 * rings ** 2.5, 0, 1)
    knots = noise(n, seed + 2, power=2.2) > 0.93
    v = np.where(knots, v * 0.5, v)
    return save_image(name, ramp(v, colors)), save_image(name + "_n", normal_from_height(v, nstr), True)


def tex_streaks(name, seed, colors, stretch=25, power=0.9, n=512, nstr=8.0):
    a = noise(n, seed, power=power, aniso=(1, stretch))
    b = noise(n, seed + 5, power=power + 0.3, aniso=(1, stretch * 0.6))
    c = noise(n, seed + 9, power=1.8)
    v = np.clip(0.55 * a + 0.3 * b + 0.15 * c, 0, 1)
    return save_image(name, ramp(v, colors)), save_image(name + "_n", normal_from_height(a * 0.7 + b * 0.3, nstr), True)


def tex_straw(n=512, strands=5200, seed=33):
    """Individual straw strands (mostly along v) drawn over a dark fibrous base. Tileable."""
    rng = np.random.default_rng(seed)
    base = noise(n, seed, power=1.0, aniso=(1, 6))
    col = ramp(base, [(0, hexc("5e4520")), (1, hexc("8a6a32"))])
    height = base * 0.3
    pal = np.array([hexc(c) for c in ("b58a3e", "caa04f", "dcb866", "e9cd82", "f3dc9c", "a87d36")])
    for _ in range(strands):
        x0, y0 = rng.uniform(0, n, 2)
        length = rng.uniform(25, 110)
        ang = math.radians(90 + rng.normal(0, 14))
        t = np.arange(0, length, 0.7)
        xs = x0 + np.cos(ang) * t
        ys = y0 + np.sin(ang) * t
        c = pal[rng.integers(len(pal))] * rng.uniform(0.85, 1.08)
        hl = rng.uniform(0.6, 1.0)
        for w in (0, 1):
            xi = (xs.astype(int) + w) % n
            yi = ys.astype(int) % n
            shade = 1.0 if w == 0 else 0.82
            col[yi, xi] = c * shade
            height[yi, xi] = hl * shade
    return save_image("straw", col), save_image("straw_n", normal_from_height(height, 4.0), True)


def tex_blotch(name, seed, colors, power=1.6, fine=0.25, n=512, nstr=0.0):
    a = noise(n, seed, power=power)
    b = noise(n, seed + 3, power=0.8)
    v = np.clip((1 - fine) * a + fine * b, 0, 1)
    img = save_image(name, ramp(v, colors))
    nimg = save_image(name + "_n", normal_from_height(v, nstr), True) if nstr else None
    return img, nimg


def tex_soil(n=512):
    rows = np.linspace(0, 1, n, endpoint=False)[:, None]
    w = noise(n, 41, power=1.6)
    layers = 0.5 + 0.5 * np.sin(2 * np.pi * (rows * 3 + w * 0.9))
    clumps = noise(n, 45, power=1.5, aniso=(1, 2.5))
    grain = noise(n, 42, power=0.7)
    v = np.clip(0.25 * layers + 0.45 * clumps + 0.3 * grain, 0, 1)
    col = ramp(v, [(0, hexc("3f2a1d")), (0.45, hexc("5a3d29")), (0.75, hexc("6f4d34")), (1, hexc("86603f"))])
    stones = noise(n, 43, power=1.7)
    pebbles = stones > 0.9
    peb_col = ramp(noise(n, 44, power=1.0), [(0, hexc("6e655a")), (1, hexc("948a7b"))])
    peb_col *= (0.75 + 0.35 * np.clip((stones - 0.9) / 0.1, 0, 1))[..., None]
    col = np.where(pebbles[..., None], peb_col, col)
    h = v * 0.6 + np.clip((stones - 0.84) * 6, 0, 1) * 0.7
    return save_image("soil", col), save_image("soil_n", normal_from_height(h, 2.5), True)


def tex_leather(n=256):
    u = np.linspace(0, 1, n, endpoint=False)[None, :]
    v = np.linspace(0, 1, n, endpoint=False)[:, None]
    wrap = 0.5 + 0.5 * np.sin(2 * np.pi * (u * 2 + v * 12))
    g = noise(n, 51, power=1.0)
    val = np.clip(0.55 * wrap ** 0.6 + 0.45 * g, 0, 1)
    return (save_image("leather", ramp(val, [(0, hexc("2b1a12")), (0.6, hexc("5a3522")), (1, hexc("7a4a2e"))])),
            save_image("leather_n", normal_from_height(wrap, 5.0), True))


def tex_feather(n=256):
    u = np.linspace(0, 1, n, endpoint=False)[None, :]
    v = np.linspace(0, 1, n, endpoint=False)[:, None]
    barbs = 0.5 + 0.5 * np.sin(2 * np.pi * (v * 30 + u * 8))
    g = noise(n, 61, power=1.2)
    val = np.clip(0.4 * barbs + 0.6 * g, 0, 1)
    red = ramp(val, [(0, hexc("8e1f1b")), (1, hexc("d8452f"))])
    cream = ramp(val, [(0, hexc("d9ccb0")), (1, hexc("fbf3df"))])
    col = np.where((u < 0.5)[..., None], red, cream)  # left half red, right half cream
    return save_image("feather", col)


def tex_fabric(colors, n=256):
    u = np.linspace(0, 1, n, endpoint=False)[None, :]
    v = np.linspace(0, 1, n, endpoint=False)[:, None]
    weave = 0.5 + 0.25 * np.sin(2 * np.pi * u * 96) * np.sin(2 * np.pi * v * 96)
    g = noise(n, 71, power=1.4)
    shade = 0.82 + 0.12 * weave + 0.1 * g
    idx = np.minimum((u * len(colors)).astype(int), len(colors) - 1)
    pal = np.array([hexc(c) for c in colors])
    col = pal[np.broadcast_to(idx, (n, n))] * shade[..., None]
    return save_image("fabric", col)


def tex_flag(w=1024, h=512):
    """Dark cloth with the Needle logo (white wordmark) in the middle, a brand-green hem at the pole side."""
    u = np.linspace(0, 1, w, endpoint=False)[None, :]
    v = np.linspace(0, 1, h, endpoint=False)[:, None]
    weave = 0.5 + 0.5 * np.sin(2 * np.pi * u * 220) * np.sin(2 * np.pi * v * 110)
    g = noise(w, 72, power=1.3, m=h)
    shade = 0.9 + 0.05 * weave + 0.1 * g
    col = np.broadcast_to(np.array(hexc("23272f")), (h, w, 3)) * shade[..., None]
    hem = (u < 0.045) & np.ones_like(v, dtype=bool)
    hem_col = ramp(np.broadcast_to(v, (h, w)), [(0, hexc("0ba398")), (0.5, hexc("acd842")), (1, hexc("d7db0a"))])
    col = np.where(hem[..., None], hem_col * shade[..., None], col)
    logo = bpy.data.images.load(os.path.join(HERE, "source", "needle_logo_white.png"))
    lw = int(w * 0.8)
    lh = int(round(lw * logo.size[1] / logo.size[0]))
    logo.scale(lw, lh)
    px = np.array(logo.pixels[:]).reshape(lh, lw, 4)  # row 0 = bottom, values as stored (sRGB)
    x0, y0 = int(w * 0.11), (h - lh) // 2
    a = px[..., 3:4]
    region = col[y0:y0 + lh, x0:x0 + lw]
    col = col.copy()
    col[y0:y0 + lh, x0:x0 + lw] = region * (1 - a) + px[..., :3] * a
    bpy.data.images.remove(logo)
    return save_image("flag_needle", col)


def tex_target_face(n=1024):
    c = ((np.arange(n) + 0.5) / n * 2 - 1) * TEX_FACE_EXTENT
    X, Y = np.meshgrid(c, c)
    r = np.sqrt(X ** 2 + Y ** 2)  # 1.0 = face edge
    zone_cols = ["f2c33a", "f2c33a", "d8382e", "d8382e", "3b8fd0", "3b8fd0", "26262a", "26262a", "f4efe2", "f4efe2"]
    zone = np.clip((r * 10).astype(int), 0, 9)
    pal = np.array([hexc(h) for h in zone_cols])
    col = pal[zone]
    # thin separator lines
    frac = r * 10 - np.floor(r * 10)
    line = (frac < 0.035) | (frac > 0.965)
    line_col = np.where((zone >= 6) & (zone <= 7), 0.85, 0.12)
    col = np.where((line & (r < 1.0))[..., None], line_col[..., None] * np.ones(3), col)
    # centre cross
    cross = ((np.abs(X) < 0.003) | (np.abs(Y) < 0.003)) & (r < 0.025)
    col = np.where(cross[..., None], hexc("3a2a10"), col)
    # paper fibres / weathering
    g = noise(n, 81, power=0.9)
    dirt = noise(n, 82, power=1.9)
    col = col * (0.9 + 0.1 * g[..., None]) * (0.92 + 0.08 * dirt[..., None])
    # old arrow holes
    rng = np.random.default_rng(83)
    for _ in range(26):
        rr, aa = rng.uniform(0.05, 0.95) ** 0.8, rng.uniform(0, 2 * np.pi)
        hx, hy = rr * np.cos(aa), rr * np.sin(aa)
        d = np.sqrt((X - hx) ** 2 + (Y - hy) ** 2)
        col = np.where((d < 0.008)[..., None], hexc("2b1d12"), col)
        col = np.where(((d >= 0.008) & (d < 0.014))[..., None], col * 0.75, col)
    # outside the face: straw
    straw = ramp(noise(n, 84, power=0.9, aniso=(1, 1)), [(0, hexc("9c7a3a")), (1, hexc("e3c27a"))])
    col = np.where((r > 1.0)[..., None], straw, col)
    return save_image("target_face", col)


def tex_ground(X0, Y0, W, H, wpx=1024, hpx=512):
    xs = X0 + (np.arange(wpx) + 0.5) / wpx * W
    ys = Y0 + (np.arange(hpx) + 0.5) / hpx * H
    X, Y = np.meshgrid(xs, ys)
    big = noise(wpx, 91, power=1.9, m=hpx)
    mid = noise(wpx, 92, power=1.3, m=hpx)
    fine = noise(wpx, 93, power=0.6, m=hpx)
    v = np.clip(0.5 * big + 0.3 * mid + 0.2 * fine, 0, 1)
    col = ramp(v, [(0, hexc("4f7a2c")), (0.45, hexc("6c9a38")), (0.75, hexc("8db24a")), (1, hexc("b5c766"))])
    # mown lane with stripes
    lane = 1 - smooth(2.6, 3.4, np.abs(Y))
    stripe = (np.floor((X + 4) / 2.0) % 2) * 2 - 1
    lane_col = col * (1.0 + 0.09 * stripe[..., None]) * np.array([1.02, 1.06, 0.98])
    col = col * (1 - lane[..., None]) + lane_col * lane[..., None]
    # worn dirt patches at the shooting line and in front of the target
    dirt = ramp(noise(wpx, 94, power=1.2, m=hpx), [(0, hexc("7a5a3c")), (1, hexc("a8835a"))])
    for cx, cy, rad in ((0.0, 0.0, 1.9), (TARGET_X - 0.6, 0.0, 1.5), (-1.3, 1.6, 0.9)):
        d = np.sqrt((X - cx) ** 2 + ((Y - cy) * 1.2) ** 2) + (mid - 0.5) * 0.9
        m = 1 - smooth(rad * 0.75, rad, d)
        col = col * (1 - m[..., None]) + dirt * m[..., None]
    # little flowers / clover specks off the lane
    specks = (noise(wpx, 95, power=0.2, m=hpx) > 0.985) & (lane < 0.5)
    col = np.where(specks[..., None], hexc("f4f0d8"), col)
    specks = (noise(wpx, 96, power=0.2, m=hpx) > 0.988) & (lane < 0.5)
    col = np.where(specks[..., None], hexc("f2cf4a"), col)
    return save_image("ground", col)


def smooth(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def smoothf(e0, e1, x):
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3 - 2 * t)


# ------------------------------------------------------------------------------------------
# Materials
# ------------------------------------------------------------------------------------------
def srgb_to_lin(c):
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def make_mat(name, color=None, tex=None, rough=0.75, normal=None, nstrength=0.6, metal=0.0,
             emit=None, emit_strength=0.0, double_sided=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.use_backface_culling = not double_sided
    nt = m.node_tree
    p = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    if tex is not None:
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = tex
        nt.links.new(t.outputs["Color"], p.inputs["Base Color"])
    else:
        p.inputs["Base Color"].default_value = (*srgb_to_lin(hexc(color)), 1)
    p.inputs["Roughness"].default_value = rough
    p.inputs["Metallic"].default_value = metal
    if normal is not None:
        t2 = nt.nodes.new("ShaderNodeTexImage")
        t2.image = normal
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = nstrength
        nt.links.new(t2.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], p.inputs["Normal"])
    if emit:
        p.inputs["Emission Color"].default_value = (*srgb_to_lin(hexc(emit)), 1)
        p.inputs["Emission Strength"].default_value = emit_strength
    return m


def build_materials():
    M = {}
    wl, wln = tex_wood("wood_light", 1, [(0, hexc("8a5a2b")), (0.5, hexc("b98245")), (1, hexc("dcae6e"))])
    wd, wdn = tex_wood("wood_dark", 11, [(0, hexc("3b2114")), (0.5, hexc("5e3620")), (1, hexc("87532f"))], ring_freq=7)
    ww, wwn = tex_wood("wood_weathered", 21, [(0, hexc("5d4a3a")), (0.5, hexc("857161")), (1, hexc("a8968a"))], ring_freq=4)
    st, stn = tex_straw()
    bk, bkn = tex_streaks("bark", 35, [(0, hexc("2e2017")), (0.5, hexc("4f3a2a")), (1, hexc("7a634e"))], stretch=6, power=1.3)
    so, son = tex_soil()
    lt, ltn = tex_leather()
    rk, rkn = tex_blotch("rock", 101, [(0, hexc("6b6862")), (0.5, hexc("8f8a80")), (1, hexc("b8b2a4"))], fine=0.4, nstr=6.0)
    mt, _ = tex_blotch("metal", 111, [(0, hexc("6c7075")), (1, hexc("a9afb5"))], fine=0.5)
    fol = {}
    for key, seed, cols in (
            ("green", 121, ["2f5a22", "467a2c", "6c9c3a", "9cc25a"]),
            ("lime", 131, ["4d6e1e", "6f9128", "98b43a", "c8d66a"]),
            ("autumn", 141, ["8a3a14", "c0621f", "e39a35", "f2c862"]),
            ("pine", 151, ["1d3b26", "2b5233", "3e6d42", "5e8a55"])):
        img, _ = tex_blotch("foliage_" + key, seed, list(zip([0, 0.4, 0.75, 1], [hexc(c) for c in cols])), power=1.4, fine=0.35)
        fol[key] = img
    M["wood_light"] = make_mat("WoodLight", tex=wl, normal=wln, rough=0.6)
    M["wood_dark"] = make_mat("WoodDark", tex=wd, normal=wdn, rough=0.45)
    M["wood_weathered"] = make_mat("WoodWeathered", tex=ww, normal=wwn, rough=0.85)
    M["straw"] = make_mat("Straw", tex=st, normal=stn, rough=0.9, nstrength=0.8)
    M["bark"] = make_mat("Bark", tex=bk, normal=bkn, rough=0.95, nstrength=0.9)
    M["soil"] = make_mat("Soil", tex=so, normal=son, rough=0.95)
    M["leather"] = make_mat("Leather", tex=lt, normal=ltn, rough=0.55)
    M["rock"] = make_mat("Rock", tex=rk, normal=rkn, rough=0.85)
    M["metal"] = make_mat("Metal", tex=mt, rough=0.35, metal=0.85)
    M["feather"] = make_mat("Feather", tex=tex_feather(), rough=0.8, double_sided=True)
    M["fabric"] = make_mat("Bunting", tex=tex_fabric(["d8452f", "f0b43c", "3d9a8b", "f4ecd8", "e07a5f", "5b7fb5"]),
                           rough=0.9, double_sided=True)
    M["target_face"] = make_mat("TargetFace", tex=tex_target_face(), rough=0.8)
    for key, img in fol.items():
        M["foliage_" + key] = make_mat("Foliage" + key.capitalize(), tex=img, rough=0.8)
    M["string"] = make_mat("BowString", color="efe6cf", rough=0.6)
    M["nock"] = make_mat("Nock", color="e0592a", rough=0.4)
    M["paint_red"] = make_mat("PaintRed", color="b8322a", rough=0.4)
    M["paint_dark"] = make_mat("PaintDark", color="1e1b1a", rough=0.4)
    M["paint_cream"] = make_mat("PaintCream", color="f1e6c8", rough=0.5)
    M["twine"] = make_mat("Twine", color="6b4b2a", rough=0.9)
    M["flag"] = make_mat("NeedleFlag", tex=tex_flag(), rough=0.85, double_sided=True)
    M["flag_gold"] = make_mat("FlagGold", color="e0b23c", rough=0.3, metal=0.8)
    # indicators share the colour of their button: amber = aim, red = shoot/power
    M["gauge_fill"] = make_mat("GaugeFill", color=SHOOT_ON, rough=0.35, emit=SHOOT_ON, emit_strength=1.0)
    M["gauge_back"] = make_mat("GaugeBack", color="2a1d16", rough=0.6)
    M["aim"] = make_mat("AimGuide", color=AIM_ON, rough=0.4, emit=AIM_ON, emit_strength=1.0)
    M["btn_aim"] = make_mat("ButtonAim", color=AIM_ON, rough=0.3, emit=AIM_ON, emit_strength=1.0)
    M["btn_shoot"] = make_mat("ButtonShoot", color=SHOOT_ON, rough=0.3, emit=SHOOT_ON, emit_strength=1.0)
    M["btn_wait_ring"] = make_mat("ButtonWaitRing", color=WAIT_RING, rough=0.5)
    M["btn_wait"] = make_mat("ButtonWait", color=WAIT_CAP, rough=0.45)
    M["btn_wait_text"] = make_mat("ButtonWaitText", color="b9ad98", rough=0.5)
    for key, col in (("white", "f7f3ea"), ("yellow", "f5cf3f"), ("pink", "ef8fb0"), ("lavender", "a991d8"),
                     ("mush_red", "c8352b"), ("mush_stem", "efe4cc"), ("blade", "7ea640")):
        M["flower_" + key] = make_mat("Flower" + key.capitalize(), color=col, rough=0.7)
    # popups: bright, slightly emissive so they read in any viewer lighting
    for key, col, e in (("pop_orange", "f07b2a", 0.35), ("pop_orange_light", "ffb347", 0.35),
                        ("pop_gold", "f5c542", 0.4), ("pop_gold_light", "ffe38a", 0.4),
                        ("pop_red", "c9342c", 0.3), ("pop_red_dark", "8e2320", 0.2),
                        ("pop_cream", "fff6dc", 0.5), ("pop_brown", "3b2416", 0.0),
                        ("pop_grey", "c9ced6", 0.25), ("pop_grey_dark", "5c6470", 0.1)):
        M[key] = make_mat(key, color=col, rough=0.35, emit=col, emit_strength=e)
    return M


# ------------------------------------------------------------------------------------------
# Mesh builder
# ------------------------------------------------------------------------------------------
class MB:
    """Collects parts (each with its own material + UVs) into one bmesh."""

    def __init__(self):
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.verify()
        self.mats = []

    def mi(self, mat):
        if mat not in self.mats:
            self.mats.append(mat)
        return self.mats.index(mat)

    def add(self, create, mat, M=None, uv="box", uvs=1.0, axis=2, uvoff=None):
        bm = self.bm
        before = set(bm.faces)
        create(bm)
        faces = [f for f in bm.faces if f not in before]
        verts = list({v for f in faces for v in f.verts})
        off = uvoff if uvoff is not None else (random.random(), random.random())
        for f in faces:
            f.normal_update()
            f.material_index = self.mi(mat)
            if uv == "box":
                n = f.normal
                a = max(range(3), key=lambda i: abs(n[i]))
                if a == axis:
                    ui, vi = [i for i in range(3) if i != a]
                else:
                    ui, vi = 3 - a - axis, axis
                for l in f.loops:
                    co = l.vert.co
                    l[self.uv].uv = (co[ui] * uvs + off[0], co[vi] * uvs + off[1])
            elif uv == "cyl":
                for l in f.loops:
                    co = l.vert.co
                    l[self.uv].uv = (math.atan2(co.y, co.x) / (2 * math.pi) + off[0], co.z * uvs + off[1])
            elif callable(uv):
                for l in f.loops:
                    l[self.uv].uv = uv(l.vert.co)
        if M is not None:
            bmesh.ops.transform(bm, matrix=M, verts=verts)
        return faces

    def build(self, name, coll, parent=None, angle=40, location=None):
        me = bpy.data.meshes.new(name)
        self.bm.normal_update()
        self.bm.to_mesh(me)
        self.bm.free()
        for m in self.mats:
            me.materials.append(m)
        for p in me.polygons:
            p.use_smooth = True
        me.set_sharp_from_angle(angle=math.radians(angle))
        ob = bpy.data.objects.new(name, me)
        coll.objects.link(ob)
        if parent:
            ob.parent = parent
        if location:
            ob.location = location
        return ob


class SplitMB:
    """Like MB, but one mesh per material: build() makes an empty `name` with a child `name_Material` per material
    (a single object if only one material was used)."""

    def __init__(self):
        self.parts = {}

    def add(self, create, mat, *args, **kw):
        if mat not in self.parts:
            self.parts[mat] = MB()
        return self.parts[mat].add(create, mat, *args, **kw)

    def build(self, name, coll, parent=None, angle=40, angles=None, location=None):
        angles = angles or {}
        if len(self.parts) == 1:
            mat, mb = next(iter(self.parts.items()))
            return mb.build(name, coll, parent=parent, angle=angles.get(mat, angle), location=location)
        group = empty(name, coll, parent, loc=location or (0, 0, 0), size=0.5)
        for mat, mb in self.parts.items():
            mb.build(name + "_" + mat.name, coll, parent=group, angle=angles.get(mat, angle))
        return group


def T(x=0, y=0, z=0):
    return Matrix.Translation((x, y, z))


def R(axis, deg):
    return Matrix.Rotation(math.radians(deg), 4, axis)


def S(x, y=None, z=None):
    y = x if y is None else y
    z = x if z is None else z
    return Matrix.Diagonal((x, y, z, 1))


def cyl(r1, r2, z0, z1, seg=8, caps=True):
    def f(bm):
        bmesh.ops.create_cone(bm, cap_ends=caps, cap_tris=False, segments=seg, radius1=r1, radius2=r2,
                              depth=z1 - z0, matrix=T(0, 0, (z0 + z1) / 2))
    return f


def box(sx, sy, sz, bevel=0.0, seg=1):
    def f(bm):
        res = bmesh.ops.create_cube(bm, size=1.0, matrix=S(sx, sy, sz))
        if bevel > 0:
            vs = res["verts"]
            edges = list({e for v in vs for e in v.link_edges})
            bmesh.ops.bevel(bm, geom=edges, offset=bevel, segments=seg, affect="EDGES", profile=0.5,
                            clamp_overlap=True)
    return f


def ico(r, subdiv=2, displace=0.0, seed=0.0, squash=(1, 1, 1)):
    def f(bm):
        res = bmesh.ops.create_icosphere(bm, subdivisions=subdiv, radius=r)
        for v in res["verts"]:
            if displace:
                d = mnoise.noise(v.co * (1.6 / r) + Vector((seed, seed * 0.7, seed * 1.3)))
                v.co *= 1 + displace * d
            v.co = Vector((v.co.x * squash[0], v.co.y * squash[1], v.co.z * squash[2]))
    return f


def uvsphere(r, u=12, v=8, zmin=None):
    def f(bm):
        res = bmesh.ops.create_uvsphere(bm, u_segments=u, v_segments=v, radius=r)
        if zmin is not None:
            kill = [vv for vv in res["verts"] if vv.co.z < zmin - 1e-5]
            bmesh.ops.delete(bm, geom=kill, context="VERTS")
    return f


def prism(points2d, thickness):
    """Polygon in the XZ plane (front faces -Y), extruded along Y (centred)."""
    def f(bm):
        n = len(points2d)
        area = sum(points2d[i][0] * points2d[(i + 1) % n][1] - points2d[(i + 1) % n][0] * points2d[i][1] for i in range(n))
        pts = points2d if area > 0 else list(reversed(points2d))
        front = [bm.verts.new((p[0], -thickness / 2, p[1])) for p in pts]
        back = [bm.verts.new((p[0], thickness / 2, p[1])) for p in pts]
        bm.faces.new(front)
        bm.faces.new(list(reversed(back)))
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((front[j], front[i], back[i], back[j]))
    return f


def sweep(points, radii, seg=8, closed_caps=True, frames=None, profile=None, vscale=1.0):
    """Tube along a polyline. radii: list of r or (rx, ry). UV: u around, v along arc length."""
    def f(bm):
        uvl = bm.loops.layers.uv.verify()
        rings = []
        arc = [0.0]
        for i in range(1, len(points)):
            arc.append(arc[-1] + (Vector(points[i]) - Vector(points[i - 1])).length)
        up_ref = Vector((0, 0, 1))
        for i, p in enumerate(points):
            p = Vector(p)
            a = Vector(points[max(i - 1, 0)])
            b = Vector(points[min(i + 1, len(points) - 1)])
            t = (b - a).normalized()
            if frames:
                n1, n2 = frames[i]
            else:
                ref = up_ref if abs(t.dot(up_ref)) < 0.95 else Vector((1, 0, 0))
                n1 = t.cross(ref).normalized()
                n2 = t.cross(n1).normalized()
            rr = radii[i]
            rx, ry = (rr, rr) if not isinstance(rr, tuple) else rr
            ring = []
            for k in range(seg):
                ang = 2 * math.pi * k / seg
                c, s = math.cos(ang), math.sin(ang)
                if profile:
                    c, s = profile(ang)
                ring.append(bm.verts.new(p + n1 * (c * rx) + n2 * (s * ry)))
            rings.append(ring)
        for i in range(len(rings) - 1):
            for k in range(seg):
                k2 = (k + 1) % seg
                face = bm.faces.new((rings[i][k], rings[i][k2], rings[i + 1][k2], rings[i + 1][k]))
                for l, (uu, vv) in zip(face.loops, ((k, i), (k + 1, i), (k + 1, i + 1), (k, i + 1))):
                    l[uvl].uv = (uu / seg, arc[vv] * vscale)
        if closed_caps:
            bm.faces.new(list(reversed(rings[0])))
            bm.faces.new(rings[-1])
    return f


def text_mesh(body, size=1.0, extrude=0.08, bevel=0.03, offset=0.0, spacing=1.0):
    cu = bpy.data.curves.new("tmp_text", "FONT")
    cu.body = body
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    cu.size = size
    cu.extrude = extrude
    cu.bevel_depth = bevel
    cu.bevel_resolution = 1
    cu.resolution_u = 5
    cu.offset = offset
    cu.space_character = spacing
    ob = bpy.data.objects.new("tmp_text", cu)
    bpy.context.scene.collection.objects.link(ob)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    bpy.data.objects.remove(ob)
    bpy.data.curves.remove(cu)
    return me


def from_mesh(me):
    def f(bm):
        bm.from_mesh(me)
    return f


def new_coll(name):
    c = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(c)
    return c


def empty(name, coll, parent=None, loc=(0, 0, 0), size=0.2):
    e = bpy.data.objects.new(name, None)
    e.empty_display_size = size
    e.location = loc
    coll.objects.link(e)
    if parent:
        e.parent = parent
    return e


# ------------------------------------------------------------------------------------------
# Arrow
# ------------------------------------------------------------------------------------------
def arrow_parts(mb, M, mats, M_place):
    """Arrow along +Z with the tip at z=0 (canonical), then M_place applied."""
    L = ARROW_LEN
    # broadhead: flattened 4-sided cone => two-bladed head
    mb.add(cyl(0.12, 0.0, 0.0, 0.3, seg=4), mats["metal"], M_place @ S(0.35, 1, 1) @ R("X", 180) @ T(0, 0, -0.3), uvs=2)
    mb.add(cyl(0.045, 0.04, 0.26, 0.38, seg=10), mats["metal"], M_place, uvs=2)
    mb.add(cyl(0.035, 0.035, 0.36, L - 0.06, seg=10), mats["wood_light"], M_place, uvs=0.8)
    for z0, z1, m in ((L - 0.62, L - 0.58, "paint_red"), (L - 0.56, L - 0.545, "paint_dark"), (L - 0.53, L - 0.515, "paint_red")):
        mb.add(cyl(0.038, 0.038, z0, z1, seg=10), mats[m], M_place, uvs=1)
    mb.add(cyl(0.04, 0.045, L - 0.07, L, seg=10), mats["nock"], M_place, uvs=1)
    vane = [(0.0, 0.0), (0.02, 0.10), (0.3, 0.14), (0.42, 0.0)]  # (along, out) in metres
    for i in range(3):
        red = i != 0
        pts = [(0.036 + out, L - 0.08 - along) for along, out in vane]
        u0 = 0.0 if red else 0.5

        def vuv(co, u0=u0):
            return (u0 + 0.45 * (co.x - 0.036) / 0.15, (co.z - (L - 0.5)) / 0.42)
        mb.add(prism(pts, 0.008), mats["feather"], M_place @ R("Z", 90 + i * 120), uv=vuv)


def build_arrow(mats):
    coll = new_coll("Arrow")
    mb = MB()
    # canonical +Z -> Blender -Y (= Unity +Z). Tip at origin, shaft extends to +Y.
    arrow_parts(mb, None, mats, R("X", -90))
    return coll, mb.build("Arrow", coll, angle=50)


# ------------------------------------------------------------------------------------------
# Shooter: bow on a tripod stand
# ------------------------------------------------------------------------------------------
def bow_curve(s):
    """s in [-1, 1] -> (x, z) of the bow centre line (grip at 0, tips at |s|=1)."""
    x = -0.45 * s * s
    t = max(0.0, abs(s) - 0.72) / 0.28
    x += 0.12 * t * t
    return x, BOW_HALF * s


def build_shooter(mats, arrow_mesh_fn):
    coll = new_coll("Shooter")
    root = empty("Shooter", coll)

    # --- stand (static) ---
    mb = MB()
    # single post behind the bow (keeps the limbs free), short splayed feet at the bottom
    py = 0.2
    mb.add(box(0.13, 0.13, BOW_PIVOT_Z + 0.1, bevel=0.02, seg=2), mats["wood_light"], T(0, py, (BOW_PIVOT_Z + 0.1) / 2 + 0.05), uvs=1)
    mb.add(cyl(0.1, 0.09, 0.0, 0.18, seg=12), mats["wood_dark"], T(0, py, 0.08), uvs=1)
    for a in (0, 90, 180, 270):
        ar = math.radians(a + 45)
        foot = Vector((0.75 * math.cos(ar), py + 0.75 * math.sin(ar), 0.04))
        top = Vector((0.0, py, 0.55))
        d = top - foot
        rot = d.to_track_quat("Z", "Y").to_matrix().to_4x4()
        mb.add(box(0.09, 0.09, d.length, bevel=0.015), mats["wood_light"], T(*foot) @ rot @ T(0, 0, d.length / 2), uvs=1)
        mb.add(cyl(0.06, 0.06, -0.04, 0.0, seg=8), mats["metal"], T(foot.x, foot.y, 0.04), uvs=2)
    # yoke head with a metal axle into the bow riser
    mb.add(box(0.2, 0.14, 0.26, bevel=0.03, seg=2), mats["wood_dark"], T(0, py, BOW_PIVOT_Z), uvs=1)
    mb.add(cyl(0.035, 0.035, 0.0, py, seg=10), mats["metal"], T(0, 0.0, BOW_PIVOT_Z) @ R("X", -90), uvs=2)
    mb.add(cyl(0.07, 0.07, py + 0.07, py + 0.1, seg=12), mats["metal"], T(0, 0.0, BOW_PIVOT_Z) @ R("X", -90), uvs=2)
    # a plank to stand on
    for k in range(6):
        mb.add(box(0.36, 2.2, 0.07, bevel=0.012), mats["wood_weathered"],
               T(-1.1 + k * 0.385, 0.3, 0.035) @ R("Z", random.uniform(-1.2, 1.2)), uvs=1, axis=1)
    stand = mb.build("Stand", coll, parent=root, angle=35)

    # --- bow (rotates around BowPivot, Blender Y axis) ---
    pivot = empty("BowPivot", coll, root, loc=(0, 0, BOW_PIVOT_Z))
    mb = MB()
    N = 64
    ss = [-1 + 2 * i / N for i in range(N + 1)]
    pts, radii, frames = [], [], []
    for s in ss:
        x, z = bow_curve(s)
        pts.append((x, 0.0, z))
    for i, s in enumerate(ss):
        a = Vector(pts[max(i - 1, 0)])
        b = Vector(pts[min(i + 1, N)])
        t = (b - a).normalized()
        n1 = Vector((t.z, 0, -t.x))  # in-plane normal (thickness)
        n2 = Vector((0, 1, 0))       # width
        frames.append((n1, n2))
        a_s = abs(s)
        riser = 1 - smoothf(0.18, 0.3, a_s)
        thick = 0.03 + 0.035 * (1 - a_s) + 0.05 * riser
        width = 0.045 + 0.05 * (1 - a_s ** 1.5) + 0.02 * riser
        radii.append((thick, width))

    def rounded(ang):
        c, s = math.cos(ang), math.sin(ang)
        k = 0.45
        return (math.copysign(abs(c) ** k, c), math.copysign(abs(s) ** k, s))

    # split into limb / riser / limb segments for materials
    def seg_range(i0, i1, mat):
        mb.add(sweep(pts[i0:i1 + 1], radii[i0:i1 + 1], seg=10, frames=frames[i0:i1 + 1], profile=rounded, vscale=0.8),
               mat, uv=None)
    i_a, i_b = int(N * 0.38), int(N * 0.62)
    seg_range(0, i_a, mats["wood_light"])
    seg_range(i_a, i_b, mats["wood_dark"])
    seg_range(i_b, N, mats["wood_light"])
    # leather grip + arrow rest
    gpts = [(bow_curve(s)[0] - 0.005, 0, bow_curve(s)[1]) for s in [-0.12 + 0.24 * i / 8 for i in range(9)]]
    mb.add(sweep(gpts, [(0.1, 0.085)] * 9, seg=12, vscale=2.0), mats["leather"], uv=None)
    mb.add(box(0.12, 0.08, 0.03, bevel=0.01), mats["wood_dark"], T(0.02, ARROW_Y + 0.02, ARROW_Z - 0.05), uvs=2)
    # tip caps
    for sgn in (-1, 1):
        x, z = bow_curve(sgn)
        mb.add(ico(0.04, 1), mats["paint_dark"], T(x, 0, z), uv=None)
    mb.build("Bow", coll, parent=pivot, angle=60)

    # strings: two halves, origin at the limb tip, pointing to the nock point (rotated by the graph)
    tip_x, _ = bow_curve(1)
    for name, sgn in (("StringTop", 1), ("StringBottom", -1)):
        mb = MB()
        length = STRING_TOP_LEN if sgn > 0 else STRING_BOTTOM_LEN
        mb.add(cyl(0.016, 0.016, 0, length + 0.01, seg=6), mats["string"], R("X", 180) if sgn > 0 else None, uv=None)
        o = mb.build(name, coll, parent=pivot, angle=30)
        o.location = (tip_x, 0, sgn * BOW_HALF)

    # nocked arrow (moves back with the draw); ShootStart sits at its tip
    nock = empty("NockedArrow", coll, pivot, loc=(tip_x + ARROW_LEN, ARROW_Y, ARROW_Z))
    mb = MB()
    arrow_mesh_fn(mb, R("Y", -90) @ R("Z", 90))  # canonical +Z -> -X (shaft towards the string), blade faces -Y
    mb.build("NockedArrowMesh", coll, parent=nock, angle=50)
    empty("ShootStart", coll, nock, size=0.1)

    # aim guide (chevrons in front of the arrow)
    mb = MB()
    for k in range(5):
        sc = 1.7 * (1.0 - k * 0.13)
        chev = [(-0.12 * sc, 0.12 * sc), (0.0, 0.0), (-0.12 * sc, -0.12 * sc), (-0.06 * sc, -0.12 * sc),
                (0.06 * sc, 0.0), (-0.06 * sc, 0.12 * sc)]
        x0 = tip_x + ARROW_LEN + 0.55 + k * 0.6
        mb.add(prism([(x0 + p[0], p[1]) for p in chev], 0.05), mats["aim"], T(0, ARROW_Y, ARROW_Z), uv=None)
    mb.build("AimGuide", coll, parent=pivot, angle=30)
    return coll


# ------------------------------------------------------------------------------------------
# Target
# ------------------------------------------------------------------------------------------
def build_target(mats):
    coll = new_coll("Target")
    root = empty("Target", coll)
    # easel
    mb = MB()
    for sgn in (-1, 1):
        a = Vector((0.12, sgn * 0.95, 0.0))
        b = Vector((0.42, sgn * 0.55, FACE_Z + BOSS_R + 0.35))
        d = b - a
        mb.add(box(0.12, 0.12, d.length, bevel=0.015), mats["wood_weathered"],
               T(*a) @ d.to_track_quat("Z", "Y").to_matrix().to_4x4() @ T(0, 0, d.length / 2), uvs=1)
    back_a, back_b = Vector((1.9, 0, 0)), Vector((0.42, 0, FACE_Z + BOSS_R + 0.25))
    d = back_b - back_a
    mb.add(box(0.12, 0.12, d.length, bevel=0.015), mats["wood_weathered"],
           T(*back_a) @ d.to_track_quat("Z", "Y").to_matrix().to_4x4() @ T(0, 0, d.length / 2), uvs=1)
    shelf_z = FACE_Z - BOSS_R - 0.04
    mb.add(box(0.62, 2.3, 0.1, bevel=0.015), mats["wood_weathered"], T(0.1, 0, shelf_z), uvs=1, axis=1)
    mb.add(box(0.1, 1.7, 0.1, bevel=0.015), mats["wood_weathered"], T(0.4, 0, FACE_Z + BOSS_R + 0.18), uvs=1, axis=1)
    mb.add(box(0.08, 1.85, 0.08, bevel=0.012), mats["wood_weathered"], T(0.25, 0, 0.6), uvs=1, axis=1)
    mb.build("Easel", coll, parent=root, angle=35)

    # boss (wobbles when hit), origin at the face centre height
    boss_pivot = empty("Boss", coll, root, loc=(0.0, 0.0, FACE_Z))
    mb = MB()
    segs = 48
    D = BOSS_DEPTH
    # straw body with rounded rims: lathe along X
    prof = [(-D / 2, BOSS_R - 0.06), (-D / 2 + 0.03, BOSS_R - 0.01), (-D / 2 + 0.08, BOSS_R),
            (0.0, BOSS_R + 0.015), (D / 2 - 0.08, BOSS_R), (D / 2 - 0.03, BOSS_R - 0.01), (D / 2, BOSS_R - 0.06)]
    mb.add(sweep([(p[0] - 0.0, 0, 0) for p in prof], [p[1] for p in prof], seg=segs, closed_caps=False,
                 frames=[(Vector((0, 1, 0)), Vector((0, 0, 1)))] * len(prof), vscale=1.5),
           mats["straw"], uv=lambda co: (co.x * 1.5, math.atan2(co.z, co.y) / math.pi * 3.0))
    # back cap (straw) + front face (painted)
    def disc(x, r, flip):
        def f(bm):
            vs = [bm.verts.new((x, r * math.cos(2 * math.pi * k / segs), r * math.sin(2 * math.pi * k / segs)))
                  for k in range(segs)]
            bm.faces.new(list(reversed(vs)) if flip else vs)
        return f
    mb.add(disc(D / 2, BOSS_R - 0.06, False), mats["straw"], uvs=0.8, axis=2)
    rim = BOSS_R - 0.06
    mb.add(disc(-D / 2, rim, True), mats["target_face"],
           uv=lambda co: (0.5 + co.y / (2 * TEX_FACE_EXTENT * FACE_R), 0.5 + co.z / (2 * TEX_FACE_EXTENT * FACE_R)))
    # twine bindings around the rim
    for xx in (-0.1, 0.1):
        mb.add(sweep([(xx - 0.012, 0, 0), (xx + 0.012, 0, 0)], [BOSS_R + 0.02] * 2, seg=segs, closed_caps=False,
                     frames=[(Vector((0, 1, 0)), Vector((0, 0, 1)))] * 2), mats["twine"], uv=None)
    boss = mb.build("BossMesh", coll, parent=boss_pivot, angle=50)
    face = empty("FaceCenter", coll, boss_pivot, loc=(-D / 2, 0, 0), size=0.3)
    return coll


# ------------------------------------------------------------------------------------------
# Popups (face Blender -Y = the camera)
# ------------------------------------------------------------------------------------------
def star_points(n, r_out, r_in, rot=0.0):
    pts = []
    for k in range(2 * n):
        r = r_out if k % 2 == 0 else r_in
        a = math.pi * k / n + rot
        pts.append((r * math.cos(a), r * math.sin(a)))
    return pts


def add_text(mb, body, size, mat_fill, mat_outline, y, spacing=1.0):
    me_fill = text_mesh(body, size=size, extrude=0.06, bevel=0.025, offset=0.0, spacing=spacing)
    me_out = text_mesh(body, size=size, extrude=0.05, bevel=0.02, offset=0.06, spacing=spacing)
    mb.add(from_mesh(me_out), mat_outline, T(0, y + 0.06, 0) @ R("X", 90), uv=None)
    mb.add(from_mesh(me_fill), mat_fill, T(0, y - 0.04, 0) @ R("X", 90), uv=None)


def build_popups(mats):
    coll = new_coll("Popups")
    root = empty("Popups", coll)

    # HIT!
    p = empty("PopupHit", coll, root)
    mb = MB()
    mb.add(prism(star_points(14, 1.55, 1.2, 0.1), 0.14), mats["pop_orange"], T(0, 0.12, 0), uv=None)
    mb.add(prism(star_points(14, 1.32, 1.02, 0.1), 0.06), mats["pop_orange_light"], T(0, 0.02, 0), uv=None)
    add_text(mb, "HIT!", 0.95, mats["pop_cream"], mats["pop_brown"], -0.06)
    mb.build("PopupHitMesh", coll, parent=p, angle=40)

    # BULLSEYE!
    p = empty("PopupBullseye", coll, root)
    mb = MB()
    mb.add(prism(star_points(18, 1.9, 1.5, 0.05), 0.14), mats["pop_gold"], T(0, 0.2, 0.05), uv=None)
    mb.add(prism(star_points(18, 1.62, 1.3, 0.05), 0.06), mats["pop_gold_light"], T(0, 0.1, 0.05), uv=None)
    w, h = 2.6, 0.5
    banner = [(-w, -h), (w, -h), (w + 0.12, 0.0), (w, h), (-w, h), (-w - 0.12, 0.0)]
    mb.add(prism(banner, 0.12), mats["pop_red"], T(0, 0.0, 0), uv=None)
    for sgn in (-1, 1):
        tail = [(sgn * 2.3, -0.75), (sgn * 3.35, -0.75), (sgn * 3.05, -0.4), (sgn * 3.35, -0.05), (sgn * 2.3, -0.05)]
        if sgn < 0:
            tail = list(reversed(tail))
        mb.add(prism(tail, 0.1), mats["pop_red_dark"], T(0, 0.12, 0), uv=None)
    add_text(mb, "BULLSEYE!", 0.72, mats["pop_cream"], mats["pop_brown"], -0.1, spacing=1.05)
    for (x, z, s) in ((-2.4, 1.3, 0.35), (2.5, 1.2, 0.28), (2.9, -1.2, 0.22), (-2.8, -1.0, 0.25), (0.2, 2.15, 0.22)):
        mb.add(prism(star_points(4, s, s * 0.32), 0.06), mats["pop_gold_light"], T(x, -0.05, z), uv=None)
    mb.build("PopupBullseyeMesh", coll, parent=p, angle=40)

    # MISS (little dust cloud)
    p = empty("PopupMiss", coll, root)
    mb = MB()
    for (x, z, r) in ((-0.9, -0.1, 0.62), (-0.25, 0.25, 0.75), (0.55, 0.15, 0.68), (1.05, -0.15, 0.5), (0.1, -0.3, 0.6)):
        mb.add(cyl(r, r, -0.06, 0.06, seg=20), mats["pop_grey"], T(x, 0.1, z) @ R("X", 90), uv=None)
    add_text(mb, "MISS", 0.62, mats["pop_grey_dark"], mats["pop_cream"], -0.04)
    mb.build("PopupMissMesh", coll, parent=p, angle=40)
    return coll


# ------------------------------------------------------------------------------------------
# Buttons: sign boards with a big push button (cap moves along +Y when pressed)
#   Buttons / Button / ButtonBase, ButtonLabel<Face>, ButtonCap / ButtonCap<Face>  (Face = Aim, Shoot, Wait)
#   The graph shows one label + cap per phase; clicks anywhere on the stand go to "Button".
# ------------------------------------------------------------------------------------------
BOARD_Z, BOARD_W, BOARD_H, BOARD_D = 1.3, 2.5, 1.6, 0.12
CAP_Z = 1.62
LABEL_Z = BOARD_Z - 0.48


def in_button_zone(x, y):
    return ((abs(x - BUTTON_POS[0]) < BUTTON_ZONE[0] and abs(y - BUTTON_POS[1]) < BUTTON_ZONE[1]) or
            (abs(x - GAUGE_POS[0]) < GAUGE_ZONE[0] and abs(y - GAUGE_POS[1]) < GAUGE_ZONE[1]))


def symbol_crosshair(mb, mat, y):
    """Aim: ring with four ticks and a dot (cap face lies in the XZ plane, front = -Y)."""
    n = 28
    ring = [(0.15 * math.cos(2 * math.pi * k / n), y, 0.15 * math.sin(2 * math.pi * k / n)) for k in range(n + 1)]
    mb.add(sweep(ring, [0.022] * len(ring), seg=6), mat, uv=None)
    for a in (0, 90, 180, 270):
        mb.add(box(0.15, 0.035, 0.035), mat, R("Y", a) @ T(0.175, y, 0), uv=None)
    mb.add(ico(0.035, 1), mat, T(0, y, 0), uv=None)


def symbol_arrow(mb, mat, y):
    """Shoot: arrow flying towards the target (+X)."""
    pts = [(-0.23, -0.03), (0.05, -0.03), (0.05, -0.1), (0.23, 0.0), (0.05, 0.1), (0.05, 0.03), (-0.23, 0.03)]
    mb.add(prism(pts, 0.03), mat, T(0, y, 0) @ R("Y", -18), uv=None)
    for sz in (-1, 1):  # fletching
        mb.add(prism([(-0.21, 0.0), (-0.11, 0.0), (-0.19, 0.085 * sz), (-0.29, 0.085 * sz)], 0.03), mat,
               T(0, y, 0) @ R("Y", -18), uv=None)


def symbol_hourglass(mb, mat, y):
    """Wait: hourglass."""
    mb.add(prism([(-0.12, 0.15), (0.12, 0.15), (0.025, 0.0), (0.12, -0.15), (-0.12, -0.15), (-0.025, 0.0)], 0.03),
           mat, T(0, y, 0), uv=None)
    for sz in (-1, 1):
        mb.add(box(0.3, 0.035, 0.035), mat, T(0, y, sz * 0.17), uv=None)


BUTTON_FACES = (  # name, label, ring material, label material, cap material, symbol, symbol material
    ("Aim", "LOCK AIM", "btn_aim", "paint_cream", "btn_aim", symbol_crosshair, "pop_brown"),
    ("Shoot", "SHOOT!", "btn_shoot", "paint_cream", "btn_shoot", symbol_arrow, "pop_brown"),
    ("Wait", "WAIT...", "btn_wait_ring", "btn_wait_text", "btn_wait", symbol_hourglass, "btn_wait_text"),
)


def build_buttons(mats):
    coll = new_coll("Buttons")
    root = empty("Buttons", coll)
    front = -BOARD_D / 2
    bx, by = BUTTON_POS
    stand = empty("Button", coll, root, loc=(bx, by, ground_h(bx, by) - 0.05))

    mb = MB()
    # posts + feet
    for sx in (-1, 1):
        mb.add(box(0.15, 0.15, 2.35, bevel=0.02, seg=2), mats["wood_light"], T(sx * 1.0, 0.13, 1.17), uvs=1)
        mb.add(box(0.22, 0.6, 0.12, bevel=0.02), mats["wood_dark"], T(sx * 1.0, 0.13, 0.06), uvs=1)
    # board with a light frame
    mb.add(box(BOARD_W + 0.16, 0.06, BOARD_H + 0.16, bevel=0.02), mats["wood_light"], T(0, 0.05, BOARD_Z), uvs=1)
    mb.add(box(BOARD_W, BOARD_D, BOARD_H, bevel=0.02, seg=2), mats["wood_dark"], T(0, 0, BOARD_Z), uvs=1, axis=0)
    # little gable roof
    for sgn in (-1, 1):
        mb.add(box(BOARD_W + 0.5, 0.5, 0.06, bevel=0.015), mats["wood_weathered"],
               T(0, sgn * 0.19, BOARD_Z + BOARD_H / 2 + 0.32) @ R("X", -sgn * 32), uvs=1, axis=0)
    # metal bezel around the button
    mb.add(cyl(0.5, 0.5, 0.0, 0.04, seg=32), mats["metal"], T(0, front, CAP_Z) @ R("X", 90), uvs=2)
    mb.build("ButtonBase", coll, parent=stand, angle=40)

    # labels: coloured ring around the bezel + text; origin in the board centre so they can pop in
    for face, text, ring_mat, text_mat, _, _, _ in BUTTON_FACES:
        mb = MB()
        mb.add(cyl(0.44, 0.44, 0.0, 0.05, seg=32), mats[ring_mat], T(0, 0, CAP_Z - BOARD_Z) @ R("X", 90), uv=None)
        me = text_mesh(text, size=0.42, extrude=0.02, bevel=0.008, spacing=1.05)
        mb.add(from_mesh(me), mats[text_mat], T(0, -0.02, LABEL_Z - BOARD_Z) @ R("X", 90), uv=None)
        mb.build("ButtonLabel" + face, coll, parent=stand, angle=40, location=(0, front, BOARD_Z))

    # cap pivot sits on the bezel; the cap sticks out towards the camera (-Y)
    cap = empty("ButtonCap", coll, stand, loc=(0, front - 0.05, CAP_Z), size=0.1)
    for face, _, _, _, cap_mat, symbol, symbol_mat in BUTTON_FACES:
        mb = MB()
        mb.add(cyl(0.36, 0.33, 0.0, 0.14, seg=32), mats[cap_mat], R("X", 90), uv=None)
        mb.add(cyl(0.33, 0.27, 0.14, 0.19, seg=32), mats[cap_mat], R("X", 90), uv=None)
        symbol(mb, mats[symbol_mat], -0.2)
        mb.build("ButtonCap" + face, coll, parent=cap, angle=40)

    # power gauge on its own post beside the table; the graph scales PowerFillPivot along Z (origin at the bottom)
    gx, gy = GAUGE_POS
    gauge = empty("PowerGauge", coll, root, loc=(gx, gy, ground_h(gx, gy) - 0.05))
    mb = MB()
    mb.add(box(0.16, 0.16, 2.3, bevel=0.02), mats["wood_light"], T(0, 0.13, 1.15), uvs=1)
    mb.add(box(0.22, 0.6, 0.12, bevel=0.02), mats["wood_dark"], T(0, 0.13, 0.06), uvs=1)
    mb.add(box(0.56, 0.1, 1.7, bevel=0.03, seg=2), mats["wood_dark"], T(0, 0, 1.25), uvs=1)
    mb.add(box(0.42, 0.02, 1.52), mats["gauge_back"], T(0, -0.055, 1.25), uv=None)
    for k in range(9):
        z = 0.49 + k * 0.19
        mb.add(box(0.08 if k % 2 else 0.13, 0.02, 0.025), mats["paint_cream"], T(0.21, -0.065, z), uv=None)
    mb.build("PowerGaugeStand", coll, parent=gauge, angle=35)
    mb = MB()
    mb.add(box(0.36, 0.03, 1.48), mats["gauge_fill"], T(0, 0, 0.74), uv=None)
    fill_pivot = empty("PowerFillPivot", coll, gauge, loc=(0, -0.07, 0.51))
    mb.build("PowerFill", coll, parent=fill_pivot, angle=30)
    return coll


# ------------------------------------------------------------------------------------------
# Environment
# ------------------------------------------------------------------------------------------
ISL_C = Vector((11.25, 1.0))   # island spans x -3.3 .. 25.8 (shooter at 0, target easel up to 24.7), y -6.8 .. 8.8
ISL_A, ISL_B = 14.55, 7.8


def isl_radius(a):
    c, s = math.cos(a), math.sin(a)
    r = (abs(c / ISL_A) ** 4 + abs(s / ISL_B) ** 4) ** -0.25
    return r * (1 + 0.025 * math.sin(3 * a + 1) + 0.015 * math.sin(7 * a + 2) + 0.01 * math.sin(13 * a))


def ground_h(x, y):
    lane = 1 - smoothf(2.8, 4.6, abs(y))
    bumps = 0.18 + 0.12 * math.sin(x * 0.55 + 1.3) * math.cos(y * 0.7) + 0.1 * mnoise.noise(Vector((x * 0.15, y * 0.15, 0.3)))
    hill = 0.9 * smoothf(3.8, 7.8, y) + 0.25 * smoothf(-4.4, -6.8, y)
    return (1 - lane) * (bumps + hill)


def build_environment(mats):
    coll = new_coll("Environment")
    root = empty("Environment", coll)

    # ---- ground island ----
    A, RINGS = 144, 26
    X0, Y0 = ISL_C.x - ISL_A * 1.05, ISL_C.y - ISL_B * 1.05
    W, H = ISL_A * 2.1, ISL_B * 2.1
    ground_mat = make_mat("Ground", tex=tex_ground(X0, Y0, W, H), rough=0.95)
    mats["ground"] = ground_mat

    def guv(co):
        return ((co.x - X0) / W, (co.y - Y0) / H)

    def ground_top(bm):
        center = bm.verts.new((ISL_C.x, ISL_C.y, ground_h(ISL_C.x, ISL_C.y)))
        rings = []
        for i in range(1, RINGS + 1):
            t = (i / RINGS) ** 0.85
            ring = []
            for j in range(A):
                a = 2 * math.pi * j / A
                r = isl_radius(a) * t
                x, y = ISL_C.x + r * math.cos(a), ISL_C.y + r * math.sin(a)
                ring.append(bm.verts.new((x, y, ground_h(x, y))))
            rings.append(ring)
        for j in range(A):
            bm.faces.new((center, rings[0][j], rings[0][(j + 1) % A]))
        for i in range(RINGS - 1):
            for j in range(A):
                j2 = (j + 1) % A
                bm.faces.new((rings[i][j], rings[i + 1][j], rings[i + 1][j2], rings[i][j2]))
        # grass lip
        edge = rings[-1]
        lip = []
        for v in edge:
            d = Vector((v.co.x - ISL_C.x, v.co.y - ISL_C.y, 0)).normalized()
            lip.append(bm.verts.new(v.co + d * 0.12 + Vector((0, 0, -0.18))))
        for j in range(A):
            j2 = (j + 1) % A
            bm.faces.new((edge[j], lip[j], lip[j2], edge[j2]))
        bm.verts.ensure_lookup_table()
        ground_top.lip = lip

    mb = SplitMB()
    mb.add(ground_top, ground_mat, uv=guv)
    lip = ground_top.lip

    # soil skirt: tapered floating island
    def skirt(bm):
        prev = [bm.verts.new(v.co) for v in lip]  # own copy of the grass lip: soil is a separate mesh
        perim = 0.0
        for depth, scale, jit in ((-0.9, 0.985, 0.15), (-1.9, 0.93, 0.3), (-2.8, 0.78, 0.35), (-3.5, 0.5, 0.3)):
            ring = []
            for j, v in enumerate(lip):
                d = Vector((v.co.x - ISL_C.x, v.co.y - ISL_C.y, 0))
                n = mnoise.noise(Vector((v.co.x * 0.3, v.co.y * 0.3, depth)))
                p = Vector((ISL_C.x, ISL_C.y, 0)) + d * (scale + 0.03 * n)
                p.z = depth + jit * n
                ring.append(bm.verts.new(p))
            for j in range(A):
                j2 = (j + 1) % A
                bm.faces.new((prev[j], ring[j], ring[j2], prev[j2]))
            prev = ring
        bottom = bm.verts.new((ISL_C.x, ISL_C.y, -4.1))
        for j in range(A):
            bm.faces.new((prev[j], bottom, prev[(j + 1) % A]))

    def soil_uv(co):
        a = math.atan2(co.y - ISL_C.y, co.x - ISL_C.x)
        return (a / (2 * math.pi) * 14.0, co.z * 0.3)
    mb.add(skirt, mats["soil"], uv=soil_uv)

    # grass tufts (same ground texture => colour matches the ground below)
    def tuft(bm, x, y, hscale):
        z = ground_h(x, y)
        for k in range(3):
            a = random.uniform(0, 2 * math.pi)
            h = random.uniform(0.18, 0.38) * hscale
            lean = Vector((math.cos(a), math.sin(a), 0)) * random.uniform(0.04, 0.12)
            side = Vector((-math.sin(a), math.cos(a), 0)) * 0.035
            base = Vector((x, y, z - 0.02)) + Vector((math.cos(a), math.sin(a), 0)) * 0.03
            vs = [bm.verts.new(base - side), bm.verts.new(base + side), bm.verts.new(base + lean + Vector((0, 0, h)))]
            bm.faces.new(vs)
            bm.faces.new(list(reversed([bm.verts.new(v.co) for v in vs])))

    blade_mat = make_mat("GrassBlade", tex=bpy.data.images["ground"], rough=0.9)
    for _ in range(520):
        a = random.uniform(0, 2 * math.pi)
        r = isl_radius(a) * math.sqrt(random.uniform(0, 0.97))
        x, y = ISL_C.x + r * math.cos(a), ISL_C.y + r * math.sin(a)
        in_lane = abs(y) < 3.0
        if in_lane and random.random() < 0.85:
            continue
        if in_button_zone(x, y):
            scratch = bmesh.new()
            tuft(scratch, x, y, 1.0)  # consume the same random numbers
            scratch.free()
            continue
        mb.add(lambda bm, x=x, y=y, s=(0.5 if in_lane else 1.0): tuft(bm, x, y, s), blade_mat,
               uv=lambda co: guv(co))
    mb.build("Island", coll, parent=root, angle=70)

    # ---- trees, bushes, rocks ----
    trees, bushes, flowers, mushrooms = SplitMB(), SplitMB(), SplitMB(), SplitMB()
    rocks, fence, bales, barrel, bunting = SplitMB(), SplitMB(), SplitMB(), SplitMB(), SplitMB()

    def tree(x, y, s, fol):
        z = ground_h(x, y) - 0.1
        h = 3.2 * s
        lean = Vector((random.uniform(-0.25, 0.25), random.uniform(-0.15, 0.15), 0))
        pts = [Vector((x, y, z)) + lean * (t * t) + Vector((0, 0, h * t)) for t in (0, 0.25, 0.5, 0.75, 1.0)]
        trees.add(sweep([tuple(p) for p in pts], [0.32 * s, 0.24 * s, 0.2 * s, 0.17 * s, 0.13 * s], seg=9, vscale=0.6),
                  mats["bark"], uv=None)
        for k in range(2):
            a = random.uniform(0, 2 * math.pi)
            b0 = pts[2] + Vector((0, 0, random.uniform(0, 0.6) * s))
            b1 = b0 + Vector((math.cos(a) * 1.0 * s, math.sin(a) * 0.6 * s, 0.9 * s))
            trees.add(sweep([tuple(b0), tuple((b0 + b1) / 2), tuple(b1)], [0.11 * s, 0.08 * s, 0.05 * s], seg=7),
                      mats["bark"], uv=None)
        top = pts[-1]
        blobs = [(0, 0, 0.6, 1.6)] + [(random.uniform(-1.1, 1.1), random.uniform(-0.7, 0.7), random.uniform(-0.2, 0.8),
                                        random.uniform(0.9, 1.3)) for _ in range(random.randint(3, 5))]
        for bx, by, bz, br in blobs:
            trees.add(ico(br * s, 2, displace=0.22, seed=random.uniform(0, 100), squash=(1, 1, 0.85)),
                        mats["foliage_" + fol], T(top.x + bx * s, top.y + by * s, top.z + bz * s), uvs=0.35)

    def pine(x, y, s):
        z = ground_h(x, y) - 0.1
        trees.add(cyl(0.22 * s, 0.12 * s, 0, 1.4 * s, seg=8), mats["bark"], T(x, y, z), uvs=0.8)
        for k, (r, z0, hh) in enumerate(((1.6, 0.9, 2.0), (1.25, 1.8, 1.8), (0.95, 2.6, 1.6), (0.6, 3.3, 1.3))):
            def layer(bm, r=r * s, hh=hh * s):
                res = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=14, radius1=r, radius2=0.0,
                                            depth=hh, matrix=T(0, 0, hh / 2))
                for v in res["verts"]:
                    if v.co.z < 1e-4 and v.co.xy.length > 1e-3:
                        ang = math.atan2(v.co.y, v.co.x)
                        idx = round(ang / (2 * math.pi / 14))
                        f = 1.12 if idx % 2 == 0 else 0.86
                        v.co.x *= f
                        v.co.y *= f
                        v.co.z -= 0.12 * r if idx % 2 == 0 else 0
            trees.add(layer, mats["foliage_pine"], T(x, y, z + z0 * s) @ R("Z", random.uniform(0, 60)), uvs=0.4)

    def bush(x, y, s, fol="green"):
        z = ground_h(x, y)
        for k in range(3):
            bushes.add(ico(random.uniform(0.45, 0.7) * s, 2, displace=0.25, seed=random.uniform(0, 100), squash=(1.2, 1, 0.75)),
                        mats["foliage_" + fol], T(x + random.uniform(-0.6, 0.6) * s, y + random.uniform(-0.3, 0.3) * s,
                                                   z + 0.25 * s), uvs=0.5)

    def rock(x, y, s):
        z = ground_h(x, y)
        rocks.add(ico(s, 2, displace=0.3, seed=random.uniform(0, 100), squash=(1.2, 1, 0.6)), mats["rock"],
                  T(x, y, z + 0.05) @ R("Z", random.uniform(0, 180)), uvs=0.6)

    # back row
    for (x, y, s, f) in ((-2.2, 6.6, 1.1, "green"), (2.8, 7.5, 1.3, "autumn"), (6.6, 7.7, 1.35, "green"),
                         (10.6, 7.6, 1.2, "lime"), (14.6, 7.9, 1.4, "autumn"), (18.6, 7.4, 1.25, "green"),
                         (22.6, 6.6, 1.3, "lime"), (25.0, 4.2, 1.0, "autumn"), (4.6, 8.3, 1.0, "lime")):
        tree(x, y, s, f)
    for (x, y, s) in ((0.4, 7.2, 0.95), (12.6, 8.3, 1.15), (20.4, 7.9, 1.0), (-2.0, 3.6, 0.7)):
        pine(x, y, s)
    for (x, y, s, f) in ((-2.2, -2.8, 0.75, "green"), (-0.4, -5.2, 0.7, "lime"), (3.2, -5.7, 0.8, "green"),
                         (5.2, 5.9, 1.0, "green"), (16.6, 5.9, 0.9, "lime"), (8.8, 6.1, 0.8, "lime"),
                         (14.0, -6.0, 0.7, "lime"), (20.6, -5.4, 0.75, "green"), (25.0, -2.2, 0.7, "lime")):
        bush(x, y, s, f)
    for (x, y, s) in ((-2.4, -0.8, 0.5), (1.8, -6.0, 0.45), (6.0, -6.2, 0.5), (18.0, -6.1, 0.4), (23.0, -4.6, 0.5),
                      (25.2, 1.4, 0.45), (9.6, 5.5, 0.35)):
        rock(x, y, s)

    # fence along the back
    fx0, fx1, fy = -2.4, 24.8, 4.9
    posts = []
    n_posts = 12
    for k in range(n_posts):
        x = fx0 + (fx1 - fx0) * k / (n_posts - 1)
        y = fy + 0.25 * math.sin(k * 0.9)
        z = ground_h(x, y)
        posts.append(Vector((x, y, z)))
        fence.add(box(0.16, 0.16, 1.35, bevel=0.025, seg=2), mats["wood_weathered"],
                  T(x, y, z + 0.55) @ R("X", random.uniform(-3, 3)) @ R("Y", random.uniform(-3, 3)), uvs=1)
    for k in range(n_posts - 1):
        a, b = posts[k], posts[k + 1]
        for hz in (0.45, 0.95):
            p0, p1 = a + Vector((0, -0.11, hz + random.uniform(-0.04, 0.04))), b + Vector((0, -0.11, hz + random.uniform(-0.04, 0.04)))
            d = p1 - p0
            fence.add(box(0.07, 0.12, d.length + 0.12, bevel=0.015), mats["wood_weathered"],
                      T(*((p0 + p1) / 2)) @ d.to_track_quat("Z", "Y").to_matrix().to_4x4(), uvs=1)

    # hay bales
    def lumpy_box(sx, sy, sz, bevel, amp, seed):
        def f(bm):
            before = set(bm.verts)
            box(sx, sy, sz, bevel=bevel, seg=2)(bm)
            vs = [v for v in bm.verts if v not in before]
            edges = list({e for v in vs for e in v.link_edges})
            bmesh.ops.subdivide_edges(bm, edges=edges, cuts=3, use_grid_fill=True)
            vs = [v for v in bm.verts if v not in before]
            for v in vs:
                n = Vector((v.co.x / sx, v.co.y / sy, v.co.z / sz)).normalized()
                v.co += n * amp * mnoise.noise(v.co * 4.0 + Vector((seed, seed, seed)))
        return f

    def bale(x, y, z, rz):
        bales.add(lumpy_box(1.15, 0.6, 0.5, 0.08, 0.035, random.uniform(0, 50)), mats["straw"],
                  T(x, y, z + 0.25) @ R("Z", rz), uvs=0.9, axis=0)
        for dx in (-0.28, 0.28):
            bales.add(box(0.03, 0.62, 0.52, bevel=0.01), mats["twine"], T(x, y, z + 0.25) @ R("Z", rz) @ T(dx, 0, 0), uv=None)
    for (x, y, z, rz) in ((24.4, 2.6, 0, 8), (24.5, 3.3, 0, -4), (24.4, 2.95, 0.5, 2), (19.5, 3.4, 0, 80),
                          (2.7, 3.5, 0, 15), (24.0, -2.9, 0, -20), (24.1, -2.85, 0.5, -15)):
        bale(x, y, ground_h(x, y) + z, rz)

    # barrel of arrows next to the shooter
    bx, by = -1.4, 1.75
    bz = ground_h(bx, by)
    prof = [(0.0, 0.33), (0.25, 0.38), (0.5, 0.4), (0.75, 0.38), (1.0, 0.33)]
    barrel.add(sweep([(bx, by, bz + p[0]) for p in prof], [p[1] for p in prof], seg=18, vscale=1.0), mats["wood_dark"], uv=None)
    for hz in (0.1, 0.9):
        barrel.add(cyl(0.365, 0.365, -0.03, 0.03, seg=18, caps=False), mats["metal"], T(bx, by, bz + hz), uvs=2)
    for k in range(5):
        a = k * 2 * math.pi / 5 + 0.3
        M = T(bx + 0.14 * math.cos(a), by + 0.14 * math.sin(a), bz + 0.35) @ R("Y", 8 * math.cos(a)) @ R("X", -8 * math.sin(a))
        arrow_parts(barrel, None, mats, M)

    # bunting between two poles over the back of the lane
    p0, p1 = Vector((6.0, 4.1, 0)), Vector((19.0, 4.3, 0))
    for p in (p0, p1):
        z = ground_h(p.x, p.y)
        bunting.add(cyl(0.09, 0.07, z - 0.2, 4.6, seg=8), mats["wood_light"], T(p.x, p.y, 0), uvs=1)
        bunting.add(ico(0.13, 1), mats["paint_red"], T(p.x, p.y, 4.65), uv=None)
    n = 40
    cat = [p0.lerp(p1, i / n) + Vector((0, 0, 4.4 - 1.1 * (1 - (2 * i / n - 1) ** 2))) for i in range(n + 1)]
    bunting.add(sweep([tuple(c) for c in cat], [0.02] * len(cat), seg=5), mats["twine"], uv=None)
    for i in range(1, n, 2):
        c = (cat[i] + cat[i + 1]) / 2
        d = (cat[i + 1] - cat[i]).normalized()
        col = (i // 2) % 6
        tri = [(-0.22, 0.0), (0.22, 0.0), (0.0, -0.5)]

        def fuv(co, col=col):
            return ((col + 0.5) / 6 + co.x * 0.1, 0.5 + co.z * 0.5)
        ang = math.degrees(math.atan2(d.z, d.x))
        bunting.add(prism(tri, 0.012), mats["fabric"], T(*c) @ R("Y", -ang) @ R("Z", random.uniform(-6, 6)), uv=fuv)

    # flowers & mushrooms
    flower_mats = [mats["flower_white"], mats["flower_yellow"], mats["flower_pink"], mats["flower_lavender"]]
    for _ in range(110):
        a = random.uniform(0, 2 * math.pi)
        r = isl_radius(a) * math.sqrt(random.uniform(0.02, 0.95))
        x, y = ISL_C.x + r * math.cos(a), ISL_C.y + r * math.sin(a)
        if abs(y) < 3.2:
            continue
        z = ground_h(x, y)
        hh = random.uniform(0.18, 0.32)
        radius, flower_mat = random.uniform(0.05, 0.075), random.choice(flower_mats)
        if in_button_zone(x, y):
            continue
        flowers.add(cyl(0.012, 0.012, 0, hh, seg=3, caps=False), mats["flower_blade"], T(x, y, z), uv=None)
        flowers.add(ico(radius, 0, squash=(1, 1, 0.6)), flower_mat, T(x, y, z + hh), uv=None)
    for (x, y) in ((3.4, 5.9), (3.8, 6.2), (16.0, 6.7), (22.6, 4.3), (23.0, 4.5)):
        z = ground_h(x, y)
        mushrooms.add(cyl(0.05, 0.06, 0, 0.18, seg=8), mats["flower_mush_stem"], T(x, y, z), uv=None)
        mushrooms.add(uvsphere(0.14, 12, 8, zmin=0.0), mats["flower_mush_red"], T(x, y, z + 0.16) @ S(1, 1, 0.75), uv=None)
        for k in range(4):
            a = random.uniform(0, 2 * math.pi)
            mushrooms.add(ico(0.022, 0), mats["paint_cream"],
                      T(x + 0.09 * math.cos(a), y + 0.09 * math.sin(a), z + 0.16 + 0.07), uv=None)

    vegetation = empty("Vegetation", coll, root, size=0.5)
    trees.build("Trees", coll, parent=vegetation, angle=28, angles={mats["bark"]: 40})
    bushes.build("Bushes", coll, parent=vegetation, angle=28)
    flowers.build("Flowers", coll, parent=vegetation, angle=40)
    mushrooms.build("Mushrooms", coll, parent=vegetation, angle=40)
    props = empty("Props", coll, root, size=0.5)
    for group, name in ((fence, "Fence"), (bales, "HayBales"), (barrel, "ArrowBarrel"), (bunting, "Bunting"),
                        (rocks, "Rocks")):
        group.build(name, coll, parent=props, angle=40)
    build_flag(mats, coll, root, FLAG_POS)
    return coll


FLAG_POS = (1.0, 3.8)        # behind the shooter in front of the fence, the cloth blows towards the target
FLAG_W, FLAG_H = 3.4, 1.7
FLAG_POLE = 6.4


FLAG_FPS = 30
FLAG_LOOP = 30               # frames per wave cycle (1 s)
FLAG_PHASES = (0, 90, 180, 270)
FLAG_NX, FLAG_NZ = 30, 12


def flag_cloth_points(top, phase=None):
    """Cloth vertices (x away from the pole, z up), row by row along x. Without phase: the hanging rest shape;
    with phase: rest + a wave travelling to the free end. The wave is linear in (cos, sin) of the phase, so
    blending the 0/90/180/270 keys with cos/sin weights gives any phase in between."""
    pts = []
    for i in range(FLAG_NX + 1):
        t = i / FLAG_NX
        for k in range(FLAG_NZ + 1):
            s = k / FLAG_NZ
            x = 0.07 + t * FLAG_W
            y = 0.0
            z = top - FLAG_H + s * FLAG_H - 0.25 * t * t
            if phase is not None:
                arg = 2 * math.pi * 1.6 * t + 0.8 * s - math.radians(phase)
                y += 0.2 * math.sin(arg) * t ** 0.8
                z += 0.05 * math.cos(arg) * t * (1 - 0.5 * s)
            pts.append((x, y, z))
    return pts


def build_flag(mats, coll, parent, pos):
    """NeedleFlag (origin at the foot of the pole): NeedleFlagPole + NeedleFlagCloth. The cloth has the blend shapes
    Wave0/90/180/270 and the looping action FlagWave that blends them (weights stay in 0..1)."""
    x, y = pos
    z = ground_h(x, y) - 0.05
    flag = empty("NeedleFlag", coll, parent, loc=(x, y, z), size=0.5)
    mb = MB()
    # stone foot, metal pole, golden ball, rings that hold the cloth
    mb.add(ico(0.42, 2, displace=0.15, seed=4.0, squash=(1.1, 1.0, 0.55)), mats["rock"], T(0, 0, 0.05), uvs=0.6)
    mb.add(cyl(0.075, 0.055, 0.0, FLAG_POLE, seg=12), mats["metal"], uvs=1)
    mb.add(ico(0.12, 2), mats["flag_gold"], T(0, 0, FLAG_POLE + 0.1), uv=None)
    top = FLAG_POLE - 0.15
    for rz in (top, top - FLAG_H / 2, top - FLAG_H):
        mb.add(cyl(0.085, 0.085, -0.02, 0.02, seg=12), mats["metal"], T(0, 0, rz), uvs=2)
    mb.build("NeedleFlagPole", coll, parent=flag, angle=50)

    # cloth: faces look towards the camera (-Y)
    rows = FLAG_NZ + 1
    faces = [(i * rows + k, (i + 1) * rows + k, (i + 1) * rows + k + 1, i * rows + k + 1)
             for i in range(FLAG_NX) for k in range(FLAG_NZ)]
    me = bpy.data.meshes.new("NeedleFlagCloth")
    me.from_pydata(flag_cloth_points(top), [], faces)
    uv = me.uv_layers.new(name="UVMap")
    for loop in me.loops:
        i, k = divmod(loop.vertex_index, rows)
        uv.data[loop.index].uv = (i / FLAG_NX, k / FLAG_NZ)
    me.materials.append(mats["flag"])
    for poly in me.polygons:
        poly.use_smooth = True
    cloth = bpy.data.objects.new("NeedleFlagCloth", me)
    coll.objects.link(cloth)
    cloth.parent = flag

    cloth.shape_key_add(name="Basis", from_mix=False)
    keys = []
    for phase in FLAG_PHASES:
        kb = cloth.shape_key_add(name="Wave%d" % phase, from_mix=False)
        for idx, co in enumerate(flag_cloth_points(top, phase)):
            kb.data[idx].co = co
        keys.append(kb)
    # one wave cycle: inside each quarter turn a, the neighbouring keys get cos(a) / sin(a)
    for f in range(FLAG_LOOP + 1):
        quarters = 4.0 * f / FLAG_LOOP
        q = int(math.floor(quarters)) % 4
        a = (quarters - math.floor(quarters)) * math.pi / 2
        weights = [0.0] * 4
        weights[q] = math.cos(a)
        weights[(q + 1) % 4] += math.sin(a)
        for kb, w in zip(keys, weights):
            kb.value = w
            kb.keyframe_insert("value", frame=f)
    action = me.shape_keys.animation_data.action
    action.name = "FlagWave"
    try:
        fcurves = action.fcurves
    except AttributeError:
        fcurves = [fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
    return flag


# ------------------------------------------------------------------------------------------
# Export / preview
# ------------------------------------------------------------------------------------------
def export(colls, filename):
    bpy.ops.object.select_all(action="DESELECT")
    for coll in colls:
        for o in coll.all_objects:
            o.select_set(True)
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.context.scene.frame_set(0)  # default blend shape weights = first frame of FlagWave
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT_DIR, filename), export_format="GLB", use_selection=True,
                              export_apply=True, export_yup=True, export_materials="EXPORT",
                              export_image_format="JPEG", export_jpeg_quality=88, export_extras=False, export_lights=False,
                              export_cameras=False, export_animations=True, export_animation_mode="ACTIONS",
                              export_morph=True, export_morph_normal=True)
    print("exported", filename)


def setup_preview(colls):
    scn = bpy.context.scene
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scn.render.engine = eng
            break
        except TypeError:
            pass
    scn.render.resolution_x, scn.render.resolution_y = 1280, 720
    try:
        scn.eevee.taa_render_samples = 32
        scn.eevee.use_shadows = True
    except AttributeError:
        pass
    world = bpy.data.worlds.new("Sky")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (*srgb_to_lin(hexc("bcd7ea")), 1)
    bg.inputs["Strength"].default_value = 0.9
    scn.world = world
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy = 3.5
    sun.data.color = srgb_to_lin(hexc("fff0d6"))
    sun.data.angle = math.radians(3)
    sun.rotation_euler = (math.radians(50), math.radians(10), math.radians(-30))
    scn.collection.objects.link(sun)

    def place(coll, loc, rot_y=0.0, name=None):
        inst = bpy.data.objects.new(name or ("inst_" + coll.name), None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = coll
        inst.location = loc
        inst.rotation_euler = (0, math.radians(rot_y), 0)
        scn.collection.objects.link(inst)
        return inst

    # hide the asset collections themselves, show instances at their layout positions
    place(colls["Environment"], (0, 0, 0))
    place(colls["Shooter"], (0, 0, 0))
    place(colls["Buttons"], (0, 0, 0))
    show_button_face("Aim")
    place(colls["Target"], (TARGET_X, 0, 0))
    place(colls["Popups"], (TARGET_X - 0.0, -0.6, FACE_Z + BOSS_R + 1.9))
    place(colls["Arrow"], (TARGET_X - BOSS_DEPTH / 2 + 0.25, -0.0, FACE_Z + 0.35), name="stuck_arrow").rotation_euler = (0, 0, math.radians(90))
    fa = place(colls["Arrow"], (11.0, 0.0, 7.0), name="flying_arrow")
    fa.rotation_mode = "ZYX"
    fa.rotation_euler = (0, math.radians(-25), math.radians(90))
    for c in colls.values():
        bpy.context.view_layer.layer_collection.children[c.name].exclude = True  # only the instances render
    for name in ("PopupHit", "PopupMiss"):
        for o in bpy.data.objects[name].children_recursive:
            o.hide_render = True
    return scn


def show_button_face(face):
    for other, *_ in BUTTON_FACES:
        for name in ("ButtonLabel" + other, "ButtonCap" + other):
            bpy.data.objects[name].hide_render = other != face


def render(scn, path, cam_loc, cam_rot, fov=25.0, res=(1280, 720)):
    cam_data = bpy.data.cameras.new("PreviewCam")
    cam_data.sensor_fit = "VERTICAL"
    cam_data.angle = math.radians(fov)
    cam = bpy.data.objects.new("PreviewCam", cam_data)
    cam.location = cam_loc
    cam.rotation_euler = [math.radians(a) for a in cam_rot]
    scn.collection.objects.link(cam)
    scn.camera = cam
    scn.render.resolution_x, scn.render.resolution_y = res
    scn.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print("rendered", path)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    scn.render.fps = FLAG_FPS
    scn.frame_start, scn.frame_end = 0, FLAG_LOOP
    mats = build_materials()

    def arrow_fn(mb, M):
        arrow_parts(mb, None, mats, M)

    colls = {}
    colls["Arrow"], _ = build_arrow(mats)
    colls["Shooter"] = build_shooter(mats, arrow_fn)
    colls["Target"] = build_target(mats)
    colls["Popups"] = build_popups(mats)
    colls["Buttons"] = build_buttons(mats)
    colls["Environment"] = build_environment(mats)

    export(list(colls.values()), "BowShootingModels.glb")
    bpy.ops.wm.save_as_mainfile(filepath=BLEND_PATH, compress=True)

    if PREVIEW_DIR:
        os.makedirs(PREVIEW_DIR, exist_ok=True)
        scn = setup_preview(colls)
        # Unity Main Camera: pos (-11.4, 9.14, 28.41), pitch 14, fov 30 => Blender (11.4, -28.41, 9.14)
        render(scn, os.path.join(PREVIEW_DIR, "main.png"), (11.4, -28.41, 9.14), (90 - 14, 0, 0), fov=30)
        for face, *_ in BUTTON_FACES:
            show_button_face(face)
            render(scn, os.path.join(PREVIEW_DIR, "button_%s.png" % face.lower()), (BUTTON_POS[0], BUTTON_POS[1] - 5.2, 2.4),
                   (84, 0, 0), fov=30, res=(640, 640))
        show_button_face("Aim")
        fz = ground_h(*FLAG_POS)
        render(scn, os.path.join(PREVIEW_DIR, "flag.png"), (FLAG_POS[0] + 1.9, FLAG_POS[1] - 4.6, fz + 10.0), (42, 0, 0), fov=40)
        render(scn, os.path.join(PREVIEW_DIR, "shooter.png"), (-3.5, -9.0, 3.2), (82, 0, -22), fov=30)
        render(scn, os.path.join(PREVIEW_DIR, "target.png"), (17.5, -8.5, 3.4), (82, 0, -32), fov=34)
        render(scn, os.path.join(PREVIEW_DIR, "overview.png"), (-8.0, -27.0, 17.0), (62, 0, -32), fov=40)
        # close-ups: popups side by side far away from the island, bow without stand
        for name, x in (("PopupHit", -6.2), ("PopupMiss", 6.6)):
            bpy.data.objects[name].location.x = x
            for o in bpy.data.objects[name].children_recursive:
                o.hide_render = False
        pop = bpy.data.objects.new("pop_inst", None)
        pop.instance_type = "COLLECTION"
        pop.instance_collection = colls["Popups"]
        pop.location = (0, -200, 0)
        scn.collection.objects.link(pop)
        render(scn, os.path.join(PREVIEW_DIR, "popups.png"), (0, -211, 0.3), (90, 0, 0), fov=40, res=(1280, 560))
        render(scn, os.path.join(PREVIEW_DIR, "bow.png"), (0.8, -4.2, BOW_PIVOT_Z + 0.3), (86, 0, 0), fov=40, res=(900, 900))


main()
