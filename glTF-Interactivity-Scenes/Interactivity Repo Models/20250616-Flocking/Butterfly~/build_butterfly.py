"""
Procedurally builds the low-poly butterfly used by the Flocking sample and exports it as glb.

Run headless (tested with Blender 4.5):
    blender --background --factory-startup --python build_butterfly.py

Outputs (relative to this script):
    ../Butterfly.glb   - model + 3 looping flap animations (NLA tracks "Flutter_A/B/C")
    Butterfly.blend    - source file for manual tweaking

Blender axes: -Y = forward (head), Z = up, so +X is the butterfly's own left side.
Hierarchy: Butterfly (empty, bobs up/down) -> Body, WingL, WingR (wings pivot at the wing root).
"""
import math
import os

import bmesh
import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
GLB_PATH = os.path.normpath(os.path.join(HERE, "..", "Butterfly.glb"))
BLEND_PATH = os.path.join(HERE, "Butterfly.blend")
FPS = 60

# ---------------------------------------------------------------------------------------------
# Wing outline in polar coordinates around the wing root.
# u = outward (span), v = forward. phi = atan2(v, u) in degrees.
# ---------------------------------------------------------------------------------------------
FORE = dict(c=24.0, w=64.0, L=0.095, p=2.4, q=0.55)   # forewing lobe
HIND = dict(c=-46.0, w=62.0, L=0.068, p=2.0, q=0.60)  # hindwing lobe
PHI_MIN, PHI_MAX = -104.0, 86.0


def lobe(phi, d):
    t = np.clip(np.abs((phi - d["c"]) / d["w"]), 0.0, 1.0)
    return d["L"] * np.power(1.0 - np.power(t, d["p"]), d["q"])


def wing_radius(phi):
    return np.maximum(np.maximum(lobe(phi, FORE), lobe(phi, HIND)), 0.004)


def outline(n=56):
    phis = np.linspace(PHI_MIN, PHI_MAX, n)
    r = wing_radius(phis)
    a = np.radians(phis)
    return np.stack([r * np.cos(a), r * np.sin(a)], axis=1)


PTS = outline()
U_MIN, V_MIN = PTS[:, 0].min() - 0.002, PTS[:, 1].min() - 0.002
U_MAX, V_MAX = PTS[:, 0].max() + 0.002, PTS[:, 1].max() + 0.002
SIZE = max(U_MAX - U_MIN, V_MAX - V_MIN)


def to_uv(u, v):
    return ((u - U_MIN) / SIZE, (v - V_MIN) / SIZE)


# ---------------------------------------------------------------------------------------------
# Wing texture (monarch-like: orange cells, black veins and border, white border spots)
# ---------------------------------------------------------------------------------------------
def make_wing_texture(res=512):
    s = (np.arange(res) + 0.5) / res
    U, V = np.meshgrid(U_MIN + s * SIZE, V_MIN + s * SIZE)  # rows = v, cols = u
    r = np.hypot(U, V)
    phi = np.degrees(np.arctan2(V, U))
    R = wing_radius(phi)
    rel = r / R
    rf, rh = lobe(phi, FORE), lobe(phi, HIND)
    in_fore = rf >= rh

    orange_in = np.array([0.80, 0.27, 0.02])
    orange_out = np.array([0.98, 0.55, 0.08])
    black = np.array([0.03, 0.025, 0.02])
    white = np.array([0.97, 0.95, 0.88])

    k = np.clip(rel, 0, 1)[..., None]
    col = orange_in * (1 - k) + orange_out * k
    dark = np.zeros(U.shape, bool)

    # veins radiating from the root, thicker near the root
    vein_step = 11.0
    ang_dist = np.abs(((phi + 3.0) / vein_step - np.round((phi + 3.0) / vein_step))) * vein_step
    vein_w = 0.00055 + 0.0007 * (1 - k[..., 0])
    dark |= (np.radians(ang_dist) * r < vein_w) & (rel > 0.10)
    # discal cell arc on both lobes
    dark |= (np.abs(rel - 0.50) < 0.011) & (phi > -80) & (phi < 60)
    # forewing trailing edge visible over the hindwing
    dark |= (~in_fore) & (np.abs(r - rf) < 0.0010) & (rf > 0.01)
    # dark wing base
    dark |= rel < 0.09
    # black apex on the forewing tip
    dark |= in_fore & (phi > 34) & (rel > 0.72)
    # black border
    border = rel > 0.86
    dark |= border

    col[dark] = black

    # white spots: two rows inside the border + a few in the apex
    spots = np.zeros(U.shape, bool)
    for row_rel, step, rad in ((0.935, 6.0, 0.0017), (0.895, 8.0, 0.0013)):
        off = step * 0.5 if row_rel < 0.92 else 0.0
        a = np.round((phi - off) / step) * step + off
        cr = row_rel * wing_radius(a)
        cu, cv = cr * np.cos(np.radians(a)), cr * np.sin(np.radians(a))
        spots |= np.hypot(U - cu, V - cv) < rad
    for a_deg, rr, rad in ((42, 0.80, 0.0028), (52, 0.78, 0.0024), (62, 0.76, 0.0020)):
        cr = rr * wing_radius(np.array(a_deg, float))
        cu, cv = cr * math.cos(math.radians(a_deg)), cr * math.sin(math.radians(a_deg))
        spots |= np.hypot(U - cu, V - cv) < rad
    col[spots & (rel < 0.975) & (rel > 0.6)] = white

    # anything outside the outline: black (prevents color bleeding at the silhouette)
    col[rel > 1.0] = black

    rgba = np.concatenate([col, np.ones(U.shape + (1,))], axis=-1).astype(np.float32)
    img = bpy.data.images.new("ButterflyWing", res, res, alpha=False)
    img.pixels.foreach_set(rgba.ravel())  # rows bottom-to-top == v ascending, matches meshgrid
    img.file_format = "PNG"
    img.pack()
    return img


# ---------------------------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------------------------
def principled(mat):
    return next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")


def make_wing_material(img):
    mat = bpy.data.materials.new("ButterflyWing")
    mat.use_nodes = True
    mat.use_backface_culling = False
    bsdf = principled(mat)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.interpolation = "Linear"
    mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.65
    bsdf.inputs["Metallic"].default_value = 0.0
    return mat


def make_body_material():
    mat = bpy.data.materials.new("ButterflyBody")
    mat.use_nodes = True
    bsdf = principled(mat)
    bsdf.inputs["Base Color"].default_value = (0.035, 0.03, 0.028, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.55
    return mat


# ---------------------------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------------------------
def make_wing(name, side, mat):
    """side = +1 for the wing on +X, -1 for the wing on -X."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    root = bm.verts.new((0.0, 0.0, 0.0))
    ring = [bm.verts.new((side * u, -v, 0.0)) for u, v in PTS]  # v forward -> -Y
    uvs = {root: to_uv(0.0, 0.0)}
    for vert, (u, v) in zip(ring, PTS):
        uvs[vert] = to_uv(u, v)
    for a, b in zip(ring[:-1], ring[1:]):
        verts = (root, a, b) if side < 0 else (root, b, a)  # keep +Z facing normals
        f = bm.faces.new(verts)
        for loop in f.loops:
            loop[uv_layer].uv = uvs[loop.vert]
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(mat)
    return obj


def add_ellipsoid(bm, center, radii, segs=10, rings=6):
    geom = bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=1.0)
    verts = geom["verts"]
    for v in verts:
        v.co.x = v.co.x * radii[0] + center[0]
        v.co.y = v.co.y * radii[1] + center[1]
        v.co.z = v.co.z * radii[2] + center[2]


def add_antenna(bm, side):
    base = np.array([side * 0.0018, -0.0205, 0.0035])
    tip = np.array([side * 0.0085, -0.0430, 0.0130])
    d = tip - base
    length = float(np.linalg.norm(d))
    geom = bmesh.ops.create_cone(bm, cap_ends=True, segments=5, radius1=0.00045, radius2=0.00035, depth=length)
    # cone is along Z, centered: align to d
    from mathutils import Vector
    rot = Vector((0, 0, 1)).rotation_difference(Vector(d.tolist())).to_matrix().to_4x4()
    center = (base + tip) * 0.5
    for v in geom["verts"]:
        v.co = rot @ v.co
        v.co.x += center[0]
        v.co.y += center[1]
        v.co.z += center[2]
    add_ellipsoid(bm, tip.tolist(), (0.0011, 0.0016, 0.0011), segs=6, rings=4)


def make_body(mat):
    mesh = bpy.data.meshes.new("Body")
    bm = bmesh.new()
    add_ellipsoid(bm, (0, -0.0155, 0.0010), (0.0040, 0.0042, 0.0038), segs=10, rings=6)  # head
    add_ellipsoid(bm, (0, -0.0030, 0.0005), (0.0050, 0.0100, 0.0048), segs=12, rings=8)  # thorax
    add_ellipsoid(bm, (0, 0.0215, -0.0012), (0.0036, 0.0190, 0.0034), segs=10, rings=8)  # abdomen
    add_antenna(bm, 1)
    add_antenna(bm, -1)
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new("Body", mesh)
    obj.data.materials.append(mat)
    return obj


# ---------------------------------------------------------------------------------------------
# Animation: one flap cycle per NLA track. Wings rotate around the body axis (Y).
# up angle a: +X wing rot_y = -a, -X wing rot_y = +a.
# ---------------------------------------------------------------------------------------------
VARIANTS = [
    # name, cycle length (frames @60fps), down angle, up angle, bob height
    ("Flutter_A", 18, -28.0, 68.0, 0.0045),
    ("Flutter_B", 22, -22.0, 74.0, 0.0055),
    ("Flutter_C", 15, -30.0, 62.0, 0.0040),
]


def key_cycle(obj, action_name, keys, data_path, index):
    """keys: list of (frame, value). Creates a dedicated action for obj and pushes it to an NLA track."""
    obj.animation_data_create()
    act = bpy.data.actions.new(f"{obj.name}_{action_name}")
    obj.animation_data.action = act
    for frame, value in keys:
        if data_path == "rotation_euler":
            obj.rotation_euler[index] = value
        else:
            obj.location[index] = value
        obj.keyframe_insert(data_path=data_path, index=index, frame=frame)
    # bezier with auto-clamped handles gives smooth ease in/out at the turning points
    try:
        fcurves = act.fcurves
    except AttributeError:  # Blender 5 layered actions
        fcurves = [fc for layer in act.layers for strip in layer.strips for cb in strip.channelbags for fc in cb.fcurves]
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
    track = obj.animation_data.nla_tracks.new()
    track.name = action_name
    strip = track.strips.new(action_name, int(keys[0][0]), act)
    strip.action_frame_start = keys[0][0]
    strip.action_frame_end = keys[-1][0]
    obj.animation_data.action = None
    return act


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = FPS

    img = make_wing_texture()
    img.filepath_raw = os.path.join(HERE, "ButterflyWing.png")
    img.save()  # keep a copy next to the .blend for reference (packed copy is what the glb uses)
    wing_mat = make_wing_material(img)
    body_mat = make_body_material()

    root = bpy.data.objects.new("Butterfly", None)
    root.empty_display_size = 0.05
    body = make_body(body_mat)
    wing_px = make_wing("WingL", 1, wing_mat)   # +X side
    wing_nx = make_wing("WingR", -1, wing_mat)  # -X side
    for o in (root, body, wing_px, wing_nx):
        scene.collection.objects.link(o)
    for o, x in ((body, 0.0), (wing_px, 0.0030), (wing_nx, -0.0030)):
        o.parent = root
        o.location = (x, -0.0040, 0.0025) if o is not body else (0, 0, 0)
    for w in (wing_px, wing_nx):
        w.rotation_mode = "XYZ"

    for name, length, down, up, bob in VARIANTS:
        mid = round(length * 0.55)  # upstroke a bit slower than the downstroke
        ang = [(0, down), (mid, up), (length, down)]
        key_cycle(wing_px, name, [(f, -math.radians(a)) for f, a in ang], "rotation_euler", 1)
        key_cycle(wing_nx, name, [(f, math.radians(a)) for f, a in ang], "rotation_euler", 1)
        # body rises on the downstroke and sinks on the upstroke
        key_cycle(root, name, [(0, bob), (mid, -bob), (length, bob)], "location", 2)
        for o in (wing_px, wing_nx):
            o.rotation_euler = (0, 0, 0)
        root.location = (0, 0, 0)

    scene.frame_start, scene.frame_end = 0, max(v[1] for v in VARIANTS)

    bpy.ops.wm.save_as_mainfile(filepath=BLEND_PATH, compress=True)
    bpy.ops.export_scene.gltf(
        filepath=GLB_PATH,
        export_format="GLB",
        export_animations=True,
        export_animation_mode="NLA_TRACKS",
        export_force_sampling=True,
        export_frame_step=1,
        export_apply=False,
        export_yup=True,
        export_texcoords=True,
        export_normals=True,
        export_materials="EXPORT",
        export_image_format="AUTO",
    )
    print("EXPORTED", GLB_PATH)


build()
