"""
Procedurally builds all models of the TowerDefense sample and exports them as glb.

Run headless (tested with Blender 4.5):
    blender --background --factory-startup --python build_towerdefense.py
    blender --background --factory-startup --python build_towerdefense.py -- --preview <out_dir>

Output (relative to this script): ../Models/TowerDefenseModels.glb, all models in one file (shared meshes, materials
and textures are stored once), root nodes all at the origin:
        Map            - plateau with cliffs, painted road, trees/rocks, Portal (PortalSwirl), Keep
        Tile           - one buildable stone slab (the scene builder clones it for every free grid cell)
        TileHighlight  - HighlightOk (green) / HighlightBad (red), shown on the hovered tile
        RangeRing      - radius 1 ring (scaled to the tower range)
        ArrowTower     - Base, Top (yaw pivot: crossbow, Muzzle), Level2, Level3
        CannonTower    - Base, Top (yaw pivot: cannon, Muzzle), Level2, Level3
        FlameTower     - Base, FlameCore, FlameBurst (radius 1 fire ring), Level2, Level3
        ArrowProj, Cannonball, Explosion
        Hud            - camera HUD, built facing Blender -Y (the scene builder turns it 180 deg to face the camera):
                         TopBar (Gold/Lives/Wave/Score + <Name>Digit<i>, digit 0 = rightmost, one material each),
                         BuildBar (CardArrow/CardCannon/CardFlame with <Card>Selected/<Card>Disabled),
                         SelectionPanel (ButtonUpgrade/ButtonSell, UpgradeCostDigit*, SellDigit*, Pip1..3On, UpgradeMax,
                         UpgradeDisabled), NextWave (CountdownDigit*, ButtonSkip), GameOver (ButtonRestart),
                         Tooltips (Tip*); all text is glyph quads on the font atlas (textures/font.png)
        Runner, Tank, Cactus ("Klaus the cactus") - enemies, animations RunnerWalk / TankWalk / CactusWalk (Klaus hops):
                         <Name> / <Name>Turn (yaw) / <Name>Rig (animated) / <Name>Body, <Name>LegL ...
                                / <Name>HpBar / <Name>HpBack, <Name>HpFillPivot / <Name>HpFill (scale x = hp fraction)
                                / <Name>Fire
        NeedleFlag     - pole + cloth with morph targets, animation FlagWave
    Animations target paths below the model's root node: the Unity scene builder gives each instance its own
    Animation component above a copy of that node. Also written: TowerDefense.blend, textures/*.png

Layout constants are given in UNITY coordinates (x right, y up, z away from the camera) and converted with U().
Keep them in sync with Editor/TowerDefenseSceneBuilder.cs.
Blender <-> Unity: Unity (x, y, z) = Blender (-x, z, -y). Models face Unity +Z = Blender -Y.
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
BLEND_PATH = os.path.join(HERE, "TowerDefense.blend")
FONT_PATH = "C:/Windows/Fonts/cambriab.ttf"

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
PREVIEW_DIR = ARGS[ARGS.index("--preview") + 1] if "--preview" in ARGS else None
# --scratch <dir>: write the glbs, textures and .blend there instead of the project (for experiments)
if "--scratch" in ARGS:
    SCRATCH = os.path.abspath(ARGS[ARGS.index("--scratch") + 1])
    OUT_DIR, TEX_DIR, BLEND_PATH = SCRATCH, os.path.join(SCRATCH, "textures"), os.path.join(SCRATCH, "TowerDefense.blend")
# --focus <ObjectName>[,<ObjectName>...]: with --preview, only render 4 close-ups of each object (fast)
FOCUS = ARGS[ARGS.index("--focus") + 1].split(",") if "--focus" in ARGS else []

# ------------------------------------------------------------------------------------------
# Layout (Unity coordinates). Keep in sync with TowerDefenseSceneBuilder.cs
# ------------------------------------------------------------------------------------------
CELL = 1.5
COLS, ROWS = 12, 8
# road waypoints in grid cells (col, row); first = portal, last = keep gate
PATH_CELLS = [(-2, 6), (2, 6), (2, 1), (6, 1), (6, 6), (9, 6), (9, 2), (13, 2)]
PLATEAU = (-14.6, 14.6, -8.4, 8.6)   # x0, x1, z0, z1 (top surface)
FLAT = (-9.6, 9.6, -6.4, 6.4)        # build area (+ margin), always flat
CLIFF = 4.0
GROUND_STEP = 0.4                     # terrain grid spacing (approx.)
TILE_TOP = 0.09
FPS = 30

# HUD units: visible height = 2 (y -1..1), keep x within +-1.3 (4:3)
DIGIT_W, DIGIT_H = 0.072, 0.108
ATLAS_CELLS = 16                     # 0-9, 10 = blank


def cell_center(c, r):
    return (-COLS * CELL / 2 + (c + 0.5) * CELL, -ROWS * CELL / 2 + (r + 0.5) * CELL)


def U(x, y, z):
    """Unity position -> Blender position."""
    return (-x, -z, y)


PATH_PTS = [cell_center(c, r) for c, r in PATH_CELLS]


def path_cells():
    cells = set()
    for (c0, r0), (c1, r1) in zip(PATH_CELLS, PATH_CELLS[1:]):
        n = max(abs(c1 - c0), abs(r1 - r0))
        for i in range(n + 1):
            c = c0 + (c1 - c0) * i // n
            r = r0 + (r1 - r0) * i // n
            if 0 <= c < COLS and 0 <= r < ROWS:
                cells.add((c, r))
    return cells


def dist_to_path(x, z):
    best = 1e9
    for (ax, az), (bx, bz) in zip(PATH_PTS, PATH_PTS[1:]):
        dx, dz = bx - ax, bz - az
        t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / (dx * dx + dz * dz)))
        best = min(best, math.hypot(x - ax - t * dx, z - az - t * dz))
    return best


def dist_to_path_np(X, Z):
    best = np.full(X.shape, 1e9)
    for (ax, az), (bx, bz) in zip(PATH_PTS, PATH_PTS[1:]):
        dx, dz = bx - ax, bz - az
        t = np.clip(((X - ax) * dx + (Z - az) * dz) / (dx * dx + dz * dz), 0, 1)
        best = np.minimum(best, np.hypot(X - ax - t * dx, Z - az - t * dz))
    return best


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


def stops(*cols):
    n = len(cols)
    return [(i / (n - 1), hexc(c)) for i, c in enumerate(cols)]


def normal_from_height(h, strength):
    gx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 0.5 * strength
    gy = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) * 0.5 * strength
    n = np.stack([-gx, -gy, np.ones_like(h)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return n * 0.5 + 0.5


def save_image(name, rgb, noncolor=False, img=None):
    """rgb: (rows, cols, 3) in sRGB 0..1, row 0 = bottom of the image. img: fill this existing image (same size)."""
    h, w = rgb.shape[:2]
    rgba = np.concatenate([np.clip(rgb, 0, 1), np.ones((h, w, 1))], axis=-1).astype(np.float32)
    img = img or bpy.data.images.new(name, w, h, alpha=False)
    img.pixels.foreach_set(rgba.ravel())
    os.makedirs(TEX_DIR, exist_ok=True)
    img.filepath_raw = os.path.join(TEX_DIR, name + ".png")
    img.file_format = "PNG"
    img.save()
    if noncolor:
        img.colorspace_settings.name = "Non-Color"
    return img


def smooth(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def smoothf(e0, e1, x):
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


def tex_blotch(name, seed, cols, power=1.6, fine=0.3, n=512, nstr=0.0):
    v = noise(n, seed, power) * (1 - fine) + noise(n, seed + 7, 0.7) * fine
    img = save_image(name, ramp(v, cols))
    nm = save_image(name + "_n", normal_from_height(v, nstr * n / 512), True) if nstr else None
    return img, nm


def tex_wood(name, seed, cols, stretch=14, n=512, planks=0, nstr=6.0):
    g = noise(n, seed, power=1.1, aniso=(1, stretch))
    w = noise(n, seed + 1, power=1.8, aniso=(1, 5))
    u = np.linspace(0, 1, n, endpoint=False)[None, :]
    rings = 0.5 + 0.5 * np.sin(2 * np.pi * (u * 5 + w * 1.2))
    v = np.clip(0.55 * g + 0.45 * rings ** 2.5, 0, 1)
    if planks:
        pu = (u * planks) % 1.0
        seam = np.minimum(pu, 1 - pu) * 512 / planks   # in 512 px units at any n
        v = v * np.clip(seam / 3.0, 0.25, 1.0)
        shade = np.floor(u * planks) % 3 * 0.06
        v = np.clip(v - shade, 0, 1)
    return save_image(name, ramp(v, cols)), save_image(name + "_n", normal_from_height(v, nstr * n / 512), True)


def tex_bricks(name, seed, cols, mortar, rows=6, per_row=3, n=512, nstr=10.0, jitter=0.12):
    """Staggered stone blocks, tileable. rows/per_row = blocks per texture."""
    rng = np.random.default_rng(seed)
    y = (np.arange(n)[:, None] + 0.5) / n * rows
    x = (np.arange(n)[None, :] + 0.5) / n * per_row
    row = np.floor(y).astype(int) % rows
    xs = x + (row % 2) * 0.5
    col = np.floor(xs).astype(int) % per_row
    fu, fv = xs % 1.0, y % 1.0
    edge = np.minimum(np.minimum(fu, 1 - fu) * 512 / per_row, np.minimum(fv, 1 - fv) * 512 / rows)   # 512 px units
    tint = rng.uniform(-jitter, jitter, (rows, per_row))[row, col]
    base = noise(n, seed + 3, 1.4) * 0.6 + noise(n, seed + 4, 0.8) * 0.4
    face = np.clip(0.5 + (base - 0.5) * 0.8 + tint, 0, 1)
    bevel = smooth(1.0, 7.0, edge)
    h = bevel * (0.6 + 0.4 * base)
    rgb = ramp(face, cols) * (0.55 + 0.45 * bevel[..., None])
    mrt = np.array(hexc(mortar))
    rgb = np.where((edge < 2.2)[..., None], mrt * (0.8 + 0.4 * base[..., None]), rgb)
    return save_image(name, rgb), save_image(name + "_n", normal_from_height(h, nstr * n / 512), True)


def tex_shingles(name, seed, cols, rows=10, per_row=6, n=512):
    rng = np.random.default_rng(seed)
    y = (np.arange(n)[:, None] + 0.5) / n * rows
    x = (np.arange(n)[None, :] + 0.5) / n * per_row
    row = np.floor(y).astype(int) % rows
    xs = x + (row % 2) * 0.5
    col = np.floor(xs).astype(int) % per_row
    fu, fv = xs % 1.0, y % 1.0
    # rounded bottom edge of each shingle (row 0 = bottom of the image = lower edge)
    curve = 0.18 * (1 - (2 * fu - 1) ** 2)
    shade = np.clip((fv - curve) * 1.6, 0, 1)
    tint = rng.uniform(-0.12, 0.12, (rows, per_row))[row, col]
    v = np.clip(0.35 + 0.5 * shade + tint + (noise(n, seed + 1, 1.2) - 0.5) * 0.3, 0, 1)
    gap = np.minimum(fu, 1 - fu) * 512 / per_row < 1.5   # 512 px units
    v = np.where(gap, v * 0.4, v)
    v = np.where(fv < curve, v * 0.45, v)
    return save_image(name, ramp(v, cols)), save_image(name + "_n", normal_from_height(v, 5.0 * n / 512), True)


def tex_tile(n=256):
    """Buildable slab: light sandstone with a carved border groove (UV 0..1 = whole top face)."""
    v = noise(n, 501, 1.4) * 0.7 + noise(n, 502, 0.7) * 0.3
    t = (np.arange(n) + 0.5) / n
    U_, V_ = np.meshgrid(t, t)
    d = np.minimum(np.minimum(U_, 1 - U_), np.minimum(V_, 1 - V_))
    groove = np.exp(-((d - 0.085) / 0.012) ** 2)
    outer = smooth(0.0, 0.035, d)
    face = np.clip(v * 0.6 + 0.4 - groove * 0.5, 0, 1) * (0.7 + 0.3 * outer)
    rgb = ramp(face, stops("5c5246", "9a8c74", "c9b994", "e2d5b2"))
    h = outer - groove * 0.6 + v * 0.2
    return save_image("tile", rgb), save_image("tile_n", normal_from_height(h, 9.0), True)


def tex_ground(wpx=2048, hpx=1024):
    """Plateau top: grass with variation, painted dirt road along the path. UV covers PLATEAU.
    Power-of-two size; texels are slightly non-square (PLATEAU is ~1.7:1), everything is computed in world units."""
    x0, x1, z0, z1 = PLATEAU
    xs = x0 + (np.arange(wpx) + 0.5) / wpx * (x1 - x0)
    zs = z0 + (np.arange(hpx) + 0.5) / hpx * (z1 - z0)
    X, Z = np.meshgrid(xs, zs)
    big = noise(wpx, 601, 2.0, m=hpx)
    mid = noise(wpx, 602, 1.3, m=hpx)
    fine = noise(wpx, 603, 0.6, m=hpx)
    g = np.clip(0.45 * big + 0.35 * mid + 0.2 * fine, 0, 1)
    grass = ramp(g, stops("3f6b24", "55892e", "6fa23a", "8fbc4c"))
    # flower / clover specks
    specks = noise(wpx, 604, 0.2, m=hpx) > 0.93
    grass = np.where(specks[..., None], grass * 0.7 + np.array(hexc("d9e08a")) * 0.3, grass)
    # darker rim towards the cliff edge
    edge = np.minimum(np.minimum(X - x0, x1 - X), np.minimum(Z - z0, z1 - Z))
    grass *= (0.78 + 0.22 * smooth(0.0, 1.6, edge))[..., None]
    # road
    d = dist_to_path_np(X, Z) + (mid - 0.5) * 0.35 + (fine - 0.5) * 0.12
    dirt_v = np.clip(0.5 * mid + 0.5 * fine, 0, 1)
    dirt = ramp(dirt_v, stops("6e4f31", "8d6a43", "a88559", "c19f72"))
    pebbles = (noise(wpx, 605, 0.1, m=hpx) > 0.9) & (d < 0.55)
    dirt = np.where(pebbles[..., None], np.array(hexc("cbbfa6")) * (0.7 + 0.3 * fine[..., None]), dirt)
    ruts = np.exp(-((dist_to_path_np(X, Z) - 0.28) / 0.05) ** 2) * 0.18
    dirt *= (1 - ruts)[..., None]
    w = smooth(0.62, 0.48, d)
    border = np.exp(-((d - 0.62) / 0.08) ** 2) * 0.35  # trodden darker grass at the road edge
    rgb = grass * (1 - border[..., None] * 0.6) * (1 - w[..., None]) + dirt * w[..., None]
    h = g * 0.5 + w * (dirt_v * 0.6) + fine * 0.2
    return save_image("ground", rgb), save_image("ground_n", normal_from_height(h, 4.0), True)


def tex_soil(w=512, hpx=512, seed=701):
    """Cliff skirt under the plateau: layered earth with embedded stones and pebbles, roots hanging below a grassy top
    lip. Tiles horizontally only: v = 0 is the bottom of the skirt, v = 1 its top edge (see build_terrain)."""
    rng = np.random.default_rng(seed)
    t = ((np.arange(hpx) + 0.5) / hpx)[:, None] * np.ones((1, w))
    xs = (np.arange(w) + 0.5)[None, :] * np.ones((hpx, 1))
    wave = noise(w, seed, 1.8, m=hpx)
    grain = noise(w, seed + 1, 0.9, aniso=(1, 4), m=hpx)
    fine = noise(w, seed + 2, 0.5, m=hpx)
    # strata: wavy horizontal bands, darker humus at the top, red-brown / ochre layers, dark bottom
    s = t + (wave - 0.5) * 0.06
    bands = [(-1.0, "3a2a1f"), (0.17, "553b29"), (0.3, "6e4a30"), (0.44, "87633f"), (0.55, "6a4b33"),
             (0.68, "7e5a39"), (0.8, "5c412c"), (0.88, "45301f")]
    col = np.zeros((hpx, w, 3))
    groove = np.zeros((hpx, w))
    for k, (b0, c) in enumerate(bands):
        b1 = bands[k + 1][0] if k + 1 < len(bands) else 2.0
        m = smooth(b0 - 0.008, b0 + 0.008, s) * (1 - smooth(b1 - 0.008, b1 + 0.008, s))
        col += m[..., None] * np.array(hexc(c))
        if k:
            groove = np.maximum(groove, np.exp(-((s - b0) / 0.006) ** 2))
    shade = 0.78 + 0.32 * grain + 0.12 * (fine - 0.5)
    rgb = col * shade[..., None] * (1 - 0.35 * groove[..., None])
    hgt = 0.35 * grain + 0.15 * fine - 0.4 * groove
    # stones (big, sparse) and pebbles (small, many), wrapped in x so the texture tiles
    def blobs(count, r0, r1, y0, y1, cols, lift):
        nonlocal rgb, hgt
        for _ in range(count):
            cx, cy = rng.uniform(0, w), rng.uniform(y0, y1) * hpx
            rx = rng.uniform(r0, r1)
            ry = rx * rng.uniform(0.55, 0.9)
            ang = rng.uniform(-0.5, 0.5)
            x0, x1 = int(cx - rx - 2), int(cx + rx + 3)
            yy0, yy1 = max(0, int(cy - rx - 2)), min(hpx, int(cy + rx + 3))
            cols_idx = np.arange(x0, x1) % w
            dx = (np.arange(x0, x1) + 0.5 - cx)[None, :]
            dy = (np.arange(yy0, yy1) + 0.5 - cy)[:, None]
            u = (dx * math.cos(ang) + dy * math.sin(ang)) / rx
            v = (-dx * math.sin(ang) + dy * math.cos(ang)) / ry
            d = np.sqrt(u * u + v * v)
            inside = d < 1.0
            dome = np.sqrt(np.clip(1 - d * d, 0, 1))
            tone = rng.uniform(0.25, 0.75)
            c = np.array([np.interp(tone, [p for p, _ in cols], [q[i] for _, q in cols]) for i in range(3)])
            lit = 0.72 + 0.4 * np.clip(v * 0.6 + dome * 0.6, 0, 1)   # lit from above (+v = up)
            sub = rgb[yy0:yy1][:, cols_idx]
            stone = c[None, None, :] * (lit * (0.9 + 0.2 * fine[yy0:yy1][:, cols_idx]))[..., None]
            rim = (d > 0.82) & inside
            stone = np.where(rim[..., None], stone * 0.7, stone)
            ring = (d >= 1.0) & (d < 1.25)   # dark gap in the soil around each stone
            sub = np.where(inside[..., None], stone, np.where(ring[..., None], sub * 0.7, sub))
            rgb[yy0:yy1, cols_idx] = sub
            hs = hgt[yy0:yy1][:, cols_idx]
            hgt[yy0:yy1, cols_idx] = np.where(inside, np.maximum(hs, lift * dome + 0.2), hs)
    blobs(38, 7, 18, 0.06, 0.8, stops("5f5953", "868079", "a7a196"), 1.3)
    blobs(140, 1.6, 4.0, 0.03, 0.86, stops("6d6259", "93877a", "b8ad9c"), 0.7)
    # grassy lip at the top: jagged lower edge (tufts hanging over), a shadow band under it
    e1 = noise(w, seed + 3, 1.6, m=8)[0][None, :]
    tuft = noise(w, seed + 4, 0.15, m=8)[0][None, :] ** 3
    edge = 0.905 + 0.035 * (e1 - 0.5) - 0.05 * tuft
    grass_v = np.clip(0.55 * fine + 0.45 * grain + (t - edge) * 4, 0, 1)
    grass = ramp(grass_v, stops("2c5219", "3f6b24", "4f8029", "68983a")) * 0.92
    lip = smooth(edge - 0.004, edge + 0.004, t)
    under = np.exp(-np.clip(edge - t, 0, None) / 0.035) * (1 - lip)
    # roots hanging from below the lip
    roots = np.zeros((hpx, w))
    for _ in range(14):
        x = rng.uniform(0, w)
        top = 0.93
        end = rng.uniform(0.6, 0.86)
        drift = rng.uniform(-30, 30)
        ph, fr = rng.uniform(0, 6.3), rng.uniform(8, 20)
        for y in range(int(end * hpx), int(top * hpx)):
            f = (top - y / hpx) / (top - end)   # 0 at the lip .. 1 at the tip
            rx = x + drift * f + 4 * math.sin(ph + fr * f)
            width = 2.6 * (1 - f) + 0.6
            dx = (xs[y] - rx + w / 2) % w - w / 2
            roots[y] = np.maximum(roots[y], np.clip(1 - np.abs(dx) / width, 0, 1))
    root_col = np.array(hexc("3a2617")) * (0.8 + 0.5 * roots[..., None])
    rgb = np.where((roots > 0.05)[..., None], rgb * (1 - roots[..., None]) + root_col * roots[..., None], rgb)
    hgt += roots * 0.45
    rgb *= (1 - 0.45 * under)[..., None]
    rgb *= (0.62 + 0.38 * smooth(0.0, 0.3, t))[..., None]   # underside in shadow
    rgb = rgb * (1 - lip[..., None]) + grass * lip[..., None]
    hgt = hgt * (1 - lip) + (0.9 + 0.3 * grass_v) * lip
    return save_image("soil", rgb), save_image("soil_n", normal_from_height(hgt, 7.0), True)


def tex_swirl(n=512):
    t = (np.arange(n) + 0.5) / n * 2 - 1
    X, Y = np.meshgrid(t, t)
    r = np.hypot(X, Y)
    a = np.arctan2(Y, X)
    s = 0.5 + 0.5 * np.sin(a * 3 + r * 9.0 + noise(n, 701, 1.5) * 3)
    v = np.clip(s * (1 - r) * 1.4 + (1 - r) ** 3 * 0.8, 0, 1)
    return save_image("portal_swirl", ramp(v, stops("1a0630", "5b1a9e", "a05ae6", "e9c8ff")))


def tex_cloth(name, seed, base, trim):
    n = 256
    v = noise(n, seed, 1.0, aniso=(1, 6)) * 0.4 + 0.6
    rgb = np.array(hexc(base)) * v[..., None]
    t = (np.arange(n) + 0.5) / n
    band = (np.abs(t - 0.12) < 0.04)[:, None] | (np.abs(t - 0.88) < 0.04)[:, None]
    rgb = np.where(np.broadcast_to(band, (n, n))[..., None], np.array(hexc(trim)) * v[..., None], rgb)
    return save_image(name, rgb)


# ------------------------------------------------------------------------------------------
# Materials
# ------------------------------------------------------------------------------------------
def srgb_to_lin(c):
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def make_mat(name, color=None, tex=None, rough=0.75, normal=None, nstrength=0.6, metal=0.0,
             emit=None, emit_strength=0.0, emit_tex=False, alpha=1.0, double_sided=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.use_backface_culling = not double_sided
    nt = m.node_tree
    p = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    t = None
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
    if emit_tex and t is not None:
        nt.links.new(t.outputs["Color"], p.inputs["Emission Color"])
        p.inputs["Emission Strength"].default_value = emit_strength or 1.0
    elif emit:
        p.inputs["Emission Color"].default_value = (*srgb_to_lin(hexc(emit)), 1)
        p.inputs["Emission Strength"].default_value = emit_strength
    if alpha < 1.0:
        p.inputs["Alpha"].default_value = alpha
        try:
            m.surface_render_method = "BLENDED"
        except AttributeError:
            m.blend_method = "BLEND"
    elif tex is None:
        m["solid"] = color   # opaque single colour: MBs with palette=True draw it through the HUD palette
    return m


def glow(name, col, strength=1.0, alpha=1.0, double_sided=False):
    return make_mat(name, color=col, rough=0.5, emit=col, emit_strength=strength, alpha=alpha, double_sided=double_sided)


TEX_SMALL = 256   # enemy and tower textures (iron, bronze, wood, planks, stone, roof_red, skins, leather, cactus)


def build_materials():
    M = {}
    gr, grn = tex_ground()
    M["ground"] = make_mat("Ground", tex=gr, normal=grn, rough=0.9, nstrength=0.5)
    rk, rkn = tex_blotch("rock", 101, stops("4a4744", "6e6a63", "8f8a80", "b3ad9f"), fine=0.45, nstr=7.0)
    M["rock"] = make_mat("Rock", tex=rk, normal=rkn, rough=0.85)
    so, son = tex_soil()
    M["soil"] = make_mat("Soil", tex=so, normal=son, rough=0.95, nstrength=0.9)   # cliff skirt under the plateau
    sb, sbn = tex_bricks("stone_blocks", 121, stops("6f6a63", "938c80", "b5ad9c", "cfc6b2"), "3a352f", rows=8, per_row=3, n=TEX_SMALL)
    M["stone"] = make_mat("StoneBlocks", tex=sb, normal=sbn, rough=0.8, nstrength=0.8)
    ds, dsn = tex_bricks("stone_dark", 131, stops("2c2a30", "433f48", "5b5662"), "17151a", rows=7, per_row=3, n=TEX_SMALL)
    M["stone_dark"] = make_mat("StoneDark", tex=ds, normal=dsn, rough=0.7, nstrength=0.8)
    tl, tln = tex_tile()
    M["tile"] = make_mat("TileStone", tex=tl, normal=tln, rough=0.8, nstrength=0.9)
    wd, wdn = tex_wood("wood", 141, stops("4a2c17", "6e4526", "94653a", "b58a57"), n=TEX_SMALL)
    M["wood"] = make_mat("Wood", tex=wd, normal=wdn, rough=0.7)
    pl, pln = tex_wood("planks", 151, stops("3e2414", "5d391f", "83552f", "a1703f"), planks=4, n=TEX_SMALL)
    M["planks"] = make_mat("Planks", tex=pl, normal=pln, rough=0.75)
    bk, bkn = tex_wood("bark", 161, stops("2a1c12", "443022", "5f4734", "7a634e"), stretch=5)
    M["bark"] = make_mat("Bark", tex=bk, normal=bkn, rough=0.95)
    rb, rbn = tex_shingles("roof_blue", 171, stops("142a52", "1f4382", "3266b5", "5a8fd8"))
    M["roof_blue"] = make_mat("RoofBlue", tex=rb, normal=rbn, rough=0.55)
    rr, rrn = tex_shingles("roof_red", 181, stops("4a1410", "7c2219", "a83a26", "d0623c"), n=TEX_SMALL)
    M["roof_red"] = make_mat("RoofRed", tex=rr, normal=rrn, rough=0.6)
    th, thn = tex_wood("thatch", 191, stops("6b5322", "94772f", "bf9c44", "dcc068"), stretch=30)
    M["thatch"] = make_mat("Thatch", tex=th, normal=thn, rough=0.95)
    for key, seed, cols in (("leaves", 201, ("1f4a1a", "2f6a22", "4c8c2c", "7cb342")),
                            ("leaves_light", 211, ("3a6a1a", "5a8f22", "86b435", "b9d65a")),
                            ("pine", 221, ("14301f", "1f4a2c", "2f6339", "4a7f4a"))):
        img, _ = tex_blotch(key, seed, stops(*cols), power=1.3, fine=0.4)
        M[key] = make_mat(key.capitalize(), tex=img, rough=0.85)
    mt, _ = tex_blotch("iron", 231, stops("2f3237", "4a4f56", "6c7279", "8d949b"), fine=0.5, n=TEX_SMALL)
    M["iron"] = make_mat("Iron", tex=mt, rough=0.4, metal=0.85)
    bz, _ = tex_blotch("bronze", 241, stops("5a3512", "8a5a22", "b8843a", "e0b25c"), fine=0.4, n=TEX_SMALL)
    M["bronze"] = make_mat("Bronze", tex=bz, rough=0.35, metal=0.9)
    M["gold"] = make_mat("Gold", color="f2c14e", rough=0.25, metal=1.0, emit="6b4a10", emit_strength=0.3)
    sg, sgn = tex_blotch("skin_green", 251, stops("3b5a1c", "5a8a2a", "7fb03c", "a5cf5a"), fine=0.35, nstr=3.0, n=TEX_SMALL)
    M["skin_green"] = make_mat("SkinGreen", tex=sg, normal=sgn, rough=0.6)
    sk, skn = tex_blotch("skin_grey", 261, stops("3e4552", "59647a", "7685a0", "98a6bf"), fine=0.35, nstr=4.0, n=TEX_SMALL)
    M["skin_grey"] = make_mat("SkinGrey", tex=sk, normal=skn, rough=0.65)
    lt, ltn = tex_blotch("leather", 271, stops("2e1a0e", "4d2d17", "6e4424", "8e5d33"), fine=0.5, nstr=3.0, n=TEX_SMALL)
    M["leather"] = make_mat("Leather", tex=lt, normal=ltn, rough=0.55)
    M["bone"] = make_mat("Bone", color="e8dcc0", rough=0.5)
    # Klaus the cactus
    n = TEX_SMALL
    u = (np.arange(n) + 0.5) / n
    ribs = 0.5 + 0.5 * np.cos(u * 2 * np.pi * 8)[None, :] ** 1
    v = np.clip(0.55 * ribs ** 0.6 + 0.45 * noise(n, 255, 1.2), 0, 1)
    img = save_image("cactus", ramp(v, stops("2f6e2a", "3f8f34", "5cb043", "86cf5c")))
    M["cactus"] = make_mat("Cactus", tex=img, rough=0.55)
    M["spine"] = make_mat("CactusSpine", color="f6f0d0", rough=0.5)
    M["petal"] = make_mat("FlowerPink", color="ff5fa8", rough=0.45, emit="ff5fa8", emit_strength=0.15)
    M["petal_center"] = make_mat("FlowerCenter", color="ffd23a", rough=0.5)
    M["face_dark"] = make_mat("FaceDark", color="1a1410", rough=0.3)
    M["face_white"] = make_mat("FaceWhite", color="ffffff", rough=0.3, emit="ffffff", emit_strength=0.5)
    M["cheek"] = make_mat("Cheek", color="ff8fb0", rough=0.6)
    M["eye"] = glow("EyeGlow", "ffd23a", 3.0)
    M["eye_red"] = glow("EyeRed", "ff3a1a", 3.0)
    M["cloth_blue"] = make_mat("BannerBlue", tex=tex_cloth("banner_blue", 281, "1f4fa8", "f2c14e"), rough=0.9, double_sided=True)
    M["cloth_red"] = make_mat("BannerRed", tex=tex_cloth("banner_red", 291, "a5221a", "f2c14e"), rough=0.9, double_sided=True)
    M["cloth_purple"] = make_mat("BannerPurple", tex=tex_cloth("banner_purple", 295, "5a1f8a", "e9c8ff"), rough=0.9, double_sided=True)
    M["swirl"] = make_mat("PortalSwirl", tex=tex_swirl(), rough=0.6, emit_tex=True, emit_strength=1.6, double_sided=True)
    M["rune"] = glow("RuneGlow", "b06cff", 3.0)
    M["fire"] = glow("Fire", "ff7a1a", 3.0, double_sided=True)
    M["fire_core"] = glow("FireCore", "ffd23a", 4.0, double_sided=True)
    M["burn_flame"] = glow("BurnFlame", "ff4a10", 1.4, double_sided=True)   # red-orange outer layer of the burn fire
    M["fire_rune"] = glow("FireRune", "ff8a2a", 2.5)
    M["smoke"] = make_mat("Smoke", color="4a4442", rough=1.0)
    M["string"] = make_mat("String", color="efe6cf", rough=0.6)
    M["feather"] = make_mat("Feather", color="e8e2d2", rough=0.7, double_sided=True)
    M["flower_y"] = make_mat("FlowerYellow", color="f5d742", rough=0.7)
    M["flower_w"] = make_mat("FlowerWhite", color="f4f0e6", rough=0.7)
    M["mush_red"] = make_mat("MushroomRed", color="c8352b", rough=0.5)
    M["mush_stem"] = make_mat("MushroomStem", color="efe4cc", rough=0.7)
    # gameplay overlays
    M["hl_ok_fill"] = glow("HighlightOkFill", "4cff5a", 0.8, alpha=0.35, double_sided=True)
    M["hl_ok"] = glow("HighlightOk", "7dff6a", 2.0)
    M["hl_bad_fill"] = glow("HighlightBadFill", "ff3b2b", 0.8, alpha=0.35, double_sided=True)
    M["hl_bad"] = glow("HighlightBad", "ff5a3a", 2.0)
    M["range"] = glow("RangeRing", "fff3c4", 1.5)
    M["range_fill"] = glow("RangeFill", "fff3c4", 0.3, alpha=0.12, double_sided=True)
    M["hp_back"] = make_mat("HpBack", color="1a1210", rough=0.8, emit="0a0605", emit_strength=1.0)
    M["hp_fill"] = glow("HpFill", "3fdc3a", 1.2)
    return M


# ------------------------------------------------------------------------------------------
# Mesh builder
# ------------------------------------------------------------------------------------------
class PalColor(str):
    """A solid colour (hex) that MB.add draws with the shared palette material (HUD_PALETTE) instead of a material."""


class Palette:
    """One texture of CELL x CELL px colour cells + one material for many solid colours. Cells are allocated on first
    use; every face gets all its UVs at its cell's centre, so the UVs are constant per face (no filtering or mip bleed).
    16 px cells line up with the JPEG blocks of the export (incl. 4:2:0 chroma), so each cell stays one flat colour."""
    CELL, COLS, ROWS = 16, 8, 4

    def __init__(self, name, emit_strength=0.7):
        self.name = name
        self.colors = []
        self.image = bpy.data.images.new(name, self.CELL * self.COLS, self.CELL * self.ROWS, alpha=False)
        self.material = make_mat(name, tex=self.image, rough=0.5, emit_tex=True, emit_strength=emit_strength)
        for n in self.material.node_tree.nodes:
            if n.type == "TEX_IMAGE":
                n.interpolation = "Closest"   # exported as a NEAREST sampler

    def uv(self, col):
        if col not in self.colors:
            assert len(self.colors) < self.COLS * self.ROWS, "palette full"
            self.colors.append(col)
        k = self.colors.index(col)
        return ((k % self.COLS + 0.5) / self.COLS, (k // self.COLS + 0.5) / self.ROWS)

    def save(self):
        """Writes the cells (unused ones black). Call once all colours are in, before the export."""
        c = self.CELL
        rgb = np.zeros((self.ROWS * c, self.COLS * c, 3))
        for k, col in enumerate(self.colors):
            r, q = divmod(k, self.COLS)
            rgb[r * c:(r + 1) * c, q * c:(q + 1) * c] = hexc(col)
        save_image(self.name, rgb, img=self.image)
        print(f"palette {self.name}: {len(self.colors)} colours", self.colors)


HUD_PALETTE = None   # Palette, set by hud_materials


class MB:
    """Collects parts (each with its own material + UVs) into one bmesh. Parts added with a PalColor (or, with
    palette=True, any opaque solid-colour material) use HUD_PALETTE's material and get UVs at their colour's cell."""

    def __init__(self, palette=False):
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.verify()
        self.mats = []
        self.palette = palette

    def mi(self, mat):
        if mat not in self.mats:
            self.mats.append(mat)
        return self.mats.index(mat)

    def add(self, create, mat, M=None, uv="box", uvs=1.0, axis=2, uvoff=None):
        if isinstance(mat, PalColor) or (self.palette and mat.get("solid")):
            cell = HUD_PALETTE.uv(mat if isinstance(mat, PalColor) else mat["solid"])
            mat, uv = HUD_PALETTE.material, (lambda co: cell)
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
                    l[self.uv].uv = (math.atan2(co.y, co.x) / (2 * math.pi) * uvs * 3 + off[0], co.z * uvs + off[1])
            elif callable(uv):
                for l in f.loops:
                    l[self.uv].uv = uv(l.vert.co)
        if M is not None:
            bmesh.ops.transform(bm, matrix=M, verts=verts)
        return faces

    def empty(self):
        return len(self.bm.faces) == 0

    def build(self, name, coll, parent=None, angle=40, location=None):
        me = bpy.data.meshes.new(name)
        self.bm.normal_update()
        self.bm.to_mesh(me)
        self.bm.free()
        for m in self.mats:
            me.materials.append(m)
        for p in me.polygons:
            p.use_smooth = True
        if angle is not None:   # None: fully smooth (no sharp edges)
            me.set_sharp_from_angle(angle=math.radians(angle))
        ob = bpy.data.objects.new(name, me)
        coll.objects.link(ob)
        if parent:
            ob.parent = parent
        if location:
            ob.location = location
        return ob


class Parts:
    """Named MBs; with single=True every name maps to the same MB (used for the HUD card icons)."""

    def __init__(self, single=False, palette=False):
        self.single = MB(palette=palette) if single else None
        self.parts = {}

    def __getitem__(self, key):
        if self.single:
            return self.single
        if key not in self.parts:
            self.parts[key] = MB()
        return self.parts[key]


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


def torus(R_, r, seg=24, rseg=6):
    def f(bm):
        rings = []
        for i in range(seg):
            a = 2 * math.pi * i / seg
            c = Vector((math.cos(a), math.sin(a), 0))
            ring = []
            for k in range(rseg):
                b = 2 * math.pi * k / rseg
                ring.append(bm.verts.new(c * (R_ + r * math.cos(b)) + Vector((0, 0, r * math.sin(b)))))
            rings.append(ring)
        for i in range(seg):
            i2 = (i + 1) % seg
            for k in range(rseg):
                k2 = (k + 1) % rseg
                bm.faces.new((rings[i][k], rings[i2][k], rings[i2][k2], rings[i][k2]))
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


def sweep(points, radii, seg=8, closed_caps=True):
    """Tube along a polyline. radii: list of r."""
    def f(bm):
        rings = []
        up_ref = Vector((0, 0, 1))
        for i, p in enumerate(points):
            p = Vector(p)
            a = Vector(points[max(i - 1, 0)])
            b = Vector(points[min(i + 1, len(points) - 1)])
            t = (b - a).normalized()
            ref = up_ref if abs(t.dot(up_ref)) < 0.95 else Vector((1, 0, 0))
            n1 = t.cross(ref).normalized()
            n2 = t.cross(n1).normalized()
            rr = radii[i]
            ring = [bm.verts.new(p + n1 * (math.cos(2 * math.pi * k / seg) * rr) + n2 * (math.sin(2 * math.pi * k / seg) * rr))
                    for k in range(seg)]
            rings.append(ring)
        for i in range(len(rings) - 1):
            for k in range(seg):
                k2 = (k + 1) % seg
                bm.faces.new((rings[i][k], rings[i][k2], rings[i + 1][k2], rings[i + 1][k]))
        if closed_caps:
            bm.faces.new(list(reversed(rings[0])))
            bm.faces.new(rings[-1])
    return f


def log(p0, p1, r0, r1=None, seg=7):
    r1 = r0 if r1 is None else r1
    return sweep([p0, p1], [r0, r1], seg=seg)


def quad_xz(w, h, uv_rect=(0, 0, 1, 1)):
    """Quad in the XZ plane facing -Y, centred; uv_rect = (u0, v0, u1, v1)."""
    def f(bm):
        u0, v0, u1, v1 = uv_rect
        uvl = bm.loops.layers.uv.verify()
        vs = [bm.verts.new((-w / 2, 0, -h / 2)), bm.verts.new((w / 2, 0, -h / 2)),
              bm.verts.new((w / 2, 0, h / 2)), bm.verts.new((-w / 2, 0, h / 2))]
        face = bm.faces.new(vs)
        for l, uv in zip(face.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
            l[uvl].uv = uv
    return f


def quad_xy(w, d):
    """Horizontal quad facing +Z."""
    def f(bm):
        vs = [bm.verts.new((-w / 2, -d / 2, 0)), bm.verts.new((w / 2, -d / 2, 0)),
              bm.verts.new((w / 2, d / 2, 0)), bm.verts.new((-w / 2, d / 2, 0))]
        bm.faces.new(vs)
    return f


def frame_xy(w, d, t):
    """Square outline (horizontal, facing +Z), outer size w x d, border width t."""
    def f(bm):
        o = [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)]
        i = [(-w / 2 + t, -d / 2 + t), (w / 2 - t, -d / 2 + t), (w / 2 - t, d / 2 - t), (-w / 2 + t, d / 2 - t)]
        ov = [bm.verts.new((x, y, 0)) for x, y in o]
        iv = [bm.verts.new((x, y, 0)) for x, y in i]
        for k in range(4):
            k2 = (k + 1) % 4
            bm.faces.new((ov[k], ov[k2], iv[k2], iv[k]))
    return f


def disc_xy(r, seg=32):
    def f(bm):
        bm.faces.new([bm.verts.new((r * math.cos(2 * math.pi * k / seg), r * math.sin(2 * math.pi * k / seg), 0))
                      for k in range(seg)])
    return f


FONT = None


def text_mesh(body, size=1.0, extrude=0.0, bevel=0.0, offset=0.0, align="CENTER", res=4, align_y="CENTER"):
    global FONT
    if FONT is None:
        FONT = bpy.data.fonts.load(FONT_PATH)
    cu = bpy.data.curves.new("tmp_text", "FONT")
    cu.font = FONT
    cu.body = body
    cu.align_x = align
    cu.align_y = align_y
    cu.size = size
    cu.extrude = extrude
    cu.bevel_depth = bevel
    cu.bevel_resolution = 1
    cu.resolution_u = res
    cu.offset = offset
    ob = bpy.data.objects.new("tmp_text", cu)
    bpy.context.scene.collection.objects.link(ob)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    bpy.data.objects.remove(ob)
    bpy.data.curves.remove(cu)
    return me


def text_outline(body, size, width, align="CENTER", res=3, align_y="CENTER"):
    """Even outline for text_mesh(body, size): a stroke of +-width along every glyph contour plus round-ish joins at the
    corners, drawn behind the fill. (The curve offset that was used before self-intersects at the serifs and corners,
    which left spikes and gaps.) Overlapping strokes are fine: one flat colour."""
    global FONT
    if FONT is None:
        FONT = bpy.data.fonts.load(FONT_PATH)
    cu = bpy.data.curves.new("tmp_text", "FONT")
    cu.font = FONT
    cu.body = body
    cu.align_x = align
    cu.align_y = align_y
    cu.size = size
    cu.resolution_u = res
    cu.fill_mode = "NONE"   # contour edges only
    ob = bpy.data.objects.new("tmp_text", cu)
    bpy.context.scene.collection.objects.link(ob)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    bpy.data.objects.remove(ob)
    bpy.data.curves.remove(cu)
    co = [v.co.xy.copy() for v in me.vertices]
    edges = [tuple(e.vertices) for e in me.edges]
    bpy.data.meshes.remove(me)
    nbr = [[] for _ in co]
    for i, j in edges:
        nbr[i].append(j)
        nbr[j].append(i)

    def f(bm):
        def face(pts):
            fc = bm.faces.new([bm.verts.new((p.x, p.y, 0.0)) for p in pts])
            fc.normal_update()
            if fc.normal.z < 0:
                fc.normal_flip()
        for i, j in edges:
            d = co[j] - co[i]
            if d.length < 1e-9:
                continue
            n = Vector((-d.y, d.x)).normalized() * width
            face([co[i] - n, co[j] - n, co[j] + n, co[i] + n])
        for i, ns in enumerate(nbr):   # round joins: fan between the two stroke ends at each vertex
            if len(ns) != 2:
                continue
            a, b = (co[i] - co[ns[0]]), (co[ns[1]] - co[i])
            if a.length < 1e-9 or b.length < 1e-9:
                continue
            t0, t1 = math.atan2(a.y, a.x), math.atan2(b.y, b.x)
            dt = (t1 - t0 + math.pi) % (2 * math.pi) - math.pi
            if abs(dt) < 1e-4:
                continue
            k = max(1, math.ceil(abs(dt) / math.radians(20)))
            sd = -1 if dt > 0 else 1   # the gap opens on the outer side of the turn only
            arc = [co[i] + Vector((-math.sin(t0 + dt * q / k), math.cos(t0 + dt * q / k))) * (width * sd)
                   for q in range(k + 1)]
            for q in range(k):
                face([co[i], arc[q], arc[q + 1]])
    return f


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


def build_parts(parts, names, coll, parent, locs=None, angle=40):
    """Builds Parts' MBs as objects named names[key] (skips empty ones). Returns dict key -> object."""
    out = {}
    for key, name in names.items():
        mb = parts.parts.get(key)
        if mb is None or mb.empty():
            continue
        out[key] = mb.build(name, coll, parent=parent, angle=angle, location=(locs or {}).get(key))
    return out


# ------------------------------------------------------------------------------------------
# Digit atlas (rendered in Blender): 16 cells, 0-9, cell 10 = blank. The image is 2048 x 256 (power of two) with
# 4:3 pixel aspect, so each 128 x 256 px cell holds a 2:3 frame (like the DIGIT_W x DIGIT_H quads); UVs stay 1/16 x 1
# ------------------------------------------------------------------------------------------
ATLAS_BG = "1c130b"


def render_digit_atlas():
    scn = bpy.context.scene
    objs = []
    gold = glow("tmp_gold", "ffd65a", 1.0)
    gold_dark = glow("tmp_gold_dark", "c98a1e", 1.0)
    outline = glow("tmp_outline", "000000", 0.0)
    for d in range(10):
        for body_mat, off, z, dy in ((outline, 0.075, 0.0, 0.0), (gold_dark, 0.0, 0.01, -0.03), (gold, 0.0, 0.02, 0.0)):
            me = text_mesh(str(d), size=1.25, offset=off)
            me.materials.append(body_mat)
            ob = bpy.data.objects.new("digit", me)
            ob.location = (d + 0.5, 0.75 + dy, z)
            scn.collection.objects.link(ob)
            objs.append(ob)
    cam_data = bpy.data.cameras.new("AtlasCam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = ATLAS_CELLS
    cam = bpy.data.objects.new("AtlasCam", cam_data)
    cam.location = (ATLAS_CELLS / 2, 0.75, 5)
    scn.collection.objects.link(cam)
    scn.camera = cam
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scn.render.engine = eng
            break
        except TypeError:
            pass
    scn.view_settings.view_transform = "Standard"
    scn.render.resolution_x, scn.render.resolution_y = 128 * ATLAS_CELLS, 256
    scn.render.pixel_aspect_x, scn.render.pixel_aspect_y = 4 / 3, 1.0   # frame = 16 x 1.5 units, as at 2048 x 192
    scn.render.film_transparent = False
    world = bpy.data.worlds.new("AtlasWorld")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (*srgb_to_lin(hexc(ATLAS_BG)), 1)
    bg.inputs["Strength"].default_value = 1.0
    scn.world = world
    path = os.path.join(TEX_DIR, "digits.png")
    os.makedirs(TEX_DIR, exist_ok=True)
    scn.render.filepath = path
    scn.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(write_still=True)
    scn.render.pixel_aspect_x = scn.render.pixel_aspect_y = 1.0
    for o in objs:
        bpy.data.objects.remove(o)
    bpy.data.objects.remove(cam)
    for m in (gold, gold_dark, outline):
        bpy.data.materials.remove(m)
    scn.world = None
    scn.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in bpy.types.ColorManagedViewSettings.bl_rna.properties["view_transform"].enum_items] else "Filmic"
    img = bpy.data.images.load(path)
    img.name = "digits"
    return img


# ------------------------------------------------------------------------------------------
# Font atlas (rendered in Blender): all HUD text is one textured quad per glyph (hud_text). The glyph rects are shelf
# packed into FONT_W x FONT_H px at the largest scale that fits: white glyphs with a baked dark outline on a transparent
# background. The text colour is the material's: HudFont_<hex> materials share the atlas, the Unity scene builder reads
# the tint from the name.
# ------------------------------------------------------------------------------------------
FONT_CHARS = "".join(chr(c) for c in range(33, 127)) + "·→"   # printable ASCII, middle dot, arrow
FONT_W, FONT_H = 1024, 512
FONT_OUTLINE = 0.07     # baked outline width (em)
FONT_MARGIN = 0.05      # clear border around each glyph rect (em): mip levels don't bleed into the neighbours
GLYPHS = {}             # char -> (advance, quad rect (x0, y0, x1, y1) in em from the pen on the baseline, uv rect)
FONT_SPACE = 0.25       # advance of " " (em), measured
FONT_CAP = 0.65         # cap height (em), measured: hud_text centres the caps on its z
FONT_IMG = None


def render_font_atlas():
    global FONT_SPACE, FONT_CAP, FONT_IMG
    pad = FONT_OUTLINE + FONT_MARGIN

    def ink(body):
        me = text_mesh(body, size=1.0, align="LEFT", align_y="BOTTOM_BASELINE", res=2)
        box = None
        if me.vertices:
            xs = [v.co.x for v in me.vertices]
            ys = [v.co.y for v in me.vertices]
            box = (min(xs), min(ys), max(xs), max(ys))
        bpy.data.meshes.remove(me)
        return box

    rects = {}
    for c in FONT_CHARS:
        b = ink(c)
        if b is None:
            print(f"font: no glyph for {c!r}")
            continue
        # advance: the ink box of "cc" is one advance wider than the one of "c"
        adv = (ink(c + c)[2] - ink(c + c)[0]) - (b[2] - b[0])
        rects[c] = (adv, (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad))
    xx, xxs = ink("xx"), ink("x x")
    FONT_SPACE = (xxs[2] - xxs[0]) - (xx[2] - xx[0])
    FONT_CAP = ink("H")[3]
    order = sorted(rects, key=lambda c: -(rects[c][1][3] - rects[c][1][1]))   # tallest first

    def pack(ppem):
        """Shelf packing at ppem px per em -> {char: lower left (px)} or None if it doesn't fit."""
        out, x, y, shelf = {}, 0.0, 0.0, 0.0
        for c in order:
            x0, y0, x1, y1 = rects[c][1]
            w, h = math.ceil((x1 - x0) * ppem), math.ceil((y1 - y0) * ppem)
            if x + w > FONT_W:
                x, y, shelf = 0.0, y + shelf, 0.0
            if y + h > FONT_H:
                return None
            out[c] = (x, y)
            x, shelf = x + w, max(shelf, h)
        return out
    lo, hi = 10.0, 400.0
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if pack(mid) else (lo, mid)
    ppem = lo
    spots = pack(ppem)
    W, H = FONT_W / ppem, FONT_H / ppem   # atlas size in em

    scn = bpy.context.scene
    white = glow("tmp_white", "ffffff", 1.0)
    black = glow("tmp_black", "000000", 0.0)
    objs = []
    for c, (adv, (x0, y0, x1, y1)) in rects.items():
        cx, cy = spots[c][0] / ppem, spots[c][1] / ppem   # packed lower left (em)
        loc = (cx - x0, cy - y0)   # glyph rect's lower left on it
        fill = text_mesh(c, size=1.0, align="LEFT", align_y="BOTTOM_BASELINE", res=8)
        fill.materials.append(white)
        bm = bmesh.new()
        text_outline(c, 1.0, FONT_OUTLINE, align="LEFT", res=8, align_y="BOTTOM_BASELINE")(bm)
        outline = bpy.data.meshes.new("tmp_outline")
        bm.to_mesh(outline)
        bm.free()
        outline.materials.append(black)
        for me, z in ((outline, 0.0), (fill, 0.01)):
            ob = bpy.data.objects.new("glyph", me)
            ob.location = (loc[0], loc[1], z)
            scn.collection.objects.link(ob)
            objs.append(ob)
        GLYPHS[c] = (adv, (x0, y0, x1, y1), (cx / W, cy / H, (cx + x1 - x0) / W, (cy + y1 - y0) / H))
    cam_data = bpy.data.cameras.new("FontCam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = W
    cam = bpy.data.objects.new("FontCam", cam_data)
    cam.location = (W / 2, H / 2, 5)
    scn.collection.objects.link(cam)
    scn.camera = cam
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scn.render.engine = eng
            break
        except TypeError:
            pass
    scn.view_settings.view_transform = "Standard"
    scn.render.resolution_x, scn.render.resolution_y = FONT_W, FONT_H
    scn.render.resolution_percentage = 100
    scn.render.film_transparent = True
    world = bpy.data.worlds.new("FontWorld")
    world.use_nodes = True
    next(n for n in world.node_tree.nodes if n.type == "BACKGROUND").inputs["Strength"].default_value = 0.0
    scn.world = world
    path = os.path.join(TEX_DIR, "font.png")
    os.makedirs(TEX_DIR, exist_ok=True)
    scn.render.filepath = path
    scn.render.image_settings.file_format = "PNG"
    scn.render.image_settings.color_mode = "RGBA"
    bpy.ops.render.render(write_still=True)
    scn.render.film_transparent = False
    scn.render.image_settings.color_mode = "RGB"
    for o in objs:
        me = o.data
        bpy.data.objects.remove(o)
        bpy.data.meshes.remove(me)
    bpy.data.objects.remove(cam)
    for m in (white, black):
        bpy.data.materials.remove(m)
    scn.world = None
    scn.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in bpy.types.ColorManagedViewSettings.bl_rna.properties["view_transform"].enum_items] else "Filmic"
    FONT_IMG = bpy.data.images.load(path)
    FONT_IMG.name = "font"
    print(f"font atlas: {len(GLYPHS)} glyphs, {ppem:.1f} px per em")


def font_text(body):
    """body with the glyphs the atlas lacks replaced."""
    for c, alt in (("→", "->"), ("·", ",")):
        if c in body and c not in GLYPHS:
            body = body.replace(c, alt)
    return body


def text_layout(body, size):
    """-> (advance width, [(quad rect (x0, y0, x1, y1) from the start of the baseline, uv rect)]) at this size."""
    pen, quads = 0.0, []
    for c in font_text(body):
        if c == " ":
            pen += FONT_SPACE * size
            continue
        adv, (x0, y0, x1, y1), uv = GLYPHS[c]
        quads.append(((pen + x0 * size, y0 * size, pen + x1 * size, y1 * size), uv))
        pen += adv * size
    return pen, quads


def text_width(body, size):
    """Width of hud_text(body, size), outline included."""
    return text_layout(body, size)[0] + 2 * FONT_OUTLINE * size


# ------------------------------------------------------------------------------------------
# Map
# ------------------------------------------------------------------------------------------
def ground_h(x, z):
    """Terrain height at Unity (x, z): flat in the build area and along the road, hills outside."""
    x0, x1, z0, z1 = FLAT
    dx = max(x0 - x, 0, x - x1)
    dz = max(z0 - z, 0, z - z1)
    out = math.hypot(dx, dz)
    road = smoothf(1.4, 2.4, dist_to_path(x, z))
    hill = 0.35 + 0.65 * (0.5 + 0.5 * mnoise.noise(Vector((x * 0.25, z * 0.25, 3.1))))
    # lower towards the camera edge so the front stays clear
    front = smoothf(-8.4, -5.0, z) * 0.7 + 0.3
    return smoothf(0.2, 2.6, out) * road * hill * 0.9 * front


def build_terrain(M, coll, parent):
    x0, x1, z0, z1 = PLATEAU
    # ~0.4 grid (the hills are gentle, the road is in the texture); the steps fit the plateau exactly
    nx = int(round((x1 - x0) / GROUND_STEP))
    nz = int(round((z1 - z0) / GROUND_STEP))
    sx, sz = (x1 - x0) / nx, (z1 - z0) / nz
    top = MB()
    bm = top.bm
    uvl = top.uv
    verts = [[None] * (nx + 1) for _ in range(nz + 1)]
    for j in range(nz + 1):
        for i in range(nx + 1):
            ux, uz = x0 + i * sx, z0 + j * sz
            verts[j][i] = bm.verts.new(U(ux, ground_h(ux, uz), uz))
    for j in range(nz):
        for i in range(nx):
            # Unity->Blender mirrors x and z, so this order faces up in Blender
            f = bm.faces.new((verts[j][i], verts[j + 1][i], verts[j + 1][i + 1], verts[j][i + 1]))
            for l in f.loops:
                ux, uz = -l.vert.co.x, -l.vert.co.y
                l[uvl].uv = ((ux - x0) / (x1 - x0), (uz - z0) / (z1 - z0))
    bm.normal_update()
    bm.faces.ensure_lookup_table()
    ground_faces = list(bm.faces)
    if ground_faces[0].normal.z < 0:
        for f in ground_faces:
            f.normal_flip()
    for f in ground_faces:
        f.material_index = top.mi(M["ground"])

    # cliff skirt in the same mesh (one smooth surface): walk the boundary, add rings going down. The top ring is the
    # ground's boundary row; a rounded lip (quarter ellipse, horizontal tangent at the grass) leads into the cliff.
    ring = [(i, 0) for i in range(nx)] + [(nx, j) for j in range(nz)] + \
           [(i, nz) for i in range(nx, 0, -1)] + [(0, j) for j in range(nz, 0, -1)]
    pts = []
    for i, j in ring:
        ux, uz = x0 + i * sx, z0 + j * sz
        o = (0, -1) if j == 0 and i < nx else (1, 0) if i == nx and j < nz else (0, 1) if j == nz and i > 0 else (-1, 0)
        if i in (0, nx) and j in (0, nz):   # corner: mitred, it moves along both sides' normals (no overlap / fold)
            o = (1 if i else -1, 1 if j else -1)
        pts.append((ux, uz, ground_h(ux, uz), o))
    # arc length around the edge for u, with a whole number of texture tiles so the wrap at the start is seamless
    arc = [0.0]
    for a, b in zip(pts, pts[1:] + pts[:1]):
        arc.append(arc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    tile = arc[-1] / max(1, round(arc[-1] / 4.0))
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    cliff = top
    # (dy, out, jitter weight, dy relative to the ground height?)
    LIP_A, LIP_B, LIP_N = 0.4, 0.62, 6
    levels = [(0.0, 0.0, 0.0, True)]
    for q in range(1, LIP_N + 1):
        th = math.pi / 2 * q / LIP_N
        levels.append((-LIP_B * (1 - math.cos(th)), LIP_A * math.sin(th), (q / LIP_N) ** 3 * 0.5, True))
    levels += [(-1.6, 0.15, 1.0, False), (-2.8, 0.4, 1.0, False), (-CLIFF, -0.6, 1.0, False)]
    rings = []
    vtop = {}   # vert -> ground height of its column (the soil texture's grassy lip sits at v = 1)
    for li, (dy, out, jw, rel) in enumerate(levels):
        if li == 0:   # shared with the ground grid
            rings.append([verts[j][i] for i, j in ring])
            for k, vv in enumerate(rings[-1]):
                vtop[vv] = (pts[k][2], k)
            continue
        rr = []
        for k, (ux, uz, h, o) in enumerate(pts):
            jit = mnoise.noise(Vector((ux * 0.7, uz * 0.7, li * 1.7))) * 0.45 * jw
            y = (h + dy if rel else dy) + jit * 0.5
            off = out + jit
            px, pz = ux + o[0] * off, uz + o[1] * off
            if off < 0:   # inset ring: squeeze the side's points too, or they cross the mitred corner and fold
                d = -off
                if o[0] == 0:
                    px = x0 + d + (ux - x0) * (x1 - x0 - 2 * d) / (x1 - x0)
                if o[1] == 0:
                    pz = z0 + d + (uz - z0) * (z1 - z0 - 2 * d) / (z1 - z0)
            rr.append(bm.verts.new(U(px, y, pz)))
            vtop[rr[-1]] = (h, k)
        rings.append(rr)
    n = len(pts)
    skirt = []
    for li in range(len(rings) - 1):
        for k in range(n):
            k2 = (k + 1) % n
            skirt.append(bm.faces.new((rings[li][k], rings[li][k2], rings[li + 1][k2], rings[li + 1][k])))
    for f in skirt:
        f.normal_update()
    # make normals point outwards (test a face of the steep part)
    f0 = skirt[n * LIP_N]
    c = f0.calc_center_median()
    if f0.normal.dot(Vector((c.x + cx, c.y + cz, 0))) < 0:  # Blender centre = (-cx, -cz)
        for f in skirt:
            f.normal_flip()
    for f in skirt:
        f.material_index = cliff.mi(M["soil"])
        ks = [vtop[l.vert][1] for l in f.loops]
        wrap = 0 in ks and n - 1 in ks
        for l in f.loops:   # u: ~4 units per tile along the edge; v: 0 at the bottom .. 1 at the top of the column
            h, k = vtop[l.vert]
            u = arc[-1] if (k == 0 and wrap) else arc[k]
            l[cliff.uv].uv = (u / tile, 0.005 + 0.99 * (l.vert.co.z + CLIFF + 0.35) / (h + CLIFF + 0.35))
    # underside: fan from a centre bulging down, closes the floating island for views from below. Rocky, with a
    # top-down planar projection (the soil texture only tiles horizontally, so it would stretch here)
    mid = bm.verts.new(U(cx, -CLIFF - 0.9, cz))
    for k in range(n):
        f = bm.faces.new((rings[-1][k], rings[-1][(k + 1) % n], mid))
        f.normal_update()
        if f.normal.z > 0:
            f.normal_flip()
        f.material_index = cliff.mi(M["rock"])
        for l in f.loops:
            l[cliff.uv].uv = (l.vert.co.x / 3.0, l.vert.co.y / 3.0)
    top.build("Ground", coll, parent=parent, angle=None)   # fully smooth: grass, rounded lip, cliff and underside


def tree_pine(mb, M, x, z, s, seed):
    h = ground_h(x, z)
    bx, by, bz = U(x, h, z)
    Mw = T(bx, by, bz) @ R("Z", seed * 57) @ S(s)
    mb["bark"].add(cyl(0.12, 0.07, -0.1, 0.7), M["bark"], Mw, uv="cyl")
    for k, (z0, r, hh) in enumerate(((0.45, 0.85, 1.1), (1.0, 0.68, 0.95), (1.5, 0.5, 0.8), (1.95, 0.3, 0.6))):
        mb["pine"].add(cyl(r, 0.02, z0, z0 + hh, seg=9), M["pine"], Mw @ R("Z", k * 17), uvs=1.5)


def tree_round(mb, M, x, z, s, seed):
    h = ground_h(x, z)
    bx, by, bz = U(x, h, z)
    Mw = T(bx, by, bz) @ R("Z", seed * 41) @ S(s)
    mb["bark"].add(sweep([(0, 0, -0.1), (0.05, 0, 0.6), (-0.03, 0.02, 1.1)], [0.15, 0.11, 0.08], seg=7), M["bark"], Mw)
    rng = random.Random(seed)
    for k in range(5):
        a = k * 1.3 + rng.random()
        r = 0.45 + rng.random() * 0.2
        mb["leaves"].add(ico(r, 2, displace=0.25, seed=seed + k), M["leaves"] if k % 2 else M["leaves_light"],
                         Mw @ T(math.cos(a) * 0.35, math.sin(a) * 0.35, 1.25 + rng.random() * 0.4), uvs=1.5)
    mb["leaves"].add(ico(0.55, 2, displace=0.25, seed=seed + 9), M["leaves"], Mw @ T(0, 0, 1.75), uvs=1.5)


def rock(mb, M, x, z, s, seed, sink=0.25):
    h = ground_h(x, z)
    bx, by, bz = U(x, h, z)
    mb["rock"].add(ico(0.5, 2, displace=0.35, seed=seed, squash=(1.2, 1.0, 0.7)), M["rock"],
                   T(bx, by, bz - sink * s) @ R("Z", seed * 33) @ S(s), uvs=0.8)


def bush(mb, M, x, z, s, seed):
    h = ground_h(x, z)
    bx, by, bz = U(x, h, z)
    for k in range(3):
        a = k * 2.1 + seed
        mb["leaves"].add(ico(0.3, 1, displace=0.3, seed=seed + k), M["leaves_light"] if k else M["leaves"],
                         T(bx + math.cos(a) * 0.2 * s, by + math.sin(a) * 0.2 * s, bz + 0.12 * s) @ S(s), uvs=1.5)


def mushroom(mb, M, x, z, s):
    h = ground_h(x, z)
    bx, by, bz = U(x, h, z)
    Mw = T(bx, by, bz) @ S(s)
    mb["flowers"].add(cyl(0.035, 0.03, 0, 0.12), M["mush_stem"], Mw)
    mb["flowers"].add(uvsphere(0.09, 10, 6, zmin=0.0), M["mush_red"], Mw @ T(0, 0, 0.1) @ S(1, 1, 0.7))


# --- Portal: rough rock texture, irregular standing stones, layered swirl ------------------
def tex_portal_rock(n=512, seed=811):
    """Weathered natural rock (no blocks): warped Worley plates with cracks, moss in patches, lichen specks."""
    rng = np.random.default_rng(seed)
    t = (np.arange(n) + 0.5) / n
    X, Y = np.meshgrid(t, t)
    wx, wy = noise(n, seed + 1, 1.8) - 0.5, noise(n, seed + 2, 1.8) - 0.5

    def worley(g, warp):
        px, py = (X + wx * warp) * g, (Y + wy * warp) * g
        pts = rng.random((g, g, 2))
        f1, f2 = np.full(X.shape, 9.0), np.full(X.shape, 9.0)
        idx = np.zeros(X.shape, int)
        cx, cy = np.floor(px).astype(int), np.floor(py).astype(int)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                ix, iy = cx + dx, cy + dy
                jx, jy = ix % g, iy % g
                d = np.hypot(px - (ix + pts[jy, jx, 0]), py - (iy + pts[jy, jx, 1]))
                closer = d < f1
                f2 = np.where(closer, f1, np.minimum(f2, d))
                idx = np.where(closer, jy * g + jx, idx)
                f1 = np.minimum(f1, d)
        return f2 - f1, idx

    e_big, cell = worley(4, 0.12)
    e_fine, _ = worley(11, 0.06)
    v = noise(n, seed + 3, 1.6) * 0.5 + noise(n, seed + 4, 1.0) * 0.3 + noise(n, seed + 5, 0.5) * 0.2
    crack = 1 - smooth(0.0, 0.07, e_big)
    fine_mask = smooth(0.45, 0.7, noise(n, seed + 8, 1.7))
    crack_f = (1 - smooth(0.0, 0.05, e_fine)) * fine_mask
    bulge = smooth(0.0, 0.35, e_big)
    tint = rng.uniform(-0.1, 0.1, 16)[cell]
    face = np.clip(v * 0.75 + 0.1 + tint + bulge * 0.12, 0, 1)
    rgb = ramp(face, stops("2e2a33", "48434f", "635d6b", "837c88", "a49da4"))
    rgb *= (1 - 0.7 * crack - 0.35 * crack_f)[..., None]
    rgb += (np.exp(-((e_big - 0.1) / 0.035) ** 2) * 0.07)[..., None]   # worn, lighter plate edges
    # moss in patches, creeping out of the cracks
    near_crack = 1 - smooth(0.0, 0.22, e_big)
    moss = smooth(0.6, 0.78, noise(n, seed + 6, 2.0) * 0.8 + near_crack * 0.25 + noise(n, seed + 7, 0.6) * 0.15)
    moss_rgb = ramp(noise(n, seed + 9, 0.8), stops("33491f", "4e6b2b", "6e8c3a"))
    rgb = rgb * (1 - moss[..., None] * 0.8) + moss_rgb * moss[..., None] * 0.8
    lichen = smooth(0.9, 0.96, noise(n, seed + 10, 0.25)) * (1 - moss)
    rgb = rgb * (1 - lichen[..., None] * 0.5) + np.array(hexc("bdb88e")) * lichen[..., None] * 0.5
    h = bulge * 0.35 + v * 0.45 - crack * 0.6 - crack_f * 0.25 + moss * 0.08
    return save_image("portal_rock", rgb), save_image("portal_rock_n", normal_from_height(h, 9.0), True)


def portal_polar(n):
    t = (np.arange(n) + 0.5) / n * 2 - 1
    X, Y = np.meshgrid(t, t)
    return np.hypot(X, Y), np.arctan2(Y, X)


def tex_portal_vortex(n=512):
    """Opaque back swirl: logarithmic spiral arms (look right when spun), dark rim, bright core."""
    r, a = portal_polar(n)
    lr = np.log(r + 0.08)
    nz = noise(n, 721, 1.6)
    arms = (0.5 + 0.5 * np.sin(4 * a + 5.5 * lr + nz * 2.5)) ** 2
    arms2 = (0.5 + 0.5 * np.sin(7 * a + 8.0 * lr + nz * 3.0 + 1.3)) ** 3
    fall = np.clip(1 - r, 0, 1)
    v = (arms * 0.65 + arms2 * 0.35) * (0.3 + 0.7 * fall) + np.exp(-(r / 0.2) ** 2) * 0.9 + fall ** 2 * 0.25
    v = np.clip(v * (1 - 0.6 * smooth(0.85, 1.0, r)), 0, 1)
    return save_image("portal_vortex", ramp(v, stops("12041f", "3a0f6e", "6f2fc0", "b07ff0", "f4e6ff")))


def tex_portal_wisps(n=512):
    """Front swirl: transparent wisps spiralling the other way + sparkles. RGBA, colour fades to black with alpha."""
    r, a = portal_polar(n)
    lr = np.log(r + 0.1)
    phase = 3 * a - 4.5 * lr + noise(n, 731, 1.6) * 1.5
    # noise sampled in spiral coordinates (seamless around the centre), streaked along the arms
    m = 96
    N = noise(m, 733, 1.5, aniso=(1, 3))
    fs, ft = (phase / (2 * np.pi)) % 1.0 * m, (lr * 0.4 + 0.95) * m
    s0, t0 = np.floor(fs).astype(int), np.floor(ft).astype(int)
    ds, dt = fs - s0, ft - t0
    s0, t0, s1, t1 = s0 % m, t0 % m, (s0 + 1) % m, (t0 + 1) % m
    pn = (N[t0, s0] * (1 - ds) + N[t0, s1] * ds) * (1 - dt) + (N[t1, s0] * (1 - ds) + N[t1, s1] * ds) * dt
    w = smooth(0.5, 0.97, 0.5 + 0.5 * np.sin(phase)) * smooth(0.25, 0.75, pn)
    w2 = smooth(0.85, 0.99, 0.5 + 0.5 * np.sin(5 * a - 6.5 * lr + noise(n, 734, 1.6) * 2.0 + 2.0)) * 0.6
    # sparse soft sparkles
    rng = np.random.default_rng(735)
    sp = np.zeros((n, n))
    for _ in range(140):
        cx, cy, rad = rng.integers(0, n), rng.integers(0, n), rng.uniform(1.2, 3.2)
        x0, x1, y0, y1 = max(cx - 8, 0), min(cx + 9, n), max(cy - 8, 0), min(cy + 9, n)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        sp[y0:y1, x0:x1] = np.maximum(sp[y0:y1, x0:x1], np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * rad ** 2)))
    alpha = np.clip(w * 0.8 + w2 * 0.45 + sp * 0.9, 0, 0.9) * smooth(1.0, 0.8, r) * (0.25 + 0.75 * smooth(0.04, 0.35, r))
    rgb = ramp(np.clip(w * 0.5 + w2 * 0.3 + sp * 0.8 + (1 - r) * 0.25, 0, 1), stops("8a3cff", "c58cff", "ffc8f4", "ffffff"))
    rgb *= np.sqrt(alpha)[..., None]
    rgba = np.concatenate([np.clip(rgb, 0, 1), alpha[..., None]], axis=-1).astype(np.float32)
    img = bpy.data.images.new("portal_wisps", n, n, alpha=True)
    img.pixels.foreach_set(rgba.ravel())
    os.makedirs(TEX_DIR, exist_ok=True)
    img.filepath_raw = os.path.join(TEX_DIR, "portal_wisps.png")
    img.file_format = "PNG"
    img.save()
    img.alpha_mode = "STRAIGHT"
    return img


def portal_materials(M):
    if "portal_rock" in M:
        return
    rk, rkn = tex_portal_rock()
    M["portal_rock"] = make_mat("PortalRock", tex=rk, normal=rkn, rough=0.88, nstrength=0.9)
    M["portal_vortex"] = make_mat("PortalVortex", tex=tex_portal_vortex(), rough=0.6, emit_tex=True,
                                  emit_strength=1.8, double_sided=True)
    m = make_mat("PortalSwirlFront", tex=tex_portal_wisps(), rough=0.5, emit_tex=True, emit_strength=2.2,
                 double_sided=True)
    nt = m.node_tree
    p = next(nd for nd in nt.nodes if nd.type == "BSDF_PRINCIPLED")
    tx = next(nd for nd in nt.nodes if nd.type == "TEX_IMAGE")
    nt.links.new(tx.outputs["Alpha"], p.inputs["Alpha"])
    try:
        m.surface_render_method = "BLENDED"
    except AttributeError:
        m.blend_method = "BLEND"
    M["portal_wisps"] = m


def rock_block(sx, sy, sz, seed, amp=0.03, taper=0.0, rad=0.05, cuts=4, freq=2.5):
    """Irregular standing-stone block centred at the origin (z up), tapering towards the top."""
    def f(bm):
        tmp = bmesh.new()   # built separately, then merged (keeps the other parts' verts untouched)
        bmesh.ops.create_cube(tmp, size=1.0)
        bmesh.ops.subdivide_edges(tmp, edges=list(tmp.edges), cuts=cuts, use_grid_fill=True)
        half = (sx / 2, sy / 2, sz / 2)
        so = Vector((seed, seed * 1.7, seed * 0.3))
        for v in tmp.verts:
            u = v.co.copy()
            c = Vector((u.x * sx, u.y * sy, u.z * sz))
            q = Vector([max(-half[i] + rad, min(half[i] - rad, c[i])) for i in range(3)])
            if (c - q).length > 1e-6:
                c = q + (c - q).normalized() * rad
            k = 1 - taper * (c.z / sz + 0.5)
            nv = mnoise.noise(c * freq + so) * 0.7 + mnoise.noise(c * freq * 3 + so * 2) * 0.3
            v.co = Vector((c.x * k, c.y * k, c.z)) + u.normalized() * amp * nv
        me = bpy.data.meshes.new("tmp_rock")
        tmp.to_mesh(me)
        tmp.free()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    return f


def rock_disc(r, z0, z1, seed, seg=20, jitter=0.06, bev=0.07):
    """Irregular round slab with a worn top edge."""
    def f(bm):
        so = Vector((seed, seed * 0.6, seed * 1.9))
        bot, mid, top = [], [], []
        for i in range(seg):
            a = 2 * math.pi * i / seg
            ca, sa = math.cos(a), math.sin(a)
            rr = r * (1 + jitter * mnoise.noise(Vector((ca * 1.5, sa * 1.5, 0)) + so))
            dz = 0.025 * mnoise.noise(Vector((ca * 3, sa * 3, 1)) + so)
            bot.append(bm.verts.new((rr * ca, rr * sa, z0)))
            mid.append(bm.verts.new((rr * ca, rr * sa, z1 - bev + dz)))
            top.append(bm.verts.new(((rr - bev) * ca, (rr - bev) * sa, z1 + dz * 0.5)))
        c = bm.verts.new((0, 0, z1 + 0.01))
        bm.faces.new(list(reversed(bot)))
        for i in range(seg):
            j = (i + 1) % seg
            bm.faces.new((bot[i], bot[j], mid[j], mid[i]))
            bm.faces.new((mid[i], mid[j], top[j], top[i]))
            bm.faces.new((top[i], top[j], c))
    return f


def rock_ring(R_, r, seg=64, rseg=10, blocks=8, seed=3.0, uvs=0.55):
    """Torus (in XY) of `blocks` lumpy voussoir stones with V-grooves between them; unwrapped UVs (no stretching)."""
    def f(bm):
        uvl = bm.loops.layers.uv.verify()
        rng = random.Random(seed)
        bscale = [rng.uniform(0.94, 1.06) for _ in range(blocks)]
        so = Vector((seed, seed * 1.3, seed * 0.7))
        rings = []
        for i in range(seg):
            a = 2 * math.pi * i / seg
            fb = (a * blocks / (2 * math.pi) + 0.5) % 1.0          # block centres at a = k * 2pi / blocks
            groove = 0.86 + 0.14 * smoothf(0.0, 0.14, min(fb, 1 - fb))
            rb = r * groove * bscale[int(a * blocks / (2 * math.pi) + 0.5) % blocks]
            cdir = Vector((math.cos(a), math.sin(a), 0))
            ring = []
            for k in range(rseg):
                b = 2 * math.pi * k / rseg
                p0 = cdir * (R_ + rb * math.cos(b)) + Vector((0, 0, rb * math.sin(b)))
                d = 1 + 0.08 * mnoise.noise(p0 * 4.0 + so)
                ring.append(bm.verts.new(cdir * (R_ + rb * d * math.cos(b)) + Vector((0, 0, rb * d * math.sin(b)))))
            rings.append(ring)
        cu, cv = 2 * math.pi * R_ * uvs / seg, 2 * math.pi * r * uvs / rseg
        for i in range(seg):
            i2 = (i + 1) % seg
            for k in range(rseg):
                k2 = (k + 1) % rseg
                face = bm.faces.new((rings[i][k], rings[i2][k], rings[i2][k2], rings[i][k2]))
                for l, (ui, vi) in zip(face.loops, ((i, k), (i + 1, k), (i + 1, k + 1), (i, k + 1))):
                    l[uvl].uv = (ui * cu, vi * cv)
    return f


def portal_box_uv(mb, faces, scale, off):
    """World-space box projection per face (even texel density, no stretching)."""
    for f in faces:
        f.normal_update()
        a = max(range(3), key=lambda i: abs(f.normal[i]))
        ui, vi = ((1, 2), (0, 2), (0, 1))[a]
        for l in f.loops:
            co = l.vert.co
            l[mb.uv].uv = (co[ui] * scale + off[0], co[vi] * scale + off[1])


def build_portal(M, coll, parent):
    portal_materials(M)
    x, z = PATH_PTS[0]
    bx, by, bz = U(x - 0.4, 0, z)
    # the ring faces Unity +x (along the road) = Blender -x
    Mw = T(bx, by, bz)
    rk = M["portal_rock"]
    mb = Parts()
    st = mb["stone"]
    boxed = []   # (faces, uv offset) for world-space box UVs
    boxed.append((st.add(rock_disc(1.62, -0.3, 0.03, 11.0, seg=24), rk, Mw, uv="none"), (0.1, 0.3)))
    boxed.append((st.add(rock_disc(1.55, -0.05, 0.15, 12.0, seg=22, jitter=0.05, bev=0.06), rk,
                         Mw @ T(0.05, 0, 0) @ S(0.6, 1, 1), uv="none"), (0.6, 0.2)))
    ph, pw, taper, pz0 = 2.7, 0.56, 0.22, 0.05
    for i, s in enumerate((-1, 1)):
        boxed.append((st.add(rock_block(pw, pw, ph, 20.0 + i * 7, amp=0.035, taper=taper, rad=0.06, cuts=6), rk,
                             Mw @ T(0, s * 1.25, pz0 + ph / 2) @ R("Z", s * 4), uv="none"), (0.2 + i * 0.37, 0.1)))
        boxed.append((st.add(rock_block(0.74, 0.74, 0.24, 30.0 + i * 5, amp=0.03, rad=0.07, cuts=3), rk,
                             Mw @ T(0, s * 1.25, 2.78) @ R("Z", s * 9), uv="none"), (0.5, 0.7 + i * 0.2)))
        # glowing crystal on top
        mb["rune"].add(ico(0.12, 1, squash=(0.8, 0.8, 2.3)), M["rune"], Mw @ T(0, s * 1.25, 3.12) @ R("Z", 20))
    ring = st.add(rock_ring(1.25, 0.17, seg=64, rseg=10, blocks=8), rk, Mw @ T(0, 0, 1.6) @ R("Y", 90), uv="none")
    # rubble around the plinth (back and sides, the road runs off the front = Blender -x)
    for k, (ox, oy, rs) in enumerate(((0.95, 1.45, 0.2), (1.3, 0.5, 0.14), (0.7, -1.55, 0.17), (1.25, -0.9, 0.12),
                                      (-0.35, 1.7, 0.13), (-0.5, -1.68, 0.11))):
        boxed.append((st.add(ico(rs, 2, displace=0.35, seed=40 + k * 3, squash=(1.2, 1.0, 0.7)), rk,
                             Mw @ T(ox, oy, 0.02) @ R("Z", k * 47), uv="none"), (k * 0.13, k * 0.29)))
    for faces, off in boxed:
        portal_box_uv(st, faces, 0.55, off)
    names = {"stone": "PortalStone", "rune": "PortalRunes"}
    root = empty("Portal", coll, parent)
    build_parts(mb, names, coll, root, angle=55)
    # swirls: origin at the ring centre, identity rotation, disc normal = Blender local x (spin around local x)
    for name, mat, rad, dx in (("PortalSwirl", M["portal_vortex"], 1.14, 0.0),
                               ("PortalSwirlFront", M["portal_wisps"], 1.1, -0.06)):
        sw = MB()
        sw.add(disc_xy(rad, 48), mat, T(dx, 0, 0) @ R("Y", 90),
               uv=lambda co, rad=rad: (co.x / (2 * rad) + 0.5, co.y / (2 * rad) + 0.5))
        sw.build(name, coll, parent=root, location=(bx, by, bz + 1.6))
    return root


# ------------------------------------------------------------------------------------------
# Keep (castle at the end of the road) + NeedleFlag (own glb with animation, Unity puts instances on the keep)
# ------------------------------------------------------------------------------------------
KEEP_C = (12.25, -2.25)         # castle centre (Unity x, z); the road (PATH_PTS[-1]) ends inside its gate tunnel
KEEP_HA, KEEP_HB = 1.55, 2.1    # corner tower centres at centre + (+-HA, +-HB) (Unity x, z)
KEEP_TOWER_APEX = 4.8           # corner tower cone roof apex (Unity y)
KEEP_MAIN = (0.5, 0.55, 0.68, 5.6)   # main keep: offset from the centre (Unity x, z), half size, roof apex
# NeedleFlag.glb instances: (pole base in Unity coordinates, Unity yaw in degrees). Yaw 42: the cloth blows to the
# left (into the picture, the keep sits at the right edge of the game view), square to the main camera's view.
# The two towers flanking the gate + the main keep. Keep in sync with the scene builder.
KEEP_FLAG_SPOTS = [((10.7, 4.7, -4.35), 42.0),      # gate tower, front
                   ((10.7, 4.7, -0.15), 42.0),      # gate tower, back
                   ((12.75, 5.5, -1.7), 42.0)]      # main keep

# NeedleFlag (ported from the BowShooting sample, scaled by NF_S)
NF_S = 0.25
NF_W, NF_H = 3.4 * NF_S, 1.7 * NF_S
NF_POLE = 1.3
NF_LOOP = 30                    # frames per wave cycle (1 s at 30 fps)
NF_PHASES = (0, 90, 180, 270)
NF_NX, NF_NZ = 30, 12
NEEDLE_LOGO = os.path.normpath(os.path.join(HERE, "..", "..", "20250617-BowShooting", "Models~", "source",
                                            "needle_logo_white.png"))


def tex_needle_flag(w=1024, h=512):
    """Dark cloth with the Needle logo (white wordmark) in the middle, a brand-green hem at the pole side.
    Two designs side by side: u 0..0.5 = front face (hem left), u 0.5..1 = back face (hem right, laid out as seen
    from the back), so the logo reads correctly from both sides."""
    logo = bpy.data.images.load(NEEDLE_LOGO)
    lw = int(w * 0.8)
    lh = int(round(lw * logo.size[1] / logo.size[0]))
    logo.scale(lw, lh)
    px = np.array(logo.pixels[:]).reshape(lh, lw, 4)  # row 0 = bottom, values as stored (sRGB)
    bpy.data.images.remove(logo)
    a = px[..., 3:4]
    u = np.linspace(0, 1, w, endpoint=False)[None, :]
    v = np.linspace(0, 1, h, endpoint=False)[:, None]
    weave = 0.5 + 0.5 * np.sin(2 * np.pi * u * 220) * np.sin(2 * np.pi * v * 110)
    hem_col = ramp(np.broadcast_to(v, (h, w)), [(0, hexc("0ba398")), (0.5, hexc("acd842")), (1, hexc("d7db0a"))])
    halves = []
    for k, front in enumerate((True, False)):
        shade = 0.9 + 0.05 * weave + 0.1 * noise(w, 72 + k, power=1.3, m=h)
        col = np.broadcast_to(np.array(hexc("23272f")), (h, w, 3)) * shade[..., None]
        hem = ((u < 0.045) if front else (u > 0.955)) & np.ones_like(v, dtype=bool)
        col = np.where(hem[..., None], hem_col * shade[..., None], col)
        x0, y0 = (int(w * 0.11) if front else w - int(w * 0.11) - lw), (h - lh) // 2
        col[y0:y0 + lh, x0:x0 + lw] = col[y0:y0 + lh, x0:x0 + lw] * (1 - a) + px[..., :3] * a
        halves.append(col)
    return save_image("flag_needle", np.concatenate(halves, axis=1))


def keep_materials(M):
    if "keep_dark" in M:
        return
    M["keep_dark"] = make_mat("KeepDark", color="15100d", rough=1.0)
    M["keep_window"] = glow("KeepWindow", "ffc35a", 1.8)
    M["flag"] = make_mat("NeedleFlag", tex=tex_needle_flag(), rough=0.85)   # 2 layers (front / back) instead


def keep_cone(mb, mat, Mw, r1, r2, z0, z1, seg=18, uvs=0.8, caps=True):
    """cyl() with a seam-free angular UV (u = arc length at the base, v = slant height), transformed by Mw."""
    faces = mb.add(cyl(r1, r2, z0, z1, seg=seg, caps=caps), mat, uv=None)
    slant = math.hypot(r1 - r2, z1 - z0) / (z1 - z0)
    ru = max(r1, r2) * uvs
    off = (random.random(), random.random())
    for f in faces:
        loops = list(f.loops)
        if abs(f.normal.z) > 0.999:
            for l in loops:
                l[mb.uv].uv = (l.vert.co.x * uvs + off[0], l.vert.co.y * uvs + off[1])
            continue
        angs = [math.atan2(l.vert.co.y, l.vert.co.x) if l.vert.co.xy.length > 1e-5 else None for l in loops]
        ref = next(a for a in angs if a is not None)
        angs = [None if a is None else a + round((ref - a) / (2 * math.pi)) * 2 * math.pi for a in angs]
        known = [a for a in angs if a is not None]
        mean = sum(known) / len(known)
        for l, a in zip(loops, angs):
            l[mb.uv].uv = ((mean if a is None else a) * ru + off[0], (l.vert.co.z - z0) * slant * uvs + off[1])
    bmesh.ops.transform(mb.bm, matrix=Mw, verts=list({v for f in faces for v in f.verts}))
    return faces


def keep_frustum(h0, h1, z0, z1, cap=True):
    """Square frustum with half sizes h0 (bottom) and h1 (top); h1 = 0 gives a pyramid (hip roof)."""
    def f(bm):
        corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
        b = [bm.verts.new((sx * h0, sy * h0, z0)) for sx, sy in corners]
        if h1 > 0:
            t = [bm.verts.new((sx * h1, sy * h1, z1)) for sx, sy in corners]
            bm.faces.new(t)
            for i in range(4):
                bm.faces.new((b[i], b[(i + 1) % 4], t[(i + 1) % 4], t[i]))
        else:
            apex = bm.verts.new((0, 0, z1))
            for i in range(4):
                bm.faces.new((b[i], b[(i + 1) % 4], apex))
        if cap:
            bm.faces.new(list(reversed(b)))
    return f


def needle_flag_points(top, phase=None):
    """Cloth vertices (x away from the pole, z up), row by row along x. Without phase: the hanging rest shape;
    with phase: rest + a wave travelling to the free end, linear in (cos, sin) of the phase, so blending the
    0/90/180/270 keys with cos/sin weights gives any phase in between."""
    pts = []
    for i in range(NF_NX + 1):
        t = i / NF_NX
        for k in range(NF_NZ + 1):
            s = k / NF_NZ
            x = 0.035 + t * NF_W
            y = 0.0
            z = top - NF_H + s * NF_H - 0.25 * NF_S * t * t
            if phase is not None:
                arg = 2 * math.pi * 1.6 * t + 0.8 * s - math.radians(phase)
                y += 0.2 * NF_S * math.sin(arg) * t ** 0.8
                z += 0.05 * NF_S * math.cos(arg) * t * (1 - 0.5 * s)
            pts.append((x, y, z))
    return pts


def build_needle_flag(M):
    """NeedleFlag (origin = foot of the pole, at the world origin): NeedleFlagPole + NeedleFlagCloth. The cloth has the
    blend shapes Wave0/90/180/270 and the looping NLA track FlagWave (1 s) that blends them with cos/sin weights."""
    keep_materials(M)
    coll = new_coll("NeedleFlag")
    flag = empty("NeedleFlag", coll, size=0.3)
    mb = MB()
    mb.add(cyl(0.065, 0.04, -0.12, 0.06, seg=10), M["iron"], uvs=2)          # collar on the roof tip
    mb.add(cyl(0.03, 0.022, -0.1, NF_POLE, seg=10), M["iron"], uvs=2)
    mb.add(ico(0.05, 2), M["gold"], T(0, 0, NF_POLE + 0.035), uv=None)
    top = NF_POLE - 0.04
    for rz in (top, top - NF_H / 2, top - NF_H):
        mb.add(cyl(0.036, 0.036, -0.008, 0.008, seg=10), M["iron"], T(0, 0, rz), uvs=2)
    mb.build("NeedleFlagPole", coll, parent=flag, angle=50)

    # cloth: two single-sided layers on the same vertices positions, the front one facing Blender -Y (texture
    # u 0..0.5), the back one facing +Y (u 0.5..1, mirrored layout) => the logo reads correctly from both sides
    rows = NF_NZ + 1
    nv = (NF_NX + 1) * rows
    faces = [(i * rows + k, (i + 1) * rows + k, (i + 1) * rows + k + 1, i * rows + k + 1)
             for i in range(NF_NX) for k in range(NF_NZ)]
    faces += [tuple(nv + idx for idx in reversed(f)) for f in faces]
    me = bpy.data.meshes.new("NeedleFlagCloth")
    me.from_pydata(needle_flag_points(top) * 2, [], faces)
    uv = me.uv_layers.new(name="UVMap")
    for loop in me.loops:
        back, vi = divmod(loop.vertex_index, nv)
        i, k = divmod(vi, rows)
        t = i / NF_NX
        uv.data[loop.index].uv = (0.5 + 0.5 * (1 - t) if back else 0.5 * t, k / NF_NZ)
    me.materials.append(M["flag"])
    for poly in me.polygons:
        poly.use_smooth = True
    cloth = bpy.data.objects.new("NeedleFlagCloth", me)
    coll.objects.link(cloth)
    cloth.parent = flag

    cloth.shape_key_add(name="Basis", from_mix=False)
    keys = []
    for phase in NF_PHASES:
        kb = cloth.shape_key_add(name="Wave%d" % phase, from_mix=False)
        for idx, co in enumerate(needle_flag_points(top, phase) * 2):
            kb.data[idx].co = co
        keys.append(kb)
    # one wave cycle: inside each quarter turn a, the neighbouring keys get cos(a) / sin(a)
    for f in range(NF_LOOP + 1):
        quarters = 4.0 * f / NF_LOOP
        q = int(math.floor(quarters)) % 4
        a = (quarters - math.floor(quarters)) * math.pi / 2
        weights = [0.0] * 4
        weights[q] = math.cos(a)
        weights[(q + 1) % 4] += math.sin(a)
        for kb, w in zip(keys, weights):
            kb.value = w
            kb.keyframe_insert("value", frame=f)
    ad = me.shape_keys.animation_data
    action = ad.action
    action.name = "FlagWave"
    try:
        fcurves = action.fcurves
    except AttributeError:
        fcurves = [fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
    track = ad.nla_tracks.new()
    track.name = "FlagWave"
    strip = track.strips.new("FlagWave", 0, action)
    strip.action_frame_start = 0
    strip.action_frame_end = NF_LOOP
    ad.action = None
    return coll


def place_keep_flags(scn, coll):
    """Preview: NeedleFlag instances where the Unity scene builder puts them."""
    for (ux, uy, uz), yaw in KEEP_FLAG_SPOTS:
        place(scn, coll, U(ux, uy, uz), rot_z=-yaw)


def build_keep(M, coll, parent):
    """Square castle at the end of the road: 4 round corner towers with blue cone roofs, crenellated curtain walls,
    a gatehouse in the wall facing the road (Unity -x) with its doors swung open into a tunnel with steps up to the raised
    courtyard, and a square main keep with a hip roof. The two gate towers and the main keep carry NeedleFlag.glb
    instances (KEEP_FLAG_SPOTS). Local frame: a = Unity +x (away from the road), b = Unity +z, h = up."""
    keep_materials(M)
    cx, cz = KEEP_C
    HA, HB = KEEP_HA, KEEP_HB
    K = T(*U(cx, 0, cz)) @ R("Z", 180)
    mb = Parts()
    st, SM = mb["stone"], M["stone"]

    def W(a, b, h):
        return K @ T(a, b, h)

    def line(a0, b0, a1, b1, out):
        """Frame along a line (local x along it, y across, z up); so = side (+-1 in y) the outward normal is on."""
        ang = math.atan2(b1 - b0, a1 - a0)
        Mw = W((a0 + a1) / 2, (b0 + b1) / 2, 0) @ R("Z", math.degrees(ang))
        so = 1 if -math.sin(ang) * out[0] + math.cos(ang) * out[1] > 0 else -1
        return Mw, math.hypot(a1 - a0, b1 - b0), so

    def battlement(Mw, L, z, y, e0=0.0, e1=0.0, step=0.42):
        """Low parapet + merlons along local x (length L, centred), standing on z at local y."""
        st.add(box(L, 0.16, 0.12, bevel=0.015), SM, Mw @ T(0, y, z + 0.06), uvs=0.8)
        span = L - e0 - e1
        n = max(1, int(round(span / step)))
        for k in range(n):
            st.add(box(0.22, 0.17, 0.24, bevel=0.025), SM, Mw @ T(-L / 2 + e0 + (k + 0.5) * span / n, y, z + 0.24), uvs=0.8)

    # curtain walls between the tower centres
    WH0, WH1, WT = -0.5, 2.0, 0.45      # bottom, walkway height, thickness

    def wall(a0, b0, a1, b1, out, e0=0.62, e1=0.62):
        Mw, L, so = line(a0, b0, a1, b1, out)
        st.add(box(L, WT, WH1 - WH0, bevel=0.03), SM, Mw @ T(0, 0, (WH0 + WH1) / 2), uvs=0.8)
        st.add(box(L, WT + 0.08, 0.1, bevel=0.025), SM, Mw @ T(0, 0, WH1 - 0.22), uvs=0.8)
        battlement(Mw, L, WH1, so * (WT / 2 - 0.08), e0, e1)

    GW, GD0, GD1, GH = 0.9, -2.05, -0.8, 3.05    # gatehouse half width, front / back (a), height
    GR, GS = 0.62, 1.45                          # gate opening half width (= arch radius), arch spring height
    for sb in (-1, 1):
        wall(-HA, sb * HB, HA, sb * HB, (0, sb))
        wall(-HA, sb * HB, -HA, sb * GW, (-1, 0), e1=0.06)
    wall(HA, -HB, HA, HB, (1, 0))

    # raised courtyard (hides the terrain, which rises towards the back)
    FL = 0.72
    st.add(box(HA - GD1, 2 * HB, FL + 0.3), M["tile"], W((HA + GD1) / 2, 0, (FL - 0.3) / 2), uvs=1.4)   # paved
    for sb in (-1, 1):
        st.add(box(GD1 + HA, HB - GW, FL + 0.3), M["tile"], W((GD1 - HA) / 2, sb * (HB + GW) / 2, (FL - 0.3) / 2), uvs=1.4)

    # gatehouse: one extruded outline with the arched tunnel cut out
    arch = [(GR * math.cos(math.radians(t)), GS + GR * math.sin(math.radians(t))) for t in range(180, -1, -15)]
    outline = [(-GW, -0.4), (-GR, -0.4)] + arch + [(GR, -0.4), (GW, -0.4), (GW, GH), (-GW, GH)]
    st.add(prism(outline, GD1 - GD0), SM, W((GD0 + GD1) / 2, 0, 0) @ R("Z", 90), uvs=0.8)
    st.add(box(GD1 - GD0 + 0.08, 2 * GW + 0.08, 0.1, bevel=0.025), SM, W((GD0 + GD1) / 2, 0, GH - 0.25), uvs=0.8)
    for a0, b0, a1, b1, out in ((GD0, -GW, GD0, GW, (-1, 0)), (GD1, GW, GD1, -GW, (1, 0)),
                                (GD1, -GW, GD0, -GW, (0, -1)), (GD0, GW, GD1, GW, (0, 1))):
        Mw, L, so = line(a0, b0, a1, b1, out)
        battlement(Mw, L, GH, -so * 0.08, 0.06, 0.06)
    # arch stones around the opening (front face)
    Mf = W(GD0, 0, 0) @ R("Z", 90)          # x = b, +y = out of the face, z = up
    for k in range(9):
        t = 180.0 * k / 8
        rr = GR + 0.11
        sz = 0.26 if k == 4 else 0.22
        st.add(box(0.17, 0.1, sz, bevel=0.015), SM,
               Mf @ T(rr * math.cos(math.radians(t)), 0.03, GS + rr * math.sin(math.radians(t))) @ R("Y", 90 - t), uvs=0.8)
    for sb in (-1, 1):
        st.add(box(0.12, 0.1, GS + 0.4, bevel=0.015), SM, Mf @ T(sb * (GR + 0.06), 0.03, (GS - 0.4) / 2), uvs=0.8)
    # open tunnel: steps at its back lead up onto the raised courtyard (FL), which shows through the gate
    for k in range(3):
        st.add(box(0.15 * (3 - k), 2 * GR + 0.04, FL * (k + 1) / 4), SM, W(GD1 - 0.075 * (3 - k), 0, FL * (k + 1) / 8), uvs=0.8)
    # open doors, swung into the tunnel (hinged at the front, slightly ajar)
    dr = GR - 0.02
    leaf = [(0, 0), (dr, 0)] + [(x, GS + math.sqrt(max(0.0, dr * dr - (dr - x) ** 2)))
                                for x in [dr * (1 - k / 8) for k in range(9)]]
    for sb in (-1, 1):
        Md = W(GD0 + 0.14, sb * (GR - 0.05), 0) @ R("Z", -sb * 5)
        mb["wood"].add(prism(leaf, 0.07), M["planks"], Md, uvs=1.5)
        for hz in (0.35, 1.25):
            mb["iron"].add(box(dr - 0.06, 0.09, 0.07), M["iron"], Md @ T(dr / 2, 0, hz))
        mb["iron"].add(torus(0.05, 0.012, seg=12, rseg=4), M["iron"], Md @ T(dr - 0.12, 0, 0.95) @ R("X", 90))
    # torches beside the gate
    for sb in (-1, 1):
        Mt = W(GD0, sb * (GW + GR) / 2, 1.6)
        mb["iron"].add(box(0.18, 0.05, 0.05), M["iron"], Mt @ T(-0.09, 0, 0))
        mb["iron"].add(cyl(0.055, 0.035, -0.1, 0.02, seg=8), M["iron"], Mt @ T(-0.17, 0, 0.06))
        mb["fire"].add(ico(0.06, 1, squash=(1, 1, 1.7)), M["fire"], Mt @ T(-0.17, 0, 0.17))
        mb["fire"].add(ico(0.035, 1, squash=(1, 1, 1.5)), M["fire_core"], Mt @ T(-0.18, 0, 0.14))

    # round corner towers with flared blue cone roofs
    TR0, TR1, TTOP = 0.62, 0.56, 2.85
    for sa in (-1, 1):
        for sb in (-1, 1):
            Mt = W(sa * HA, sb * HB, 0)
            keep_cone(st, SM, Mt, 0.7, 0.64, -0.6, 0.3)                  # battered foot
            keep_cone(st, SM, Mt, TR0, TR1, -0.6, TTOP)
            keep_cone(st, SM, Mt, TR1, 0.68, TTOP - 0.22, TTOP)          # corbel flare
            keep_cone(st, SM, Mt, 0.68, 0.68, TTOP, TTOP + 0.14)
            keep_cone(mb["roof"], M["roof_blue"], Mt, 0.88, 0.6, TTOP + 0.08, TTOP + 0.4, uvs=1.2)
            keep_cone(mb["roof"], M["roof_blue"], Mt, 0.6, 0.0, TTOP + 0.4, KEEP_TOWER_APEX, uvs=1.2)
            if sa > 0:   # the gate towers (sa < 0) carry NeedleFlags
                mb["gold"].add(cyl(0.035, 0.0, KEEP_TOWER_APEX - 0.1, KEEP_TOWER_APEX + 0.35, seg=6), M["gold"], Mt)
                mb["gold"].add(ico(0.05, 1), M["gold"], Mt @ T(0, 0, KEEP_TOWER_APEX + 0.05), uv=None)
            out = math.degrees(math.atan2(sb, sa))
            for da, hh in ((-40, 1.1), (40, 1.1), (0, 1.9)):
                rr = TR0 + (TR1 - TR0) * (hh + 0.6) / (TTOP + 0.6)
                mb["dark"].add(box(0.1, 0.09, 0.3), M["keep_dark"], Mt @ R("Z", out + da) @ T(rr - 0.02, 0, hh))
                st.add(box(0.06, 0.2, 0.05, bevel=0.01), SM, Mt @ R("Z", out + da) @ T(rr, 0, hh - 0.17), uvs=0.8)

    # main keep with a hip roof that matches its footprint
    ka, kb_, kh, kapex = KEEP_MAIN
    Mk = W(ka, kb_, 0)
    top = 3.85
    st.add(box(2 * kh + 0.16, 2 * kh + 0.16, 0.4, bevel=0.04), SM, Mk @ T(0, 0, FL + 0.1), uvs=0.8)
    st.add(box(2 * kh, 2 * kh, top - FL + 0.2, bevel=0.04), SM, Mk @ T(0, 0, (FL - 0.2 + top) / 2), uvs=0.8)
    st.add(box(2 * kh + 0.1, 2 * kh + 0.1, 0.12, bevel=0.03), SM, Mk @ T(0, 0, 2.3), uvs=0.8)
    st.add(box(2 * kh + 0.14, 2 * kh + 0.14, 0.16, bevel=0.03), SM, Mk @ T(0, 0, top - 0.08), uvs=0.8)
    mb["roof"].add(keep_frustum(kh + 0.26, kh + 0.05, top - 0.02, top + 0.16), M["roof_blue"], Mk, uvs=1.2)
    mb["roof"].add(keep_frustum(kh + 0.05, 0.0, top + 0.16, kapex, cap=False), M["roof_blue"], Mk, uvs=1.2)
    win = [(-0.08, 0), (0.08, 0)] + [(0.08 * math.cos(math.radians(t)), 0.2 + 0.08 * math.sin(math.radians(t)))
                                     for t in range(0, 181, 30)]
    door = [(-0.2, 0), (0.2, 0)] + [(0.2 * math.cos(math.radians(t)), 0.45 + 0.2 * math.sin(math.radians(t)))
                                    for t in range(0, 181, 20)]
    for face in range(4):
        Mface = Mk @ R("Z", 90 * face) @ T(kh, 0, 0) @ R("Z", 90)    # x along the face, +y = into the keep
        for y_, hz in ((-0.27, 2.75), (0.27, 2.75), (0.0, 1.55)):
            if face == 2 and hz < 2:
                continue
            mb["glow"].add(prism(win, 0.06), M["keep_window"], Mface @ T(y_, 0, hz))
            st.add(box(0.24, 0.1, 0.05, bevel=0.01), SM, Mface @ T(y_, -0.03, hz - 0.03), uvs=0.8)
        if face == 2:   # door towards the gate
            mb["wood"].add(prism(door, 0.06), M["planks"], Mface @ T(0, 0, FL + 0.3), uvs=1.5)

    names = {"stone": "KeepStone", "roof": "KeepRoof", "wood": "KeepWood", "iron": "KeepIron", "gold": "KeepGold",
             "dark": "KeepShadow", "glow": "KeepWindows", "fire": "KeepTorches"}
    root = empty("Keep", coll, parent)
    build_parts(mb, names, coll, root, angle=50)
    return root


def build_map(M):
    coll = new_coll("Map")
    root = empty("Map", coll)
    build_terrain(M, coll, root)
    build_portal(M, coll, root)
    build_keep(M, coll, root)

    rng = random.Random(7)
    deco = Parts()
    x0, x1, z0, z1 = PLATEAU
    portal = PATH_PTS[0]
    keep = PATH_PTS[-1]

    def free(x, z, margin):
        if not (x0 + 0.6 < x < x1 - 0.6 and z0 + 0.6 < z < z1 - 0.6):
            return False
        if FLAT[0] - 0.2 < x < FLAT[1] + 0.2 and FLAT[2] - 0.2 < z < FLAT[3] + 0.2:
            return False
        if dist_to_path(x, z) < margin:
            return False
        if math.hypot(x - portal[0], z - portal[1]) < 2.2 or abs(x - keep[0] - 1.0) < 2.4 and abs(z - keep[1]) < 3.4:
            return False
        return True

    placed = []

    def scatter(count, fn, margin, spacing, zmin=-99.0, tries=4000):
        n = 0
        for _ in range(tries):
            if n >= count:
                break
            x = rng.uniform(x0, x1)
            z = rng.uniform(max(z0, zmin), z1)
            if not free(x, z, margin):
                continue
            if any(math.hypot(x - px, z - pz) < spacing + ps for px, pz, ps in placed):
                continue
            s = fn(x, z)
            placed.append((x, z, s))
            n += 1

    seed = [0]

    def nseed():
        seed[0] += 1
        return seed[0]

    # trees only behind and beside the build area (not in front of the camera)
    scatter(26, lambda x, z: (tree_pine(deco, M, x, z, s := rng.uniform(0.8, 1.25), nseed()), s * 0.6)[1], 1.6, 0.6, zmin=-5.0)
    scatter(14, lambda x, z: (tree_round(deco, M, x, z, s := rng.uniform(0.8, 1.15), nseed()), s * 0.7)[1], 1.6, 0.7, zmin=-5.0)
    scatter(18, lambda x, z: (rock(deco, M, x, z, s := rng.uniform(0.35, 0.9), nseed()), s * 0.4)[1], 1.0, 0.3)
    scatter(18, lambda x, z: (bush(deco, M, x, z, s := rng.uniform(0.7, 1.2), nseed()), s * 0.3)[1], 0.9, 0.3)
    scatter(12, lambda x, z: (mushroom(deco, M, x, z, s := rng.uniform(0.8, 1.4)), 0.1)[1], 0.8, 0.1)
    # a few rocks marking the road bends inside the build area edge
    names = {"bark": "TreeTrunks", "pine": "Pines", "leaves": "Leaves", "rock": "Rocks", "flowers": "Mushrooms"}
    dg = empty("Decoration", coll, root)
    build_parts(deco, names, coll, dg)
    return coll


# ------------------------------------------------------------------------------------------
# Grid helpers: tile, highlight, range ring
# ------------------------------------------------------------------------------------------
def build_tile(M):
    coll = new_coll("Tile")
    mb = MB()
    s = CELL * 0.92
    half = s / 2

    def uvf(co):
        return (co.x / s + 0.5, co.y / s + 0.5)

    mb.add(box(s, s, TILE_TOP - 0.01, bevel=0.025, seg=2), M["tile"], T(0, 0, (TILE_TOP - 0.01) / 2 + 0.005), uv=uvf)
    mb.build("Tile", coll, angle=50)
    return coll


def build_highlight(M):
    coll = new_coll("TileHighlight")
    root = empty("TileHighlight", coll)
    s = CELL * 0.96
    for name, fill, edge in (("HighlightOk", "hl_ok_fill", "hl_ok"), ("HighlightBad", "hl_bad_fill", "hl_bad")):
        mb = MB()
        mb.add(quad_xy(s - 0.1, s - 0.1), M[fill], T(0, 0, TILE_TOP + 0.012))
        mb.add(frame_xy(s, s, 0.07), M[edge], T(0, 0, TILE_TOP + 0.015))
        mb.build(name, coll, parent=root)
    coll2 = new_coll("RangeRing")
    mb = MB()
    mb.add(torus(1.0, 0.025, seg=48, rseg=4), M["range"], S(1, 1, 0.4))
    mb.add(disc_xy(0.99, 48), M["range_fill"])
    mb.build("RangeRing", coll2)
    return coll, coll2


# ------------------------------------------------------------------------------------------
# Towers. Each builder adds into Parts keys: base, top, level2, level3 (+ extra keys for Flame)
# M_top = transform of the top pivot (identity for the real tower, where the object sits at the pivot)
# ------------------------------------------------------------------------------------------
ARROW_TOP_Z = 1.78
CANNON_TOP_Z = 1.12
CANNON_TILT = 82.0


def chamfered_frustum(w0, c0, w1, c1, z0, z1):
    """Square frustum with chamfered corners (an irregular octagon): half width w and corner (diagonal) distance c
    at the bottom (0) and the top (1)."""
    def ring(w, c):
        d = c * math.sqrt(2) - w   # where the chamfer meets the side
        q = [(w, -d), (w, d), (d, w), (-d, w), (-w, d), (-w, -d), (-d, -w), (d, -w)]
        return q

    def f(bm):
        b = [bm.verts.new((x, y, z0)) for x, y in ring(w0, c0)]
        t = [bm.verts.new((x, y, z1)) for x, y in ring(w1, c1)]
        bm.faces.new(t)
        bm.faces.new(list(reversed(b)))
        for i in range(8):
            j = (i + 1) % 8
            bm.faces.new((b[i], b[j], t[j], t[i]))
    return f


ARROW_SOCKET_Z = 0.3


def arrow_tower(P, M, Mb=Matrix(), Mt=Matrix()):
    b = P["base"]
    # stone socket: square with chamfered corners under the corner legs (leg feet at +-0.42 diagonal, r 0.075),
    # inside the tile (half 0.69) and the highlight frame (inner edge 0.65) of an axis-aligned tower
    b.add(chamfered_frustum(0.64, 0.78, 0.6, 0.73, 0.0, ARROW_SOCKET_Z), M["stone"], Mb, uvs=1.2)
    corners = [(sx, sy) for sx in (-1, 1) for sy in (-1, 1)]
    for sx, sy in corners:
        b.add(log((sx * 0.42, sy * 0.42, 0.2), (sx * 0.33, sy * 0.33, 2.35), 0.075, 0.06), M["wood"], Mb)
    for k, (a, c) in enumerate(((corners[0], corners[1]), (corners[1], corners[3]), (corners[3], corners[2]), (corners[2], corners[0]))):
        (ax, ay), (cx, cy) = a, c
        b.add(log((ax * 0.4, ay * 0.4, 0.45), (cx * 0.36, cy * 0.36, 1.55), 0.035), M["wood"], Mb)
        b.add(log((cx * 0.4, cy * 0.4, 0.45), (ax * 0.36, ay * 0.36, 1.55), 0.035), M["wood"], Mb)
        b.add(log((ax * 0.36, ay * 0.36, 1.98), (cx * 0.36, cy * 0.36, 1.98), 0.03), M["wood"], Mb)
    b.add(box(0.98, 0.98, 0.09, bevel=0.015), M["planks"], Mb @ T(0, 0, 1.68))
    # pyramid roof
    b.add(cyl(0.78, 0.0, 2.32, 2.95, seg=4), M["roof_red"], Mb @ R("Z", 45), uv="cyl", uvs=1.5)
    # crossbow on the yaw pivot (front = -Y)
    t = P["top"]
    t.add(cyl(0.09, 0.07, -0.12, 0.12, seg=8), M["wood"], Mt)
    t.add(box(0.1, 0.7, 0.09, bevel=0.015), M["wood"], Mt @ T(0, -0.1, 0.16))
    limb = [(-0.38, -0.32, 0.18), (-0.2, -0.43, 0.17), (0, -0.46, 0.16), (0.2, -0.43, 0.17), (0.38, -0.32, 0.18)]
    t.add(sweep(limb, [0.02, 0.03, 0.035, 0.03, 0.02], seg=6), M["iron"], Mt)
    t.add(log((-0.38, -0.32, 0.18), (0, 0.12, 0.17), 0.006, seg=4), M["string"], Mt)
    t.add(log((0.38, -0.32, 0.18), (0, 0.12, 0.17), 0.006, seg=4), M["string"], Mt)
    t.add(log((0, 0.1, 0.22), (0, -0.52, 0.22), 0.018, seg=5), M["wood"], Mt)
    t.add(cyl(0.035, 0.0, 0.0, 0.08, seg=5), M["iron"], Mt @ T(0, -0.52, 0.22) @ R("X", 90))
    # level markers
    l2 = P["level2"]
    for sx in (-1, 1):
        l2.add(log((sx * 0.33, -0.33, 2.3), (sx * 0.33, -0.33, 2.75), 0.02), M["wood"], Mb)
        l2.add(prism([(0, 0), (0.0, -0.22), (0.38, -0.11)], 0.015), M["cloth_red"], Mb @ T(sx * 0.33, -0.33, 2.75) @ R("Z", 90 + sx * 30))
    l3 = P["level3"]
    l3.add(cyl(0.05, 0.0, 2.9, 3.4, seg=6), M["gold"], Mb)
    l3.add(ico(0.07, 1), M["gold"], Mb @ T(0, 0, 3.05))
    for sx, sy in corners:
        l3.add(box(0.18, 0.18, 0.1, bevel=0.02), M["gold"], Mb @ T(sx * 0.415, sy * 0.415, ARROW_SOCKET_Z + 0.05))   # leg shoes
    l3.add(box(0.55, 0.05, 0.35, bevel=0.02), M["cloth_blue"], Mb @ T(0, -0.5, 1.4))
    l3.add(cyl(0.08, 0.08, -0.01, 0.01, seg=10), M["gold"], Mb @ T(0, -0.53, 1.42) @ R("X", 90))


def cannon_tower(P, M, Mb=Matrix(), Mt=Matrix()):
    b = P["base"]
    b.add(cyl(0.62, 0.55, 0.0, 1.0, seg=12), M["stone"], Mb, uv="cyl")
    b.add(cyl(0.64, 0.64, 1.0, 1.12, seg=12), M["stone"], Mb, uv="cyl")
    for k in range(8):
        a = 2 * math.pi * (k + 0.5) / 8
        b.add(box(0.2, 0.16, 0.22, bevel=0.02), M["stone"], Mb @ T(0.56 * math.cos(a), 0.56 * math.sin(a), 1.23) @ R("Z", math.degrees(a)))
    b.add(box(0.3, 0.06, 0.5, bevel=0.02), M["planks"], Mb @ T(0, -0.58, 0.25))
    t = P["top"]
    t.add(box(0.34, 0.5, 0.16, bevel=0.02), M["wood"], Mt @ T(0, 0.02, 0.1))
    for sx in (-1, 1):
        t.add(cyl(0.12, 0.12, -0.03, 0.03, seg=10), M["wood"], Mt @ T(sx * 0.2, -0.08, 0.12) @ R("Y", 90))
        t.add(cyl(0.04, 0.04, -0.04, 0.04, seg=6), M["iron"], Mt @ T(sx * 0.2, -0.08, 0.12) @ R("Y", 90))
    Mbar = Mt @ T(0, 0.12, 0.27) @ R("X", CANNON_TILT)   # barrel along -Y, tilted up a bit
    t.add(cyl(0.12, 0.09, 0.0, 0.62, seg=10), M["bronze"], Mbar, uv="cyl")
    t.add(cyl(0.115, 0.115, 0.6, 0.7, seg=10), M["bronze"], Mbar, uv="cyl")
    t.add(ico(0.12, 1), M["bronze"], Mt @ T(0, 0.14, 0.27))
    l2 = P["level2"]
    for z in (0.3, 0.72):
        l2.add(cyl(0.6 - z * 0.06, 0.6 - z * 0.06 - 0.005, z, z + 0.07, seg=12), M["iron"], Mb @ S(1.02, 1.02, 1), uv="cyl")
    l2.add(log((0.0, 0.5, 1.1), (0.0, 0.5, 1.95), 0.02), M["wood"], Mb)
    l2.add(prism([(0, 0), (0.45, -0.1), (0, -0.26)], 0.015), M["cloth_red"], Mb @ T(0, 0.5, 1.93) @ R("Z", 180))
    l3 = P["level3"]
    l3.add(cyl(0.66, 0.66, 1.08, 1.15, seg=12), M["gold"], Mb)
    for k in range(8):
        a = 2 * math.pi * (k + 0.5) / 8
        l3.add(cyl(0.05, 0.0, 1.34, 1.5, seg=5), M["gold"], Mb @ T(0.56 * math.cos(a), 0.56 * math.sin(a), 0))
    l3.add(cyl(0.125, 0.125, 0.25, 0.32, seg=10), M["gold"], Mbar)
    l3.add(cyl(0.12, 0.12, 0.66, 0.72, seg=10), M["gold"], Mbar)


def flame_tower(P, M, Mb=Matrix(), burst=True):
    b = P["base"]
    b.add(cyl(0.62, 0.58, 0.0, 0.22, seg=6), M["stone_dark"], Mb, uv="cyl")
    b.add(cyl(0.36, 0.28, 0.22, 1.2, seg=6), M["stone_dark"], Mb, uv="cyl")
    b.add(cyl(0.22, 0.46, 1.2, 1.45, seg=8), M["iron"], Mb, uv="cyl")
    b.add(cyl(0.48, 0.48, 1.45, 1.5, seg=8), M["bronze"], Mb, uv="cyl")
    for k in range(6):
        a = 2 * math.pi * (k + 0.5) / 6
        r = 0.32 * math.cos(math.pi / 6)
        b.add(box(0.03, 0.08, 0.5), M["fire_rune"], Mb @ T(r * math.cos(a), r * math.sin(a), 0.6) @ R("Z", math.degrees(a)))
    c = P["core"]
    rng = random.Random(3)
    for k in range(7):
        a = 2 * math.pi * k / 7
        h = 0.35 + rng.random() * 0.25
        c.add(cyl(0.1, 0.0, 0.0, h, seg=5), M["fire"], Mb @ T(0.18 * math.cos(a), 0.18 * math.sin(a), 1.42) @ R("Z", k * 20))
    c.add(cyl(0.16, 0.0, 0.0, 0.7, seg=6), M["fire_core"], Mb @ T(0, 0, 1.42))
    if burst:
        f = P["burst"]
        for k in range(28):
            a = 2 * math.pi * k / 28
            h = 0.35 + 0.2 * ((k * 7) % 3) / 2
            f.add(prism([(-0.1, 0), (0.1, 0), (0.02, h), (0.0, h * 0.6)], 0.02), M["fire"] if k % 2 else M["fire_core"],
                  T(math.cos(a), math.sin(a), 0.03) @ R("Z", math.degrees(a) + 90))
        f.add(torus(1.0, 0.05, seg=40, rseg=4), M["fire"], T(0, 0, 0.04) @ S(1, 1, 0.5))
    l2 = P["level2"]
    l2.add(torus(0.4, 0.04, seg=16, rseg=4), M["fire_rune"], Mb @ T(0, 0, 0.9))
    l2.add(torus(0.4, 0.04, seg=16, rseg=4), M["fire_rune"], Mb @ T(0, 0, 0.35))
    l3 = P["level3"]
    for k in range(4):
        a = math.pi / 4 + k * math.pi / 2
        ca, sa = math.cos(a), math.sin(a)
        pts = [(ca * 0.44, sa * 0.44, 1.45), (ca * 0.6, sa * 0.6, 1.6), (ca * 0.62, sa * 0.62, 1.85), (ca * 0.5, sa * 0.5, 2.0)]
        l3.add(sweep(pts, [0.06, 0.05, 0.035, 0.01], seg=6), M["gold"], Mb)
    l3.add(cyl(0.5, 0.5, 1.5, 1.55, seg=8), M["gold"], Mb)


def build_towers(M):
    colls = {}
    # Arrow
    coll = new_coll("ArrowTower")
    root = empty("ArrowTower", coll)
    P = Parts()
    arrow_tower(P, M)
    o = build_parts(P, {"base": "Base", "level2": "Level2", "level3": "Level3"}, coll, root)
    top = empty("Top", coll, root, loc=(0, 0, ARROW_TOP_Z))
    P["top"].build("Crossbow", coll, parent=top)
    empty("Muzzle", coll, top, loc=(0, -0.55, 0.22), size=0.05)
    colls["ArrowTower"] = coll
    # Cannon
    coll = new_coll("CannonTower")
    root = empty("CannonTower", coll)
    P = Parts()
    cannon_tower(P, M)
    build_parts(P, {"base": "Base", "level2": "Level2", "level3": "Level3"}, coll, root)
    top = empty("Top", coll, root, loc=(0, 0, CANNON_TOP_Z))
    P["top"].build("Cannon", coll, parent=top)
    # barrel mouth: pivot (0, 0.12, 0.27) + 0.72 along the rotated barrel axis (R_x maps +Z to (0, -sin, cos))
    a = math.radians(CANNON_TILT)
    empty("Muzzle", coll, top, loc=(0, 0.12 - 0.72 * math.sin(a), 0.27 + 0.72 * math.cos(a)), size=0.05)
    colls["CannonTower"] = coll
    # Flame
    coll = new_coll("FlameTower")
    root = empty("FlameTower", coll)
    P = Parts()
    flame_tower(P, M)
    build_parts(P, {"base": "Base", "level2": "Level2", "level3": "Level3"}, coll, root)
    core_pivot = empty("FlameCore", coll, root, loc=(0, 0, 1.42))
    mb = P["core"]
    bmesh.ops.translate(mb.bm, vec=(0, 0, -1.42), verts=mb.bm.verts)
    mb.build("FlameCoreMesh", coll, parent=core_pivot)
    P["burst"].build("FlameBurst", coll, parent=root)
    colls["FlameTower"] = coll
    return colls


# ------------------------------------------------------------------------------------------
# Projectiles + HP bar
# ------------------------------------------------------------------------------------------
def build_projectiles(M):
    coll = new_coll("Projectiles")
    # arrow: tip at the origin pointing Unity +Z (= Blender -Y)
    mb = MB()
    mb.add(log((0, 0.08, 0), (0, 0.75, 0), 0.014, seg=5), M["wood"])
    mb.add(cyl(0.035, 0.0, 0.0, 0.1, seg=5), M["iron"], T(0, 0.1, 0) @ R("X", 90))
    for k in range(3):
        mb.add(prism([(0, 0), (0.06, 0.03), (0.06, 0.16), (0, 0.18)], 0.004), M["feather"],
               T(0, 0.56, 0) @ R("Y", k * 120) @ R("X", -90))
    mb.build("ArrowProj", coll)
    mb = MB()
    mb.add(ico(0.14, 2), M["iron"])
    mb.build("Cannonball", coll)
    root = empty("Explosion", coll)
    mb = MB()
    rng = random.Random(11)
    for k in range(9):
        d = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-0.2, 1))).normalized() * rng.uniform(0.15, 0.45)
        mb.add(ico(rng.uniform(0.22, 0.38), 1, displace=0.2, seed=k), M["fire"] if k % 3 else M["fire_core"], T(*d))
    for k in range(5):
        d = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.3, 1))).normalized() * 0.5
        mb.add(ico(0.25, 1, displace=0.2, seed=20 + k), M["smoke"], T(d.x, d.y, d.z + 0.1))
    mb.build("ExplosionMesh", coll, parent=root)
    return coll


# ------------------------------------------------------------------------------------------
# Enemies (separate glbs): <Name>/Model/Rig/{Body,LegL,LegR,ArmL,ArmR}; front = -Y
# ------------------------------------------------------------------------------------------
def anim_object(obj, track_name, channels, length):
    """channels: list of (data_path, index, [(frame, value)]). One action with all channels -> NLA track."""
    obj.animation_data_create()
    act = bpy.data.actions.new(f"{obj.name}_{track_name}")
    obj.animation_data.action = act
    base = {"rotation_euler": tuple(obj.rotation_euler), "location": tuple(obj.location), "scale": (0, 0, 0)}
    for data_path, index, keys in channels:
        for frame, value in keys:
            getattr(obj, data_path)[index] = (1.0 if data_path == "scale" else base[data_path][index]) + value
            obj.keyframe_insert(data_path=data_path, index=index, frame=frame)
        getattr(obj, data_path)[index] = 1.0 if data_path == "scale" else base[data_path][index]
    try:
        fcurves = act.fcurves
    except AttributeError:
        fcurves = [fc for layer in act.layers for strip in layer.strips for cb in strip.channelbags for fc in cb.fcurves]
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
    track = obj.animation_data.nla_tracks.new()
    track.name = track_name
    strip = track.strips.new(track_name, 0, act)
    strip.action_frame_start = 0
    strip.action_frame_end = length
    obj.animation_data.action = None


def swing(amp, length, phase=0.0):
    """Sine-like loop sampled at 4 key points (+ closing key)."""
    q = length / 4
    vals = [0, amp, 0, -amp, 0]
    k = int(round(phase * 4)) % 4
    vals = vals[k:4] + vals[0:k]
    vals.append(vals[0])
    return [(i * q, math.radians(v) if isinstance(v, (int, float)) else v) for i, v in enumerate(vals)]


HP_HEIGHT = {"Runner": 1.32, "Tank": 2.05, "Cactus": 1.27}
SHARED_MESHES = {}   # key -> mesh data used by several objects (exported once)


def linked_object(name, me, coll, parent, location=(0, 0, 0)):
    """A new object that shares the mesh data me (the glb stores the mesh once)."""
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    ob.parent = parent
    ob.location = location
    return ob


def shared_object(key, name, coll, parent, build, location=(0, 0, 0)):
    """Object name with the mesh of this key: built by build() -> MB the first time, shared afterwards."""
    if key in SHARED_MESHES:
        return linked_object(name, SHARED_MESHES[key], coll, parent, location)
    ob = build().build(name, coll, parent=parent, location=location)
    ob.data.name = key
    SHARED_MESHES[key] = ob.data
    return ob


def unit_skeleton(name, M):
    """<name> (root) / <name>Turn (yaw pivot) / <name>Rig (animated) + <name>HpBar. The HP bar as a second root child
    keeps UnityGLTF's importer from collapsing the root into the (animated) rig."""
    coll = new_coll(name)
    root = empty(name, coll)
    turn = empty(name + "Turn", coll, root)
    rig = empty(name + "Rig", coll, turn)
    hp = empty(name + "HpBar", coll, root, loc=(0, 0, HP_HEIGHT[name]))

    def back():
        mb = MB()
        mb.add(box(0.74, 0.03, 0.11, bevel=0.01), M["hp_back"])
        return mb

    def fill():
        mb = MB()
        mb.add(box(0.68, 0.05, 0.07), M["hp_fill"], T(-0.34, 0, 0))
        return mb
    # the same two meshes for every enemy type
    shared_object("HpBack", name + "HpBack", coll, hp, back)
    pivot = empty(name + "HpFillPivot", coll, hp, loc=(0.34, 0, 0))   # Unity x = -0.34 (left end)
    shared_object("HpFill", name + "HpFill", coll, pivot, fill)
    return coll, rig


# burning status, root-space heights: (flame base, ring radius, flame tip height, head top). The tips (also at the
# flicker's tallest key, +15 %) stay below the HP bar (HP_HEIGHT - 0.055).
BURN_FIRE = {"Runner": (0.3, 0.27, 1.13, 0.95), "Tank": (0.62, 0.5, 1.8, 1.6), "Cactus": (0.12, 0.34, 1.06, 0.82)}


def burn_fire(name, M, length):
    """<name>Fire: one light mesh (shown by the graph while the enemy burns). Tall orange tongues behind and beside the
    body lick up over the head and shoulders, short ones and yellow cores burn in front, plus a crown flame on the
    head, so the fire reads from the top-down game camera even on the small enemies. The fire does not turn with
    the enemy: Blender +Y always faces the game camera. It flickers in the <name>Walk loop (scale keys), so the walk
    animation that already plays animates it for free."""
    zb, r, top, head = BURN_FIRE[name]
    root = bpy.data.objects[name]
    coll = root.users_collection[0]
    rng = random.Random(len(name) * 7)
    mb = MB()
    H = top - zb   # flame height above the fire's origin (= zb)

    def tongue(x, y, z0, z1, w, mat, lean=0.25, seg=4, rings=((0.0, 0.7), (0.28, 1.0), (0.6, 0.55))):
        """Low-poly flame from (x, y, z0) up to z1: horizontal rings (half width w across, 0.8 w deep) and an apex.
        The tip bends in towards the body axis by lean * radius and the middle bulges sideways (licking)."""
        o = Vector((x, y, 0.0))
        rad = o.length
        o = o.normalized() if rad > 1e-6 else Vector((0.0, -1.0, 0.0))
        tang = Vector((-o.y, o.x, 0.0))
        wig = rng.choice((-1, 1)) * rng.uniform(0.6, 1.0) * w
        hk = z1 - z0

        def centre(t):
            return (Vector((x, y, z0 + hk * t)) - o * (lean * max(rad, w) * t * t)
                    + tang * (wig * (math.sin(math.pi * t) - 0.6 * t)))

        def f(bm):
            vs = []
            for t, rr in rings:
                c = centre(t)
                vs.append([bm.verts.new(c + (tang * math.cos(2 * math.pi * i / seg) + o * (0.8 * math.sin(2 * math.pi * i / seg))) * w * rr)
                           for i in range(seg)])
            apex = bm.verts.new(centre(1.0))
            for a, b in zip(vs, vs[1:]):
                for i in range(seg):
                    j = (i + 1) % seg
                    bm.faces.new((a[i], a[j], b[j], b[i]))
            for i in range(seg):   # no bottom cap: it sits in the body and the double-sided emission hides the hole
                bm.faces.new((vs[-1][i], vs[-1][(i + 1) % seg], apex))
        mb.add(f, mat, uv=None)

    def at(deg, rf):
        a = math.radians(deg + rng.uniform(-8, 8))
        return r * rf * math.cos(a), r * rf * math.sin(a)

    def flame(x, y, z0, z1, w, core, lean=0.25):
        """Layered flame: red-orange outer tongue (a rim), a big golden middle and (if core) a yellow heart, each
        shifted out / towards the camera (+Y) so the layers read from the game view."""
        o = Vector((x, y, 0.0))
        o = o.normalized() if o.length > 1e-6 else Vector((0.0, 0.0, 0.0))
        tongue(x, y, z0, z1, w, M["burn_flame"], lean=lean, seg=5)
        d = o * (0.08 * r) + Vector((0, 0.1 * r, 0))
        tongue(x + d.x, y + d.y, z0 + 0.02 * H, z0 + (z1 - z0) * 0.86, w * 0.8, M["fire"], lean=lean)
        if core:
            d = o * (0.14 * r) + Vector((0, 0.18 * r, 0))
            tongue(x + d.x, y + d.y, z0 + 0.03 * H, z0 + (z1 - z0) * 0.55, w * 0.52, M["fire_core"], lean=lean,
                   rings=((0.0, 0.8), (0.4, 1.0)))

    # (angle (90 = camera side), radius, base, tip, width, yellow heart) in r / H / H / r
    for deg, rf, f0, f1, wf, core in ((245, 0.7, 0.3, 0.95, 0.44, False), (295, 0.7, 0.32, 1.0, 0.46, False),   # back
                                      (180, 1.0, 0.04, 0.8, 0.38, True), (0, 1.0, 0.04, 0.84, 0.38, True),     # sides
                                      (60, 1.0, 0.0, 0.6, 0.36, True), (120, 1.0, 0.0, 0.56, 0.36, True)):     # front
        flame(*at(deg, rf), H * f0, H * f1 * rng.uniform(0.95, 1.0), r * wf, core)
    hz = head - zb - 0.12 * H   # crown flame on the head
    flame(0.0, -0.02, hz, H * 0.97, r * 0.4, True, lean=0.0)
    fire = mb.build(name + "Fire", coll, parent=root, location=(0, 0, zb))
    # flicker: keys every ~4 frames, wobbling scale (taller = thinner), first key = last key
    steps = max(3, round(length / 4))
    zs = [0.0] + [rng.uniform(0.07, 0.15) * (1 if i % 2 else -1) for i in range(1, steps)] + [0.0]
    keys = [(length * i / steps, v) for i, v in enumerate(zs)]
    anim_object(fire, name + "Walk", [("scale", 2, keys),
                               ("scale", 0, [(f, -v * 0.5) for f, v in keys]),
                               ("scale", 1, [(f, -v * 0.4) for f, v in keys]),
                               ("rotation_euler", 2, swing(10, length))], length)
    return fire


def build_runner(M):
    coll, rig = unit_skeleton("Runner", M)
    N = "Runner"
    P = Parts()
    b = P["body"]
    # hunched torso, big head, long ears
    b.add(ico(0.2, 2, squash=(1.0, 0.85, 1.2)), M["leather"], T(0, 0.02, 0.5) @ R("X", -18))
    b.add(cyl(0.2, 0.17, 0.33, 0.45, seg=10), M["leather"], T(0, 0.02, 0))
    b.add(cyl(0.17, 0.17, 0.36, 0.41, seg=10), M["iron"], T(0, 0.02, 0) @ S(1.08, 1.08, 1))
    b.add(ico(0.17, 2, squash=(1.05, 0.95, 0.95)), M["skin_green"], T(0, -0.1, 0.78))
    b.add(cyl(0.05, 0.0, 0.0, 0.12, seg=6), M["skin_green"], T(0, -0.25, 0.76) @ R("X", 100))   # nose
    for s in (-1, 1):
        b.add(prism([(0, 0.04), (0, -0.05), (0.32, 0.05)], 0.03), M["skin_green"], T(s * 0.13, -0.08, 0.82) @ R("Z", 0 if s > 0 else 180) @ R("Y", -15))
        b.add(ico(0.035, 1), M["eye"], T(s * 0.065, -0.24, 0.82))
    b.add(prism([(-0.03, 0), (0.03, 0), (0.0, 0.16)], 0.12), M["leather"], T(0, -0.02, 0.92))   # mohawk tuft
    legs = {}
    p = P["LegL"]   # both legs (LegR shares the mesh)
    p.add(cyl(0.065, 0.05, -0.3, 0.0, seg=7), M["skin_green"], T(0, 0, 0))
    p.add(box(0.11, 0.18, 0.07, bevel=0.02), M["leather"], T(0, -0.04, -0.32))
    for side, s in (("LegL", -1), ("LegR", 1)):
        legs[side] = (s * 0.09, 0.0, 0.36)
    for side, s in (("ArmL", -1), ("ArmR", 1)):
        p = P[side]
        p.add(sweep([(0, 0, 0), (s * 0.05, -0.02, -0.18), (s * 0.03, -0.08, -0.32)], [0.05, 0.04, 0.035], seg=6), M["skin_green"])
        p.add(ico(0.05, 1), M["skin_green"], T(s * 0.03, -0.08, -0.34))
        legs[side] = (s * 0.21, 0.0, 0.62)
    P["ArmR"].add(log((0.03, -0.08, -0.34), (0.03, -0.38, -0.3), 0.018, seg=5), M["iron"])
    P["ArmR"].add(cyl(0.035, 0.0, 0.0, 0.08, seg=4), M["iron"], T(0.03, -0.38, -0.3) @ R("X", 90))
    objs = {}
    objs["Body"] = P["body"].build(N + "Body", coll, parent=rig)
    for k in ("LegL", "ArmL", "ArmR"):
        objs[k] = P[k].build(N + k, coll, parent=rig, location=legs[k])
    objs["LegR"] = linked_object(N + "LegR", objs["LegL"].data, coll, rig, legs["LegR"])
    L = 16   # 0.53 s loop
    anim_object(objs["LegL"], N + "Walk", [("rotation_euler", 0, swing(38, L))], L)
    anim_object(objs["LegR"], N + "Walk", [("rotation_euler", 0, swing(-38, L))], L)
    anim_object(objs["ArmL"], N + "Walk", [("rotation_euler", 0, swing(-30, L))], L)
    anim_object(objs["ArmR"], N + "Walk", [("rotation_euler", 0, swing(30, L))], L)
    q = L / 4
    anim_object(rig, N + "Walk", [("location", 2, [(0, 0.0), (q, 0.05), (2 * q, 0.0), (3 * q, 0.05), (L, 0.0)]),
                              ("rotation_euler", 1, swing(4, L))], L)
    burn_fire(N, M, L)
    return coll


def build_tank(M):
    coll, rig = unit_skeleton("Tank", M)
    N = "Tank"
    P = Parts()
    b = P["body"]
    b.add(ico(0.42, 2, squash=(1.05, 0.85, 1.0)), M["skin_grey"], T(0, 0.04, 1.0) @ R("X", -10))
    b.add(ico(0.34, 2, squash=(1.0, 0.9, 0.8)), M["skin_grey"], T(0, -0.04, 0.68))
    b.add(box(0.62, 0.12, 0.42, bevel=0.04, seg=2), M["iron"], T(0, -0.32, 0.98) @ R("X", -12))
    b.add(cyl(0.06, 0.06, -0.01, 0.01, seg=10), M["gold"], T(0, -0.39, 1.0) @ R("X", 78))
    b.add(cyl(0.4, 0.38, 0.52, 0.66, seg=12), M["leather"], T(0, -0.02, 0))
    b.add(box(0.3, 0.06, 0.35, bevel=0.02), M["leather"], T(0, -0.38, 0.42))
    b.add(ico(0.17, 2), M["skin_grey"], T(0, -0.22, 1.38))
    b.add(uvsphere(0.19, 12, 8, zmin=-0.02), M["iron"], T(0, -0.2, 1.42))
    for s in (-1, 1):
        b.add(sweep([(s * 0.15, -0.2, 1.5), (s * 0.3, -0.22, 1.6), (s * 0.36, -0.28, 1.78)], [0.05, 0.035, 0.008], seg=6), M["bone"])
        b.add(ico(0.03, 1), M["eye_red"], T(s * 0.06, -0.36, 1.38))
        b.add(uvsphere(0.2, 12, 8, zmin=-0.03), M["iron"], T(s * 0.43, 0.0, 1.22) @ R("Y", s * 30))
        for k in range(2):
            b.add(cyl(0.05, 0.0, 0.0, 0.16, seg=5), M["bone"], T(s * (0.47 + k * 0.08), 0.03 - k * 0.12, 1.36 - k * 0.04) @ R("Y", s * (20 + k * 20)))
    for k in range(3):
        b.add(cyl(0.04, 0.0, 0.0, 0.12, seg=5), M["bone"], T(0, 0.33, 1.15 - k * 0.15) @ R("X", -70))
    joints = {}
    p = P["LegL"]   # both legs (LegR shares the mesh)
    p.add(cyl(0.15, 0.12, -0.45, 0.0, seg=8), M["skin_grey"])
    p.add(uvsphere(0.11, 8, 6, zmin=0.0), M["iron"], T(0, -0.1, -0.25) @ R("X", 90))
    p.add(box(0.24, 0.32, 0.12, bevel=0.03), M["leather"], T(0, -0.06, -0.5))
    for side, s in (("LegL", -1), ("LegR", 1)):
        joints[side] = (s * 0.2, 0.0, 0.56)
    for side, s in (("ArmL", -1), ("ArmR", 1)):
        p = P[side]
        p.add(sweep([(0, 0, 0), (s * 0.08, -0.02, -0.3), (s * 0.06, -0.1, -0.6)], [0.12, 0.1, 0.09], seg=8), M["skin_grey"])
        p.add(ico(0.13, 2, squash=(1, 1, 0.9)), M["skin_grey"], T(s * 0.06, -0.12, -0.68))
        p.add(cyl(0.1, 0.11, -0.5, -0.35, seg=8), M["iron"], T(s * 0.07, -0.06, 0))
        joints[side] = (s * 0.5, 0.0, 1.15)
    club = P["ArmR"]
    club.add(sweep([(0.06, -0.12, -0.6), (0.06, -0.3, -0.75), (0.06, -0.55, -0.95)], [0.05, 0.08, 0.12], seg=8), M["wood"])
    for k in range(5):
        a = k * 72
        club.add(cyl(0.035, 0.0, 0.0, 0.12, seg=4), M["iron"], T(0.06, -0.5, -0.9) @ R("Y", a) @ R("X", 50) @ T(0, 0, 0.08))
    objs = {"Body": P["body"].build(N + "Body", coll, parent=rig)}
    for k in ("LegL", "ArmL", "ArmR"):
        objs[k] = P[k].build(N + k, coll, parent=rig, location=joints[k])
    objs["LegR"] = linked_object(N + "LegR", objs["LegL"].data, coll, rig, joints["LegR"])
    L = 30   # 1 s loop
    anim_object(objs["LegL"], N + "Walk", [("rotation_euler", 0, swing(24, L))], L)
    anim_object(objs["LegR"], N + "Walk", [("rotation_euler", 0, swing(-24, L))], L)
    anim_object(objs["ArmL"], N + "Walk", [("rotation_euler", 0, swing(-16, L))], L)
    anim_object(objs["ArmR"], N + "Walk", [("rotation_euler", 0, swing(14, L))], L)
    q = L / 4
    anim_object(rig, N + "Walk", [("location", 2, [(0, 0.0), (q, 0.06), (2 * q, 0.0), (3 * q, 0.06), (L, 0.0)]),
                              ("rotation_euler", 1, swing(5, L))], L)
    burn_fire(N, M, L)
    return coll


def build_cactus(M):
    """Klaus the cactus: rounded ribbed body, pink flower on top, cute face, little arms. Hops instead of walking."""
    coll, rig = unit_skeleton("Cactus", M)
    N = "Cactus"
    P = Parts()
    b = P["body"]
    H, Rb = 0.76, 0.26

    def body(bm):
        # capsule: cylinder + domes, 16 segments, slightly fuller at the bottom
        res = bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=12, radius=1.0)
        for vtx in res["verts"]:
            z = vtx.co.z
            r = Rb * (1.0 + 0.06 * (1 - z))
            stretch = (H - 2 * Rb) / 2
            vtx.co = Vector((vtx.co.x * r, vtx.co.y * r, z * Rb + (stretch if z > 0 else -stretch) + H / 2))
            # ribs: 8 bumps around
            a = math.atan2(vtx.co.y, vtx.co.x)
            k = 1 + 0.05 * math.cos(a * 8)
            vtx.co.x *= k
            vtx.co.y *= k
    b.add(body, M["cactus"], uv="cyl", uvs=1.0, uvoff=(0, 0))
    # spines: little white ticks on the ribs
    rng = random.Random(5)
    for k in range(22):
        a = rng.uniform(0, 2 * math.pi)
        a = round(a / (2 * math.pi / 8)) * (2 * math.pi / 8)
        z = rng.uniform(0.12, 0.55)
        if math.sin(a) < -0.5 and 0.25 < z < 0.65:
            continue  # keep the face free
        r = Rb * 1.08
        b.add(cyl(0.008, 0.0, 0.0, 0.05, seg=3), M["spine"], T(r * math.cos(a), r * math.sin(a), z) @ R("Z", math.degrees(a) - 90) @ R("X", -80))
    # face (front = -Y)
    fy = -Rb * 1.12
    for s in (-1, 1):
        b.add(ico(0.04, 2, squash=(0.8, 0.5, 1.1)), M["face_dark"], T(s * 0.085, fy + 0.012, 0.5))
        b.add(ico(0.013, 1), M["face_white"], T(s * 0.085 + 0.012, fy - 0.006, 0.52))
        b.add(ico(0.035, 1, squash=(1.2, 0.4, 0.7)), M["cheek"], T(s * 0.15, fy + 0.04, 0.44))
    smile = [(-0.05, fy + 0.006, 0.425), (-0.025, fy, 0.41), (0.0, fy - 0.002, 0.406), (0.025, fy, 0.41), (0.05, fy + 0.006, 0.425)]
    b.add(sweep(smile, [0.008] * 5, seg=5), M["face_dark"])
    # flower on top
    ftop = H + 0.005
    for k in range(6):
        a = 2 * math.pi * k / 6
        b.add(ico(0.06, 1, squash=(1.5, 0.8, 0.35)), M["petal"],
              T(0.06 * math.cos(a), 0.06 * math.sin(a), ftop + 0.02) @ R("Z", math.degrees(a)) @ R("Y", -20))
    b.add(ico(0.04, 1, squash=(1, 1, 0.6)), M["petal_center"], T(0, 0, ftop + 0.04))
    joints = {}
    # Small cactus arm (out sideways to -X, then up), built once as the left arm. The right arm is the same geometry
    # mirrored across the X=0 plane of its pivot: sweep()'s frame flips for the +X variant (ref axis switch), which
    # twisted the tube 180 degrees, so the right arm must not be swept on its own.
    arm_uv = [(random.random(), random.random()) for _ in range(2)]
    for side, s in (("ArmL", -1), ("ArmR", 1)):
        p = P[side]
        p.add(sweep([(0, 0, 0), (-0.09, 0, 0.0), (-0.12, 0, 0.06), (-0.12, 0, 0.13)], [0.05, 0.048, 0.045, 0.04], seg=8), M["cactus"], uv="cyl", uvoff=arm_uv[0])
        p.add(uvsphere(0.04, 8, 6, zmin=0.0), M["cactus"], T(-0.12, 0, 0.13), uvoff=arm_uv[1])
        if s > 0:   # mirror X; reverse winding so the mirrored mesh isn't inside-out (loop UVs travel with the loops)
            bmesh.ops.transform(p.bm, matrix=S(-1, 1, 1), verts=p.bm.verts[:])
            bmesh.ops.reverse_faces(p.bm, faces=p.bm.faces[:])
        joints[side] = (s * Rb * 0.95, 0.0, 0.36)
    objs = {"Body": P["body"].build(N + "Body", coll, parent=rig, angle=70)}
    for k in ("ArmL", "ArmR"):
        objs[k] = P[k].build(N + k, coll, parent=rig, location=joints[k], angle=70)
    L = 18   # 0.6 s hop
    anim_object(rig, N + "Walk", [("location", 2, [(0, 0.0), (L * 0.15, 0.0), (L * 0.5, 0.16), (L * 0.85, 0.0), (L, 0.0)]),
                              ("scale", 2, [(0, -0.12), (L * 0.15, 0.0), (L * 0.5, 0.06), (L * 0.85, 0.0), (L, -0.12)]),
                              ("scale", 0, [(0, 0.08), (L * 0.15, 0.0), (L * 0.5, -0.03), (L * 0.85, 0.0), (L, 0.08)]),
                              ("scale", 1, [(0, 0.08), (L * 0.15, 0.0), (L * 0.5, -0.03), (L * 0.85, 0.0), (L, 0.08)])], L)
    anim_object(objs["ArmL"], N + "Walk", [("rotation_euler", 1, swing(-20, L))], L)
    anim_object(objs["ArmR"], N + "Walk", [("rotation_euler", 1, swing(-20, L))], L)
    burn_fire(N, M, L)
    return coll


# ------------------------------------------------------------------------------------------
# HUD (front faces -Y; x right, z up as seen from -Y; 1 unit = half the visible height)
# ------------------------------------------------------------------------------------------
HUD_TOP_Y = 0.85        # centre line of the top bar plates (STAT_H high, top edge at 0.94)
HUD_BOTTOM_Y = -0.77    # centre line of the bottom bars (BAR_H high, bottom edge at -0.945)
STAT_H, BAR_H = 0.18, 0.35


def hud_materials(M, digits_img):
    pl, _ = tex_wood("hud_planks", 801, stops("2a170b", "41250f", "5b3618", "6e4520"), planks=6, stretch=20)
    M["hud_wood"] = make_mat("HudWood", tex=pl, rough=0.8, emit_tex=True, emit_strength=0.55)
    st, _ = tex_bricks("hud_stone", 811, stops("3e3a36", "57524b", "6d675e"), "1f1c19", rows=3, per_row=8, nstr=1)
    M["hud_stone"] = make_mat("HudStone", tex=st, rough=0.8, emit_tex=True, emit_strength=0.55)
    # Solid colours: cells of one palette texture with one material (HudPalette), also used for the solid-colour
    # parts of the card icons (Parts(palette=True)). Unity turns HUD materials into Unlit/Texture, so only the base
    # colour counts (no separate glow material needed). Separate materials stay for real textures (HudWood/HudStone,
    # icon textures), the alpha-blended HudDisabled and the Digit_* materials (the graph sets each one's offset).
    global HUD_PALETTE
    HUD_PALETTE = Palette("HudPalette")
    for key, col in (("hud_gold", "f2c14e"), ("hud_gold_dark", "8a5a12"), ("hud_dark", "1c130b"), ("hud_text", "ffe7a6"),
                     ("hud_outline", "120b05"), ("hud_red", "d0342a"), ("hud_red_dark", "6e1410"), ("hud_green", "47c24a"),
                     ("hud_blue", "3266b5"), ("hud_heart", "e0312b"), ("hud_iron", "8d949b"), ("hud_sel", "fff2a0"),
                     ("hud_pip_off", "2e241a"), ("hud_pip_on", "ffcf3a"), ("hud_purple", "7a3fc2"),
                     ("hud_gold_light", "ffe9a0"), ("hud_red_light", "ff8a6e"), ("hud_shadow", "0b0603"),
                     ("hud_sel_glow", "f0a020"), ("hud_bronze", "b07a1c"), ("hud_banner", "6e1410")):
        M[key] = PalColor(col)
    M["hud_disabled"] = make_mat("HudDisabled", color="000000", rough=1.0, alpha=0.6)
    M["digits_img"] = digits_img


def digit_mat(M, name):
    m = make_mat("Digit_" + name, tex=M["digits_img"], rough=1.0, emit_tex=True, emit_strength=1.0)
    return m


def font_mat(M, fill):
    """Material of the font atlas for the text colour M[fill] (a HUD palette key): HudFont_<hex>. Blender shows the
    atlas untinted; the Unity scene builder makes it unlit, alpha blended and tinted with the hex of the name."""
    col = M[fill]
    key = "font_" + col
    if key not in M:
        m = make_mat("HudFont_" + col, tex=FONT_IMG, rough=1.0)   # no emission: the glb would get the atlas twice
        nt = m.node_tree
        t = next(n for n in nt.nodes if n.type == "TEX_IMAGE")
        nt.links.new(t.outputs["Alpha"], next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED").inputs["Alpha"])
        try:
            m.surface_render_method = "BLENDED"
        except AttributeError:
            m.blend_method = "BLEND"
        M[key] = m
    return M[key]


def hud_text(mb, M, body, size, x, z, y=-0.012, fill="hud_text", align="CENTER", max_w=None):
    """Outlined text at (x, y, z): one quad per glyph of the font atlas (outline baked in), the caps centred on z.
    fill: text colour (HUD palette key). max_w: shrink the size until the text fits."""
    if max_w and text_width(body, size) > max_w:
        size *= max_w / text_width(body, size)
    w, quads = text_layout(body, size)
    x0 = x - (w / 2 if align == "CENTER" else w if align == "RIGHT" else 0.0)
    zb = z - FONT_CAP * size / 2   # baseline
    uvl = mb.uv

    def f(bm):
        for (a, b, c, d), (u0, v0, u1, v1) in quads:
            face = bm.faces.new([bm.verts.new((x0 + a, 0.0, zb + b)), bm.verts.new((x0 + c, 0.0, zb + b)),
                                 bm.verts.new((x0 + c, 0.0, zb + d)), bm.verts.new((x0 + a, 0.0, zb + d))])
            for l, uv in zip(face.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                l[uvl].uv = uv
    mb.add(f, font_mat(M, fill), T(0, y, 0), uv=None)


def hud_panel(mb, M, w, h, x, z, mat="hud_wood", border="gold", bw=0.018, y=0.0, rivets=False, chamfer=None, uvs=2.0):
    """Framed plate, outer size w x h (frame included), centred at (x, z), fill front face at y.
    Frame (flat, reads the same unlit): dark outline, bevelled metal (lit top/left, shaded bottom/right), metal face,
    reversed inner bevel, a drop shadow on the fill and optional corner rivets. Contents go at y - 0.004 and closer."""
    c = bw * 1.4 if chamfer is None else chamfer
    lit, face, dark = HUD_METALS[border]
    o = min(0.004, bw * 0.25)        # outline
    b = (bw - o) * 0.38              # outer bevel
    l = min(0.003, bw * 0.2)         # inner bevel
    ins = lambda d: oct_inset(w, h, c, d)
    mb.add(prism(ins(bw * 0.5), 0.02), M[mat], T(x, y + 0.01, z), axis=1, uvs=uvs)
    hud_shadow_ring(mb, M, w, h, c, bw, 0.004, 0.003, T(x, y - 0.001, z))
    Mf = T(x, y - 0.002, z)
    hud_ring(mb, M, ins(0), ins(o), "hud_outline", Mf)
    hud_ring(mb, M, ins(o), ins(o + b), (lit, face, dark), Mf)
    hud_ring(mb, M, ins(o + b), ins(bw - l), face, Mf)
    hud_ring(mb, M, ins(bw - l), ins(bw), (dark, face, lit), Mf)
    if rivets:
        for sx in (-1, 1):
            for sz in (-1, 1):
                hud_rivet(mb, M, x + sx * (w / 2 - bw), z + sz * (h / 2 - bw), y - 0.003, bw * 0.56, lit, dark)


def coin_icon(mb, M, x, z, s=1.0, y=-0.01):
    mb.add(cyl(0.036 * s, 0.036 * s, -0.006, 0.006, seg=16), M["hud_gold"], T(x, y, z) @ R("X", 90))
    mb.add(torus(0.028 * s, 0.004 * s, seg=16, rseg=4), M["hud_gold_dark"], T(x, y - 0.007, z) @ R("X", 90))


def heart_icon(mb, M, x, z, s=1.0):
    pts = []
    for k in range(24):
        t = 2 * math.pi * k / 24
        hx = 16 * math.sin(t) ** 3
        hz = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((hx * 0.0024 * s, hz * 0.0024 * s))
    mb.add(prism([(px * 1.16, pz * 1.16 - 0.002 * s) for px, pz in pts], 0.004), M["hud_outline"], T(x, -0.008, z))
    mb.add(prism(pts, 0.012), M["hud_heart"], T(x, -0.012, z))
    mb.add(hud_poly(circ(0.007 * s, 6, -0.014 * s, 0.012 * s)), M["hud_red_light"], T(x, -0.019, z), uv=None)


def star_icon(mb, M, x, z, s=1.0):
    pts = []
    for k in range(10):
        a = math.pi / 2 + k * math.pi / 5
        r = 0.042 * s if k % 2 == 0 else 0.018 * s
        pts.append((r * math.cos(a), r * math.sin(a)))
    mb.add(prism([(px * 1.2, pz * 1.2) for px, pz in pts], 0.004), M["hud_outline"], T(x, -0.008, z))
    mb.add(prism(pts, 0.012), M["hud_gold"], T(x, -0.012, z))


def swords_icon(mb, M, x, z, s=1.0):
    for a in (45, -45):
        Mw = T(x, -0.012, z) @ R("Y", a)
        mb.add(box(0.012 * s, 0.01, 0.09 * s), M["hud_iron"], Mw @ T(0, 0, 0.012 * s))
        mb.add(box(0.04 * s, 0.012, 0.01 * s), M["hud_gold"], Mw @ T(0, -0.002, -0.032 * s))
        mb.add(box(0.012 * s, 0.012, 0.022 * s), M["hud_gold_dark"], Mw @ T(0, -0.002, -0.048 * s))


def banner_icon(mb, M, x, z, s=1.0):
    """Wave counter: a red war banner with gold trim waving from a pole (gold finial), dark outline like the others."""
    def scaled(pts, k, c):
        return [(c[0] + (px - c[0]) * k, c[1] + (pz - c[1]) * k) for px, pz in pts]

    pole_x = -0.03 * s
    mb.add(box(0.016 * s, 0.004, 0.1 * s), M["hud_outline"], T(x + pole_x, -0.008, z - 0.004 * s))
    mb.add(box(0.008 * s, 0.012, 0.092 * s), M["hud_bronze"], T(x + pole_x, -0.012, z - 0.004 * s))
    mb.add(hud_poly(circ(0.011 * s, 8, pole_x, 0.046 * s)), M["hud_outline"], T(x, -0.009, z), uv=None)
    mb.add(hud_poly(circ(0.007 * s, 8, pole_x, 0.046 * s)), M["hud_gold"], T(x, -0.019, z), uv=None)
    # cloth: wavy top / bottom edges, swallowtail at the free end
    cloth = [(-0.026, 0.038), (-0.006, 0.043), (0.014, 0.034), (0.04, 0.038), (0.026, 0.013), (0.04, -0.012),
             (0.014, -0.008), (-0.006, 0.0), (-0.026, -0.006)]
    cloth = [(px * s, pz * s) for px, pz in cloth]
    c = (0.006 * s, 0.016 * s)
    mb.add(prism(scaled(cloth, 1.2, c), 0.004), M["hud_outline"], T(x, -0.008, z))
    mb.add(prism(scaled(cloth, 1.09, c), 0.008), M["hud_gold"], T(x, -0.01, z))
    mb.add(prism(cloth, 0.012), M["hud_red"], T(x, -0.012, z))
    mb.add(hud_poly(circ(0.008 * s, 8, 0.002 * s, 0.018 * s)), M["hud_gold"], T(x, -0.019, z), uv=None)   # emblem


def digit_row(coll, parent, M, name, count, x_right, z, y=-0.006, scale=1.0):
    """Digit quads <name>Digit0 (rightmost) .. <name>Digit<count-1>, each with its own material. Put them 0.002 in
    front of their digit_window."""
    dw, dh = DIGIT_W * scale, DIGIT_H * scale
    for i in range(count):
        mb = MB()
        mb.add(quad_xz(dw, dh, (0, 0, 1.0 / ATLAS_CELLS, 1)), digit_mat(M, f"{name}{i}"), uv=None)
        mb.build(f"{name}Digit{i}", coll, parent=parent, location=(x_right - dw / 2 - i * dw, y, z))


STAT_BW, STAT_ICON_W = 0.016, 0.15   # icon slot between the frame and the digit window (icons ~0.1 wide + padding)


def stat_w(digits):
    return 2 * STAT_BW + STAT_ICON_W + digits * DIGIT_W + 0.016 + 0.008


def stat_group(coll, parent, M, name, icon, x, digits):
    """Riveted plate (left edge at x): icon, then a recessed window with <name>Digit0..<digits-1>."""
    w = stat_w(digits)
    win_w = digits * DIGIT_W + 0.016
    wx = w - STAT_BW - 0.008 - win_w / 2
    g = empty(name, coll, parent, loc=(x, 0, HUD_TOP_Y))
    mb = MB()
    hud_panel(mb, M, w, STAT_H, w / 2, 0, bw=STAT_BW, rivets=True)
    digit_window(mb, M, win_w, DIGIT_H + 0.016, wx, 0, -0.004)
    icon(mb, M, STAT_BW + STAT_ICON_W / 2, 0)
    mb.build(name + "Panel", coll, parent=g)
    digit_row(coll, g, M, name, digits, wx + digits * DIGIT_W / 2, 0, y=-0.006)
    return g


CARD_W, CARD_H, CARD_BW = 0.25, 0.27, 0.013
CARD_XS = (-1.13, -0.84, -0.55)
TOWER_COSTS = (50, 100, 80)
CARD_MAX = (8, 6, 6)    # towers per kind shown as "count / max" on the cards; must match TD.TowerPool in TowerDefenseSceneBuilder.cs
CNT_S, CNT_W = 0.42, 0.082   # card counter: digit scale and window width (top-right corner of the card)
# tower stats quoted in the tooltips; keep in sync with TD in TowerDefenseSceneBuilder.cs. Per level: ARROW_RATE
# (TD.ArrowRate), CANNON_DAMAGE (TD.CannonDamage), FLAME_RANGE (TD.FlameRange)
ARROW_RATE, CANNON_DAMAGE, FLAME_RANGE = (0.6, 0.45, 0.32), (30, 50, 80), (2.5, 3.2, 4.0)
ARROW_DAMAGE, ARROW_RANGE = 12, 4.5
CANNON_RATE, CANNON_RANGE, CANNON_SPLASH = 1.8, 4.0, 1.5
FLAME_RATE, FLAME_DAMAGE = 0.3, 4
HUD_METALS = {   # frame material keys: (lit bevel, face, shaded bevel)
    "gold": ("hud_gold_light", "hud_gold", "hud_gold_dark"),
    "red": ("hud_red_light", "hud_red", "hud_red_dark"),
}
HUD_LIT_EDGES, HUD_DARK_EDGES = (4, 5, 6), (0, 1, 2)   # oct_pts edges top, top-left, left / bottom, bottom-right, right


def oct_pts(w, h, c):
    """Chamfered rectangle w x h (45 deg corner cuts c) in the XZ plane, counter-clockwise seen from -Y. Edges:
    0 bottom, 1 bottom-right, 2 right, 3 top-right, 4 top, 5 top-left, 6 left, 7 bottom-left."""
    W, H = w / 2, h / 2
    c = min(max(c, 0.0005), W * 0.95, H * 0.95)
    return [(-W + c, -H), (W - c, -H), (W, -H + c), (W, H - c), (W - c, H), (-W + c, H), (-W, H - c), (-W, -H + c)]


def oct_inset(w, h, c, d):
    """oct_pts outline moved inwards by d (outwards for d < 0), corner cuts kept parallel."""
    return oct_pts(w - 2 * d, h - 2 * d, c - d * (2 - math.sqrt(2)))


def circ(r, seg=8, cx=0.0, cz=0.0):
    return [(cx + r * math.cos(math.pi * (2 * k + 1) / seg), cz + r * math.sin(math.pi * (2 * k + 1) / seg)) for k in range(seg)]


def hud_poly(pts):
    """Flat polygon of (x, z) points facing -Y."""
    def f(bm):
        n = len(pts)
        area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
        bm.faces.new([bm.verts.new((px, 0, pz)) for px, pz in (pts if area > 0 else list(reversed(pts)))])
    return f


def hud_ring(mb, M, outer, inner, mats, Mw):
    """Flat band between two oct_pts outlines. mats: one key or (top/left, corners, bottom/right) keys."""
    mats = (mats, mats, mats) if isinstance(mats, str) else mats
    for k in range(8):
        k2 = (k + 1) % 8
        mat = mats[0] if k in HUD_LIT_EDGES else (mats[2] if k in HUD_DARK_EDGES else mats[1])
        mb.add(hud_poly([outer[k], outer[k2], inner[k2], inner[k]]), M[mat], Mw, uv=None)


def hud_shadow_ring(mb, M, w, h, c, d, width, shift, Mw):
    """Shadow just inside the oct_inset(d) outline: width + shift along the top/left, width - shift bottom/right."""
    inner = [(px + shift, pz - shift) for px, pz in oct_inset(w, h, c, d + width)]
    hud_ring(mb, M, oct_inset(w, h, c, d), inner, "hud_shadow", Mw)


def hud_rivet(mb, M, x, z, y, r, lit, dark):
    """Round stud: dark ring, shaded body, lit cap towards the top left."""
    mb.add(hud_poly(circ(r, 8)), M["hud_outline"], T(x, y, z), uv=None)
    mb.add(hud_poly(circ(r * 0.76, 8)), M[dark], T(x, y - 0.0005, z), uv=None)
    mb.add(hud_poly(circ(r * 0.48, 8, -r * 0.14, r * 0.14)), M[lit], T(x, y - 0.001, z), uv=None)


def digit_window(mb, M, w, h, x, z, y):
    """Recessed dark window (front at y) for digit quads: shaded top/left rim, lit bottom/right rim, 0.004 wide."""
    c = 0.01
    mb.add(hud_poly(oct_pts(w, h, c)), M["hud_dark"], T(x, y, z), uv=None)
    hud_ring(mb, M, oct_pts(w, h, c), oct_inset(w, h, c, 0.004), ("hud_outline", "hud_gold_dark", "hud_bronze"),
             T(x, y - 0.001, z))


def arrow_up_icon(mb, M, x, z, y, s=1.0):
    pts = [(0, 0.03), (0.026, 0.003), (0.01, 0.003), (0.01, -0.028), (-0.01, -0.028), (-0.01, 0.003), (-0.026, 0.003)]
    mb.add(hud_poly([(px * 1.3 * s, (pz + 0.001) * 1.25 * s - 0.001 * s) for px, pz in pts]), M["hud_outline"], T(x, y + 0.001, z), uv=None)
    mb.add(hud_poly([(px * s, pz * s) for px, pz in pts]), M["hud_green"], T(x, y, z), uv=None)


def hud_fit_icon(ob, rect, y_back, squash=0.15):
    """Fits a merged 3D icon mesh into rect (x0, x1, z0, z1) and flattens it along the view axis, its back at y_back
    (little depth = little parallax against the flat HUD under the perspective camera; the HUD is unlit).
    Returns the y of its front."""
    me = ob.data
    def bounds():
        return [(min(v.co[a] for v in me.vertices), max(v.co[a] for v in me.vertices)) for a in range(3)]
    (ax0, ax1), _, (az0, az1) = bounds()
    x0, x1, z0, z1 = rect
    f = min((x1 - x0) / (ax1 - ax0), (z1 - z0) / (az1 - az0))
    me.transform(S(f, f * squash, f))
    (ax0, ax1), (ay0, ay1), (az0, az1) = bounds()
    me.transform(T((x0 + x1) / 2 - (ax0 + ax1) / 2, y_back - ay1, (z0 + z1) / 2 - (az0 + az1) / 2))
    me.update()
    return y_back - (ay1 - ay0)


def build_hud(M, digits_img):
    hud_materials(M, digits_img)
    coll = new_coll("Hud")
    root = empty("Hud", coll)
    # Layout (HUD units, x +-1.35, z +-0.95) and depth: a plate's fill faces -Y at its y, its frame/contents sit
    # 0.002-0.016 closer; nested plates (cards, buttons) start 0.008 in front of their parent so nothing z-fights.
    # top bar: Gold, Lives, Wave, Score, spread evenly between x -1.32 and 1.32
    top = empty("TopBar", coll, root)
    stats = (("Gold", lambda mb, M, x, z: coin_icon(mb, M, x, z, 1.1), 5),
             ("Lives", lambda mb, M, x, z: heart_icon(mb, M, x, z, 1.0), 3),
             ("Wave", lambda mb, M, x, z: banner_icon(mb, M, x, z, 1.0), 3),
             ("Score", lambda mb, M, x, z: star_icon(mb, M, x, z, 0.9), 6))
    gap = (2.64 - sum(stat_w(n) for _, _, n in stats)) / (len(stats) - 1)
    x = -1.32
    stat_x = {}   # plate centres, for the tooltips below them
    for name, icon, n in stats:
        stat_group(coll, top, M, name, icon, x, n)
        stat_x[name] = x + stat_w(n) / 2
        x += stat_w(n) + gap

    # bottom-left build bar with the tower cards
    bar = empty("BuildBar", coll, root)
    mb = MB()
    hud_panel(mb, M, 0.93, BAR_H, -0.84, HUD_BOTTOM_Y, mat="hud_stone", bw=0.02, rivets=True)
    mb.build("BuildBarPanel", coll, parent=bar)
    cy, cc = -0.008, CARD_BW * 1.4      # card plates sit in front of the bar
    for (name, fn, cost), x, cmax in zip((("CardArrow", arrow_tower, 50), ("CardCannon", cannon_tower, 100), ("CardFlame", flame_tower, 80)),
                                         CARD_XS, CARD_MAX):
        card = empty(name, coll, bar, loc=(x, 0, HUD_BOTTOM_Y))
        mb = MB()
        hud_panel(mb, M, CARD_W, CARD_H, 0, 0, bw=CARD_BW, y=cy)
        pz = -CARD_H / 2 + CARD_BW + 0.008 + 0.034     # price window centre
        digit_window(mb, M, CARD_W - 0.05, 0.068, 0, pz, cy - 0.004)
        coin_icon(mb, M, -0.064, pz, 0.66, y=cy - 0.012)
        hud_text(mb, M, str(cost), 0.054, 0.024, pz, y=cy - 0.008, fill="hud_gold", max_w=0.12)
        # built towers of this kind, top-right: one digit quad <name>CountDigit0 (set by the graph) + a static "/max"
        cdw, ch = DIGIT_W * CNT_S, DIGIT_H * CNT_S + 0.012
        cwx = CARD_W / 2 - CARD_BW - 0.007 - CNT_W / 2
        cwz = CARD_H / 2 - CARD_BW - 0.007 - ch / 2
        digit_window(mb, M, CNT_W, ch, cwx, cwz, cy - 0.004)
        cdx = cwx - CNT_W / 2 + 0.008 + cdw          # right edge of the count digit
        tx1 = cwx + CNT_W / 2 - 0.006
        hud_text(mb, M, f"/{cmax}", 0.044, cdx + 0.002, cwz, y=cy - 0.008, fill="hud_gold", align="LEFT", max_w=tx1 - cdx - 0.002)
        mb.build(name + "Frame", coll, parent=card)
        digit_row(coll, card, M, name + "Count", 1, cdx, cwz, y=cy - 0.006, scale=CNT_S)
        # tower icon (all parts merged), fitted above the price window
        P = Parts(single=True, palette=True)   # solid-colour icon parts use the HUD palette
        Mi = R("X", 18) @ R("Z", 25)
        if fn is flame_tower:
            fn(P, M, Mi, burst=False)
        elif fn is arrow_tower:
            fn(P, M, Mi, Mi @ T(0, 0, ARROW_TOP_Z))
        else:
            fn(P, M, Mi, Mi @ T(0, 0, CANNON_TOP_Z))
        icon = P.single.build(name + "Icon", coll, parent=card)
        # shifted left so its top stays clear of the counter window
        front = hud_fit_icon(icon, (-CARD_W / 2 + 0.03 - 0.028, CARD_W / 2 - 0.03 - 0.028, pz + 0.044, CARD_H / 2 - CARD_BW - 0.012),
                             cy - 0.003)
        oy = min(front, cy - 0.016) - 0.004
        mb = MB()   # glowing double ring just outside the card frame
        hud_ring(mb, M, oct_inset(CARD_W, CARD_H, cc, -0.015), oct_inset(CARD_W, CARD_H, cc, -0.008), "hud_sel_glow", T(0, oy - 0.002, 0))
        hud_ring(mb, M, oct_inset(CARD_W, CARD_H, cc, -0.008), oct_inset(CARD_W, CARD_H, cc, -0.001), "hud_sel", T(0, oy - 0.002, 0))
        mb.build(name + "Selected", coll, parent=card)
        mb = MB()
        mb.add(hud_poly(oct_pts(CARD_W, CARD_H, cc)), M["hud_disabled"], T(0, oy, 0), uv=None)
        mb.build(name + "Disabled", coll, parent=card)

    # selection panel (bottom centre): level pips on the left, upgrade + sell buttons on the right
    SEL_W, BTN_W, BTN_H, BTN_BW, DS = 0.8, 0.44, 0.12, 0.012, 0.6
    sel = empty("SelectionPanel", coll, root, loc=(0.24, 0, HUD_BOTTOM_Y))
    mb = MB()
    hud_panel(mb, M, SEL_W, BAR_H, 0, 0, mat="hud_stone", bw=0.02, rivets=True)
    lx = -0.225
    hud_text(mb, M, "LEVEL", 0.048, lx, 0.05, y=-0.008, max_w=0.24)
    for k in range(3):
        mb.add(hud_poly(circ(0.027, 6)), M["hud_outline"], T(lx + (k - 1) * 0.07, -0.004, -0.035), uv=None)
        mb.add(hud_poly(circ(0.022, 6)), M["hud_pip_off"], T(lx + (k - 1) * 0.07, -0.005, -0.035), uv=None)
    mb.build("SelectionPanelBack", coll, parent=sel)
    for k in range(3):
        mb = MB()
        mb.add(hud_poly(circ(0.019, 6)), M["hud_pip_on"], T(), uv=None)
        mb.add(hud_poly(circ(0.008, 6, -0.005, 0.005)), M["hud_sel"], T(0, -0.001, 0), uv=None)
        mb.build(f"Pip{k + 1}On", coll, parent=sel, location=(lx + (k - 1) * 0.07, -0.008, -0.035))
    dw, dh = DIGIT_W * DS, DIGIT_H * DS
    win_w, win_h = 3 * dw + 0.016, dh + 0.016
    wx = BTN_W / 2 - BTN_BW - 0.008 - win_w / 2
    lx0, lx1 = -BTN_W / 2 + BTN_BW + 0.008, wx - win_w / 2 - 0.01
    by = -0.008
    for bname, bz, border, label, dname in (("ButtonUpgrade", 0.07, "gold", "UPGRADE", "UpgradeCost"),
                                            ("ButtonSell", -0.07, "red", "SELL", "Sell")):
        b = empty(bname, coll, sel, loc=(SEL_W / 2 - 0.02 - 0.012 - BTN_W / 2, 0, bz))
        mb = MB()
        hud_panel(mb, M, BTN_W, BTN_H, 0, 0, border=border, bw=BTN_BW, y=by)
        digit_window(mb, M, win_w, win_h, wx, 0, by - 0.004)
        if dname == "UpgradeCost":
            arrow_up_icon(mb, M, lx0 + 0.022, 0, by - 0.008)
        else:
            coin_icon(mb, M, lx0 + 0.022, 0, 0.6, y=by - 0.012)
        hud_text(mb, M, label, 0.04, (lx0 + 0.048 + lx1) / 2, 0, y=by - 0.008, max_w=lx1 - lx0 - 0.048)
        mb.build(bname + "Frame", coll, parent=b)
        digit_row(coll, b, M, dname, 3, wx + 1.5 * dw, 0, y=by - 0.006, scale=DS)
        if dname == "UpgradeCost":
            mb = MB()   # covers the cost window at level 3
            digit_window(mb, M, win_w + 0.004, win_h + 0.004, wx, 0, by - 0.012)
            hud_text(mb, M, "MAX", 0.046, wx, 0, y=by - 0.016, fill="hud_gold", max_w=win_w - 0.02)
            mb.build("UpgradeMax", coll, parent=b)
            mb = MB()
            mb.add(hud_poly(oct_pts(BTN_W, BTN_H, BTN_BW * 1.4)), M["hud_disabled"], T(0, by - 0.022, 0), uv=None)
            mb.build("UpgradeDisabled", coll, parent=b)

    # next wave countdown (bottom right, shown during the break) with the SKIP button beside the digits
    NW_W, NW_H, NW_BW, NW_ROW = 0.44, 0.30, 0.018, -0.045
    win_w, win_h = 2 * DIGIT_W + 0.016, DIGIT_H + 0.016
    inner = NW_W / 2 - NW_BW - 0.012                 # contents keep 0.012 off the frame
    wx = -inner + win_w / 2
    nw = empty("NextWave", coll, root, loc=(1.10, 0, HUD_BOTTOM_Y))
    mb = MB()
    hud_panel(mb, M, NW_W, NW_H, 0, 0, bw=NW_BW, rivets=True)
    hud_text(mb, M, "NEXT WAVE", 0.052, 0, 0.068, y=-0.008, max_w=0.36)
    digit_window(mb, M, win_w, win_h, wx, NW_ROW, -0.004)
    mb.build("NextWaveFrame", coll, parent=nw)
    digit_row(coll, nw, M, "Countdown", 2, wx + DIGIT_W, NW_ROW, y=-0.006)
    sk_x0 = wx + win_w / 2 + 0.012
    sk_w = inner - sk_x0
    sk = empty("ButtonSkip", coll, nw, loc=(sk_x0 + sk_w / 2, 0, NW_ROW))
    mb = MB()
    by = -0.008                                      # nested plate: 0.008 in front of the panel
    hud_panel(mb, M, sk_w, win_h, 0, 0, bw=0.012, y=by)
    ix = -sk_w / 2 + 0.012 + 0.016 + 0.026           # fast-forward icon: two outlined triangles
    for dx in (-0.012, 0.012):
        tri = [(-0.014, 0.022), (-0.014, -0.022), (0.016, 0.0)]
        cx = ix + dx - 0.004                         # triangle centroid: the outline grows around it
        mb.add(hud_poly([(cx + (px + 0.004) * 1.35, pz * 1.35) for px, pz in tri]), M["hud_outline"], T(0, by - 0.007, 0), uv=None)
        mb.add(hud_poly([(cx + px + 0.004, pz) for px, pz in tri]), M["hud_green"], T(0, by - 0.008, 0), uv=None)
    tx0 = ix + 0.034
    hud_text(mb, M, "SKIP", 0.05, (tx0 + sk_w / 2 - 0.018) / 2, 0, y=by - 0.008, max_w=sk_w / 2 - 0.018 - tx0)
    mb.build("ButtonSkipFrame", coll, parent=sk)

    # game over banner + restart
    go = empty("GameOver", coll, root, loc=(0, 0, 0.12))
    mb = MB()
    hud_panel(mb, M, 1.3, 0.34, 0, 0, mat="hud_banner", bw=0.026, rivets=True)
    hud_text(mb, M, "GAME OVER", 0.16, 0, 0.0, y=-0.008, fill="hud_gold", max_w=0.9)
    for sx in (-1, 1):
        swords_icon(mb, M, sx * 0.53, 0.0, 1.4)
    mb.build("GameOverBanner", coll, parent=go)
    rs = empty("ButtonRestart", coll, go, loc=(0, 0, -0.33))
    mb = MB()
    hud_panel(mb, M, 0.44, 0.14, 0, 0, bw=0.016)
    hud_text(mb, M, "RESTART", 0.06, 0, 0.0, y=-0.008, max_w=0.36)
    mb.build("ButtonRestartFrame", coll, parent=rs)

    build_tooltips(coll, root, M, stat_x, bar_x=-0.84, sel_x=0.24, nw_x=1.10, nw_h=NW_H)
    HUD_PALETTE.save()
    return coll


# Tooltips (hidden; the GameManager shows one while its HUD element is hovered). The names and their order are the
# tooltip indices in TD.TipNames (TowerDefenseSceneBuilder.cs): keep both in sync.
TIP_TITLE, TIP_TEXT = 0.054, 0.04      # text sizes
TIP_BW, TIP_PAD, TIP_GAP = 0.012, 0.026, 0.014   # frame, padding inside it, distance to the hovered element
TIP_Y = -0.03                         # in front of every other HUD plate
TIP_X = 1.32                          # tooltips stay within x +-TIP_X


def tip_line(line):
    """A tooltip line: text, or (text, colour key)."""
    return (line, "hud_text") if isinstance(line, str) else line


def tip_size(title, lines):
    w = max([text_width(title, TIP_TITLE)] + [text_width(tip_line(l)[0], TIP_TEXT) for l in lines]) + 2 * (TIP_BW + TIP_PAD)
    h = 2 * (TIP_BW + TIP_PAD) + TIP_TITLE * 1.15 + 0.012 + len(lines) * TIP_TEXT * 1.35
    return w, h


def tooltip(coll, parent, M, name, title, lines, x, z_edge, w, below):
    """Framed wood plate: gold title, a thin rule, text lines (left aligned; cream, stats gold). Centred at x (kept inside
    +-TIP_X); its top edge at z_edge when below, else its bottom edge."""
    _, h = tip_size(title, lines)
    x = min(max(x, -TIP_X + w / 2), TIP_X - w / 2)
    tip = empty(name, coll, parent, loc=(x, 0, z_edge - h / 2 if below else z_edge + h / 2))
    mb = MB()
    hud_panel(mb, M, w, h, 0, 0, bw=TIP_BW, y=TIP_Y)
    left, right = -w / 2 + TIP_BW + TIP_PAD, w / 2 - TIP_BW - TIP_PAD
    z = h / 2 - TIP_BW - TIP_PAD - TIP_TITLE * 0.55
    hud_text(mb, M, title, TIP_TITLE, left, z, y=TIP_Y - 0.008, fill="hud_gold", align="LEFT", max_w=right - left)
    z -= TIP_TITLE * 0.6 + 0.006
    mb.add(hud_poly([(left, z - 0.002), (right, z - 0.002), (right, z + 0.002), (left, z + 0.002)]), M["hud_gold_dark"],
           T(0, TIP_Y - 0.006, 0), uv=None)
    z -= 0.006 + TIP_TEXT * 0.7
    for line in lines:
        text, fill = tip_line(line)
        hud_text(mb, M, text, TIP_TEXT, left, z, y=TIP_Y - 0.008, fill=fill, align="LEFT", max_w=right - left)
        z -= TIP_TEXT * 1.35
    mb.build(name + "Panel", coll, parent=tip)
    return tip


def build_tooltips(coll, root, M, stat_x, bar_x, sel_x, nw_x, nw_h):
    group = empty("Tooltips", coll, root)
    bottom_edge = HUD_BOTTOM_Y + BAR_H / 2 + TIP_GAP
    top_edge = HUD_TOP_Y - STAT_H / 2 - TIP_GAP
    def stat(text):
        return text, "hud_gold"
    upgrades = []
    for what, verb, label, values, fmt in (("Arrow", "Shoots faster.", "Fires every", ARROW_RATE, "{:.2f} s"),
                                           ("Cannon", "Hits harder.", "Damage", CANNON_DAMAGE, "{}"),
                                           ("Flame", "Reaches further.", "Range", FLAME_RANGE, "{:.1f}")):
        for level in (2, 3):
            upgrades.append((f"TipUpgrade{what}{level}", f"UPGRADE TO LEVEL {level}",
                             [verb, stat(f"{label} {fmt.format(values[level - 2])} \u2192 {fmt.format(values[level - 1])}")]))
    # (name, title, lines, place: stats = below its stat plate, cards / upgrade / skip = above the build bar /
    # the selection panel / the countdown); order = TD.TipNames
    tips = [
        ("TipGold", "GOLD", ["Pays for building and upgrading towers.", "Earned for kills and cleared waves."], "stats"),
        ("TipLives", "LIVES", ["Every enemy that reaches the keep", "costs lives. At zero the game is over."], "stats"),
        ("TipWave", "WAVE", ["The current wave. Every wave brings", "more enemies, and they get tougher."], "stats"),
        ("TipScore", "SCORE", ["Points for every kill and cleared wave.", "Later waves are worth more."], "stats"),
        ("TipArrow", "ARROW TOWER", ["Quick arrows at one enemy at a time.", "Armor blocks part of their damage.",
                                     stat(f"Damage {ARROW_DAMAGE} per arrow"),
                                     stat(f"Fires every {ARROW_RATE[0]:.2f} s \u00b7 Range {ARROW_RANGE:.1f}"),
                                     "Upgrades: shoots faster."], "cards"),
        ("TipCannon", "CANNON TOWER", ["Heavy shells hit every enemy near", "the impact. Ignores armor.",
                                       stat(f"Damage {CANNON_DAMAGE[0]} \u00b7 Splash radius {CANNON_SPLASH:.1f}"),
                                       stat(f"Fires every {CANNON_RATE:.2f} s \u00b7 Range {CANNON_RANGE:.1f}"),
                                       "Upgrades: more damage."], "cards"),
        ("TipFlame", "FLAME TOWER", ["Burns all enemies around it at once.", "Ignores armor.",
                                     stat(f"Damage {FLAME_DAMAGE} to each enemy in range"),
                                     stat(f"Fires every {FLAME_RATE:.2f} s \u00b7 Range {FLAME_RANGE[0]:.1f}"),
                                     "Upgrades: longer range."], "cards"),
    ] + [(n, t, l, "upgrade") for n, t, l in upgrades] + [
        ("TipUpgradeMax", "FULLY UPGRADED", ["This tower is at its highest level."], "upgrade"),
        ("TipSell", "SELL TOWER", ["Removes the tower and gives back", "half of the gold spent on it."], "upgrade"),
        ("TipSkip", "SKIP", ["Starts the next wave right away.", "The seconds left are paid out as gold."], "skip"),
    ]
    widths = {}
    for _, title, lines, grp in tips:   # one width per group: tooltips at the same place line up
        widths[grp] = max(widths.get(grp, 0.0), tip_size(title, lines)[0])
    for name, title, lines, grp in tips:
        if grp == "stats":
            x, edge, below = stat_x[name[3:]], top_edge, True
        elif grp == "cards":
            x, edge, below = bar_x, bottom_edge, False
        elif grp == "upgrade":
            x, edge, below = sel_x, bottom_edge, False
        else:
            x, edge, below = nw_x, HUD_BOTTOM_Y + nw_h / 2 + TIP_GAP, False
        tooltip(coll, group, M, name, title, lines, x, edge, widths[grp], below)


# ------------------------------------------------------------------------------------------
# Export / preview
# ------------------------------------------------------------------------------------------
def export(colls, filename, animations=False):
    bpy.ops.object.select_all(action="DESELECT")
    for coll in colls:
        for o in coll.all_objects:
            o.select_set(True)
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.context.scene.frame_set(0)
    kw = dict(export_animations=animations)
    if animations:
        kw.update(export_animation_mode="NLA_TRACKS", export_force_sampling=True, export_frame_step=1)
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT_DIR, filename), export_format="GLB", use_selection=True,
                              export_apply=not animations, export_yup=True, export_materials="EXPORT",
                              export_image_format="JPEG", export_jpeg_quality=88, export_extras=False,
                              export_lights=False, export_cameras=False, **kw)
    print("exported", filename)


def setup_preview():
    scn = bpy.context.scene
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scn.render.engine = eng
            break
        except TypeError:
            pass
    try:
        scn.eevee.taa_render_samples = 32
        scn.eevee.use_shadows = True
    except AttributeError:
        pass
    world = bpy.data.worlds.new("Sky")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (*srgb_to_lin(hexc("9fc3e0")), 1)
    bg.inputs["Strength"].default_value = 0.9
    scn.world = world
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy = 3.5
    sun.data.color = srgb_to_lin(hexc("fff0d6"))
    sun.data.angle = math.radians(3)
    sun.rotation_euler = (math.radians(40), math.radians(10), math.radians(150))
    scn.collection.objects.link(sun)
    return scn


def place(scn, coll, loc, rot_z=0.0, scale=1.0, name=None):
    inst = bpy.data.objects.new(name or ("inst_" + coll.name), None)
    inst.instance_type = "COLLECTION"
    inst.instance_collection = coll
    inst.location = loc
    inst.rotation_euler = (0, 0, math.radians(rot_z))
    inst.scale = (scale, scale, scale)
    scn.collection.objects.link(inst)
    return inst


def render(scn, path, cam_loc, cam_rot, fov=25.0, res=(1280, 720), ortho=None):
    cam_data = bpy.data.cameras.new("PreviewCam")
    cam_data.sensor_fit = "VERTICAL"
    if ortho:
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = ortho
    else:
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


def render_focus(scn, colls, names):
    """4 close-ups (azimuth 35/125/215/305 deg, 22 deg up) of each named object and its children, in its collection
    placed at the origin (the Map collection keeps its surroundings for context)."""
    placed = set()
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            print("focus: no object", name)
            continue
        coll = next(c for c in colls.values() if obj.name in c.all_objects)
        if coll.name not in placed:
            place(scn, coll, (0, 0, 0))
            placed.add(coll.name)
        bpy.context.view_layer.update()
        pts = []
        for o in [obj] + list(obj.children_recursive):
            if o.type == "MESH":
                pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
        if not pts:
            pts = [obj.matrix_world.translation]
        lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        center, size = (lo + hi) / 2, max((hi - lo).length, 0.3)
        fov = 35.0
        dist = size * 0.62 / math.tan(math.radians(fov / 2))
        for k, az in enumerate((35, 125, 215, 305)):
            d = Vector((math.cos(math.radians(az)) * math.cos(math.radians(22)),
                        math.sin(math.radians(az)) * math.cos(math.radians(22)), math.sin(math.radians(22))))
            loc = center + d * dist
            rot = (-d).to_track_quat("-Z", "Y").to_euler()
            render(scn, os.path.join(PREVIEW_DIR, f"focus_{name}_{k}.png"), loc, [math.degrees(a) for a in rot],
                   fov=fov, res=(900, 700))


# Unity main camera (keep in sync with the scene builder)
CAM_POS = (0.0, 18.5, -15.8)
CAM_PITCH = 52.0
CAM_FOV = 40.0


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    scn.render.fps = FPS
    random.seed(1)
    digits = render_digit_atlas()
    render_font_atlas()
    M = build_materials()
    colls = {}
    colls["Map"] = build_map(M)
    colls["Tile"] = build_tile(M)
    colls["TileHighlight"], colls["RangeRing"] = build_highlight(M)
    colls.update(build_towers(M))
    colls["Projectiles"] = build_projectiles(M)
    colls["Hud"] = build_hud(M, digits)
    colls["Runner"] = build_runner(M)
    colls["Tank"] = build_tank(M)
    colls["Cactus"] = build_cactus(M)
    colls["NeedleFlag"] = build_needle_flag(M)

    # one file: meshes, materials and textures shared between the models are stored once (and the Unity importer can
    # deduplicate the rest). Animations: one per NLA track name (RunnerWalk, TankWalk, CactusWalk, FlagWave).
    export(list(colls.values()), "TowerDefenseModels.glb", animations=True)
    bpy.ops.wm.save_as_mainfile(filepath=BLEND_PATH, compress=True)

    if PREVIEW_DIR and FOCUS:
        os.makedirs(PREVIEW_DIR, exist_ok=True)
        scn = setup_preview()
        for c in colls.values():
            bpy.context.view_layer.layer_collection.children[c.name].exclude = True
        place_keep_flags(scn, colls["NeedleFlag"])
        render_focus(scn, colls, FOCUS)
    elif PREVIEW_DIR:
        os.makedirs(PREVIEW_DIR, exist_ok=True)
        scn = setup_preview()
        for c in colls.values():
            bpy.context.view_layer.layer_collection.children[c.name].exclude = True
        place(scn, colls["Map"], (0, 0, 0))
        place_keep_flags(scn, colls["NeedleFlag"])
        for name in BURN_FIRE:   # the burn flames only show while an enemy burns
            bpy.data.objects[name + "Fire"].hide_render = True
        free =[(c, r) for c in range(COLS) for r in range(ROWS) if (c, r) not in path_cells()]
        for c, r in free:
            x, z = cell_center(c, r)
            place(scn, colls["Tile"], U(x, 0, z))
        demo_towers = [("ArrowTower", 3, 4, 0), ("ArrowTower", 1, 2, 1), ("CannonTower", 5, 3, 0), ("CannonTower", 7, 4, 2),
                       ("FlameTower", 3, 0, 0), ("FlameTower", 8, 5, 1), ("ArrowTower", 10, 3, 2)]
        for name, c, r, lvl in demo_towers:
            x, z = cell_center(c, r)
            place(scn, colls[name], U(x, 0, z), rot_z=(c * 37) % 360)
        hx, hz = cell_center(4, 4)
        place(scn, colls["TileHighlight"], U(hx, 0, hz))
        for k, t in enumerate((0.15, 0.3, 0.42, 0.55, 0.7)):
            # positions along the road
            seg = PATH_PTS
            total = sum(math.dist(a, b) for a, b in zip(seg, seg[1:]))
            d = t * total
            for a, b in zip(seg, seg[1:]):
                L = math.dist(a, b)
                if d <= L:
                    p = (a[0] + (b[0] - a[0]) * d / L, a[1] + (b[1] - a[1]) * d / L)
                    yaw = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1]))
                    break
                d -= L
            place(scn, colls["Tank" if k == 2 else "Runner"], U(p[0], 0, p[1]), rot_z=180 + yaw)
        # main camera (Unity -> Blender): looking along Unity +z, pitched down
        cx, cy, cz = U(*CAM_POS)
        render(scn, os.path.join(PREVIEW_DIR, "main.png"), (cx, cy, cz), (90 - CAM_PITCH, 0, 180), fov=CAM_FOV)
        render(scn, os.path.join(PREVIEW_DIR, "towers.png"), U(-1.5, 3.2, -5.0), (72, 0, 200), fov=40)
        # unit / tower close-ups far away
        for k, name in enumerate(("ArrowTower", "CannonTower", "FlameTower")):
            place(scn, colls[name], (k * 2.0, -300, 0), rot_z=180)
        render(scn, os.path.join(PREVIEW_DIR, "tower_models.png"), (2.0, -307.5, 2.6), (82, 0, 0), fov=30, res=(1280, 640))
        place(scn, colls["Runner"], (0, -400, 0), rot_z=-25)
        place(scn, colls["Tank"], (1.4, -400, 0), rot_z=-25)
        place(scn, colls["Cactus"], (-1.1, -400, 0), rot_z=-15)
        render(scn, os.path.join(PREVIEW_DIR, "enemies.png"), (0.2, -405.5, 1.2), (85, 0, 0), fov=35, res=(1100, 700))
        render(scn, os.path.join(PREVIEW_DIR, "klaus.png"), (-1.1, -401.6, 0.55), (85, 0, 0), fov=30, res=(600, 600))
        # HUD (front = -Y)
        place(scn, colls["Hud"], (0, -500, 0))
        tips = list(bpy.data.objects["Tooltips"].children)
        for t in tips:   # hidden in the game until hovered
            for o in [t] + list(t.children):
                o.hide_render = True
        render(scn, os.path.join(PREVIEW_DIR, "hud.png"), (0, -505, 0), (90, 0, 0), res=(1600, 900), ortho=2.0)
        # tooltips share their places: one render per set that does not overlap
        for k, shown in enumerate((("TipGold", "TipWave", "TipArrow", "TipUpgradeArrow2", "TipSkip"),
                                   ("TipLives", "TipScore", "TipCannon", "TipUpgradeMax"),
                                   ("TipFlame", "TipUpgradeFlame3"), ("TipSell",))):
            for t in tips:
                for o in [t] + list(t.children):
                    o.hide_render = t.name not in shown
            render(scn, os.path.join(PREVIEW_DIR, f"hud_tips{k}.png"), (0, -505, 0), (90, 0, 0), res=(1600, 900), ortho=2.0)


main()
