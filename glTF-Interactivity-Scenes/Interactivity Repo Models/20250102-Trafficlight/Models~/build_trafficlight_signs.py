"""Road-works info signs for the TrafficLight interactivity sample (one sign in front of each traffic light).

Run headless (Blender 4.5):
  blender --background --factory-startup --python build_trafficlight_signs.py [-- --preview <dir>] [--skip-html] [--no-export]

Reads   source/logo_needle_lockup.svg    (Needle lockup: color symbol + wordmark, from the brand guide)
Writes  textures/sign_atlas.png          (both printed sign faces + barrier stripes + colour cells, HTML via headless Edge)
        ../TrafficLight_Signs.glb        (static: 2 signs, 1 material "Sign", 1 texture; placed at the scene origin)

The two traffic lights in TrafficLight.unity (both rotated 180 deg around Y):
  "trafficlight"     Unity (1.309, 0, -0.659)  graph: one click runs red -> yellow -> green -> off (1 s steps),
                                               a Throttle (glTF, 3.05 s) blocks further clicks while it runs
  "trafficlight (1)" Unity (-0.659, 0, -0.659) graph: every click switches to the next phase (red, yellow, green, off)
Note: trafficlight.glb's root node "Empty" has its own -90 deg Y rotation, but in Unity that root IS the prefab root,
so the scene's 180 deg rotation override replaces it. Result in the scene: lenses and click button face world +Z,
each cart spans x pole+-0.63, z pole-0.95 .. pole+0.28. Each sign stands straight in front of its light (+Z) and faces
+Z; the board stays below ~1.15 m, under the button (~1.77 m).
Coordinates: Blender (x, y, z) -> Unity (-x, z, -y).
"""
import bpy, bmesh, math, os, sys, subprocess
import numpy as np
from mathutils import Vector, Matrix

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO_SVG = os.path.join(HERE, "source", "logo_needle_lockup.svg")
TEX_DIR = os.path.join(HERE, "textures")
ATLAS_PNG = os.path.join(TEX_DIR, "sign_atlas.png")
OUT_GLB = os.path.join(HERE, "..", "TrafficLight_Signs.glb")
LIGHT_GLB = os.path.join(HERE, "..", "trafficlight.glb")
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
    "page": "#F0F4EF", "panel": "#FFFFFF", "info": "#DBEBE1",
    "ink": "#1A1A1A", "ink2": "#4A4E4A", "muted": "#767A76",
    "border": "#D9E2D7", "charcoal": "#2B282A", "charcoal_light": "#40393B",
}
GRAD = ("#62D399", "#D7DB0A")
LIGHT = {"red": "#F2382E", "yellow": "#FDB813", "green": "#5CC421", "off": "#3B3638", "button": "#5B6BD8"}

# ---------------------------------------------------------------- scene placement (Unity space)
TRAFFIC_LIGHTS = {  # name in the glb -> (pole position x, z)
    "Sign_AutoCycle": (1.3094774, -0.65851915),
    "Sign_StepByStep": (-0.6585227, -0.65852356),
}
SIGN_OFFSET = (0.0, 0.95)    # sign centre relative to the pole (Unity dx, dz): in front of the lights (+Z)
SIGN_YAW = 0.0               # board normal: +Z turned this many degrees towards +X
CAM_POS = (4.18, 2.04, -8.22)
CAM_ROT = (0.0063909306, 0.19873211, 0.00833051, -0.97999763)  # Unity quaternion x, y, z, w
CAM_FOV = 60.0

# ---------------------------------------------------------------- sign dimensions (metres)
BOARD_W, BOARD_H, BOARD_T = 1.10, 1.10 * 2 / 3, 0.024
BOARD_Z0 = 0.40            # bottom edge of the board
BAR_W, BAR_H, BAR_T = 1.10, 0.11, 0.02
BAR_Z0 = 0.17
POST_X, POST_R, POST_TOP = 0.44, 0.022, BOARD_Z0 + BOARD_H + 0.03
FOOT = (0.30, 0.44, 0.075)  # rubber foot plate w, d, h

# ---------------------------------------------------------------- atlas layout (pixels, y down)
AW, AH = 1024, 2048
FACE_PX = (AW, round(AW * BOARD_H / BOARD_W))          # 1024 x 683 (3:2)
FACE_Y = {"Sign_AutoCycle": 0, "Sign_StepByStep": FACE_PX[1]}
BAR_Y = 2 * FACE_PX[1] + 10
BAR_PX = (AW, round(AW * BAR_H / BAR_W))               # 1024 x 125
CELL_Y, CELL = BAR_Y + BAR_PX[1] + 16, 64
CELLS = ["board_back", "metal", "metal_dark", "rubber", "clamp", "white"]
CELL_COL = {"board_back": "#C9CDD0", "metal": "#B7BDC2", "metal_dark": "#7D848A", "rubber": "#2A2627",
            "clamp": "#4A4E52", "white": "#F4F4F2"}


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def px_uv(x, y):
    return (x / AW, 1.0 - y / AH)


def cell_uv(name):
    i = CELLS.index(name)
    return px_uv(i * CELL * 2 + CELL / 2, CELL_Y + CELL / 2)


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


def face_html(title, body, y):
    W, H = FACE_PX
    return f'''<div class="face" style="top:{y}px;width:{W}px;height:{H}px">
  <div class="rim"></div>
  <div class="eyebrow"><div class="btn"></div>Press the button on the pole</div>
  <div class="title">{title}</div>
  <div class="body">{body}</div>
  <img class="logo" src="{os.path.basename(LOGO_SVG)}">
</div>'''


def build_atlas_png():
    font_url = "file:///" + NUNITO.replace("\\", "/")
    faces = face_html("Automatic cycle", "One press runs through all light phases on its own.",
                      FACE_Y["Sign_AutoCycle"])
    faces += face_html("Step by step", "Every press switches to the next light phase.", FACE_Y["Sign_StepByStep"])
    cells = "".join(f'<div class="cell" style="left:{i * CELL * 2}px;background:{CELL_COL[n]}"></div>'
                    for i, n in enumerate(CELLS))
    html = f'''<!DOCTYPE html><html><head><style>
@font-face {{ font-family: "Nunito Sans"; src: url("{font_url}"); font-weight: 200 1000; }}
html, body {{ margin: 0; padding: 0; width: {AW}px; height: {AH}px; background: {CELL_COL["white"]}; overflow: hidden;
             font-family: "Nunito Sans"; }}
.face {{ position: absolute; left: 0; background: {C["panel"]}; overflow: hidden; }}
.rim {{ position: absolute; inset: 16px; border: 12px solid {C["charcoal"]}; border-radius: 34px; }}
.eyebrow {{ position: absolute; left: 76px; top: 100px; display: flex; align-items: center; gap: 18px; font-weight: 800;
           font-size: 34px; letter-spacing: 0.16em; text-transform: uppercase; color: {C["ink2"]}; }}
.btn {{ width: 34px; height: 34px; border-radius: 50%; background: {LIGHT["button"]};
        box-shadow: 0 0 0 7px {C["info"]}; }}
.title {{ position: absolute; left: 70px; top: 168px; font-weight: 900; font-size: 112px; line-height: 1.05;
         letter-spacing: -0.01em; color: {C["ink"]}; white-space: nowrap; }}
.body {{ position: absolute; left: 76px; right: 76px; top: 336px; font-weight: 700; font-size: 54px; line-height: 1.25;
        color: {C["ink2"]}; }}
.logo {{ position: absolute; right: 66px; bottom: 50px; height: 50px; }}
.bar {{ position: absolute; left: 0; top: {BAR_Y}px; width: {BAR_PX[0]}px; height: {BAR_PX[1]}px;
        background: repeating-linear-gradient(-45deg, #D7262E 0 56px, #FFFFFF 56px 112px); }}
.cell {{ position: absolute; top: {CELL_Y}px; width: {CELL * 2}px; height: {CELL}px; }}
</style></head><body>
{faces}
<div class="bar"></div>
{cells}
</body></html>'''
    render_html(html, AW, AH, ATLAS_PNG)


# ---------------------------------------------------------------- mesh building
class MB:
    def __init__(self):
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.new("UVMap")

    def face(self, verts, uvs, smooth=False):
        f = self.bm.faces.new([self.bm.verts.new(v) for v in verts])
        for loop, uv in zip(f.loops, uvs):
            loop[self.uv].uv = uv
        f.smooth = smooth
        return f

    def box(self, m, size, uv_front=None, uv_other=(0.5, 0.5), bevel=0.0):
        """Box of `size` (x, y, z) transformed by Matrix m. uv_front(x01, z01) maps the -Y face (the printed front)."""
        tmp = bmesh.new()
        bmesh.ops.create_cube(tmp, size=1.0)
        for v in tmp.verts:
            v.co = Vector((v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]))
        if bevel > 0:
            bmesh.ops.bevel(tmp, geom=list(tmp.edges), offset=bevel, segments=2, affect="EDGES", profile=0.5,
                            clamp_overlap=True)
        tmp.normal_update()
        for f in tmp.faces:
            front = uv_front is not None and f.normal.y < -0.99 and \
                all(abs(v.co.y + size[1] / 2) < 1e-5 for v in f.verts)
            uvs = [uv_front(v.co.x / size[0] + 0.5, v.co.z / size[2] + 0.5) if front else uv_other for v in f.verts]
            self.face([m @ v.co for v in f.verts], uvs, smooth=bevel > 0 and not front)
        tmp.free()

    def cylinder(self, m, r, z0, z1, uv, segs=16):
        ring0 = [m @ Vector((r * math.cos(2 * math.pi * k / segs), r * math.sin(2 * math.pi * k / segs), z0))
                 for k in range(segs)]
        ring1 = [m @ Vector((r * math.cos(2 * math.pi * k / segs), r * math.sin(2 * math.pi * k / segs), z1))
                 for k in range(segs)]
        for k in range(segs):
            k2 = (k + 1) % segs
            self.face([ring0[k], ring0[k2], ring1[k2], ring1[k]], [uv] * 4, smooth=True)
        self.face(ring1, [uv] * segs)

    def to_object(self, name, mat):
        me = bpy.data.meshes.new(name)
        bmesh.ops.remove_doubles(self.bm, verts=self.bm.verts, dist=1e-6)
        self.bm.normal_update()
        self.bm.to_mesh(me)
        self.bm.free()
        me.materials.append(mat)
        me.set_sharp_from_angle(angle=math.radians(35))
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        return ob


def unity_to_blender(v):
    return Vector((-v[0], -v[2], v[1]))


def camera_forward_unity():
    x, y, z, w = CAM_ROT
    # rotate (0, 0, 1) by the quaternion
    fx = 2 * (x * z + w * y)
    fy = 2 * (y * z - w * x)
    fz = 1 - 2 * (x * x + y * y)
    return Vector((fx, fy, fz))


def sign_normal():
    """Blender-space direction the printed front faces."""
    a = math.radians(SIGN_YAW)
    return unity_to_blender((math.sin(a), 0.0, math.cos(a)))


def build_sign(name, mat):
    px, pz = TRAFFIC_LIGHTS[name]
    pos = unity_to_blender((px + SIGN_OFFSET[0], 0.0, pz + SIGN_OFFSET[1]))
    f = sign_normal()
    ang = math.atan2(f.x, -f.y)  # Rz(ang) @ (0,-1,0) == f
    m = Matrix.Translation(pos) @ Matrix.Rotation(ang, 4, "Z")

    fy = FACE_Y[name]
    face_uv = lambda u, v: px_uv(u * FACE_PX[0], fy + (1 - v) * FACE_PX[1])
    bar_uv = lambda u, v: px_uv(u * BAR_PX[0], BAR_Y + (1 - v) * BAR_PX[1])
    mb = MB()
    # printed board and red/white barrier plank in front of the posts
    mb.box(m @ Matrix.Translation((0, -POST_R - BOARD_T / 2, BOARD_Z0 + BOARD_H / 2)), (BOARD_W, BOARD_T, BOARD_H),
           uv_front=face_uv, uv_other=cell_uv("board_back"), bevel=0.004)
    mb.box(m @ Matrix.Translation((0, -POST_R - BAR_T / 2, BAR_Z0 + BAR_H / 2)), (BAR_W, BAR_T, BAR_H),
           uv_front=bar_uv, uv_other=cell_uv("white"), bevel=0.003)
    for sx in (-1, 1):
        x = sx * POST_X
        mb.cylinder(m @ Matrix.Translation((x, 0, 0)), POST_R, FOOT[2] * 0.5, POST_TOP, cell_uv("metal"))
        mb.box(m @ Matrix.Translation((x, 0, FOOT[2] / 2)), FOOT, uv_other=cell_uv("rubber"), bevel=0.018)
        mb.box(m @ Matrix.Translation((x, 0, FOOT[2] + 0.012)), (0.07, 0.07, 0.024), uv_other=cell_uv("metal_dark"),
               bevel=0.004)
        for z in (BOARD_Z0 + 0.08, BOARD_Z0 + BOARD_H - 0.08, BAR_Z0 + BAR_H / 2):  # clamps around the post
            mb.box(m @ Matrix.Translation((x, -0.004, z)), (0.06, 0.05, 0.035), uv_other=cell_uv("clamp"), bevel=0.004)
    return mb.to_object(name, mat)


def make_material():
    img = bpy.data.images.load(ATLAS_PNG)
    img.name = "sign_atlas"
    m = bpy.data.materials.new("Sign")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = 0.55
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "EXTEND"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return m


def export_glb(path, objects):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objects:
        o.select_set(True)
    bpy.ops.export_scene.gltf(filepath=os.path.abspath(path), export_format="GLB", export_yup=True,
                              use_selection=True, export_apply=False, export_animations=False,
                              export_image_format="AUTO", export_extras=False, export_lights=False,
                              export_cameras=False)
    print("exported", os.path.abspath(path), os.path.getsize(path))


# ---------------------------------------------------------------- preview (camera = Unity Main Camera)
def preview(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    scn = bpy.context.scene
    for name, (px, pz) in TRAFFIC_LIGHTS.items():
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=os.path.abspath(LIGHT_GLB))
        roots = [o for o in set(bpy.data.objects) - before if o.parent is None]
        e = bpy.data.objects.new("light_" + name, None)
        scn.collection.objects.link(e)
        for r in roots:
            r.parent = e
            r.rotation_mode = "XYZ"
            r.rotation_euler = (0, 0, 0)  # as in Unity: the scene's 180 deg override replaces the root's own rotation
        e.location = unity_to_blender((px, 0, pz))
        e.rotation_euler = (0, 0, math.pi)
    ground = bpy.data.meshes.new("ground")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=12)
    bm.to_mesh(ground)
    bm.free()
    g = bpy.data.objects.new("ground", ground)
    scn.collection.objects.link(g)
    gm = bpy.data.materials.new("ground")
    gm.use_nodes = True
    next(n for n in gm.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1)
    ground.materials.append(gm)

    cam = bpy.data.cameras.new("cam")
    cam.sensor_fit = "VERTICAL"
    cam.angle_y = math.radians(CAM_FOV)
    co = bpy.data.objects.new("cam", cam)
    scn.collection.objects.link(co)
    scn.camera = co
    fwd = unity_to_blender(camera_forward_unity()).normalized()
    up = Vector((0, 0, 1))
    zax = -fwd
    xax = up.cross(zax).normalized()
    yax = zax.cross(xax)
    co.matrix_world = Matrix.Translation(unity_to_blender(CAM_POS)) @ Matrix((xax, yax, zax)).transposed().to_4x4()

    w = bpy.data.worlds.new("w")
    scn.world = w
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (0.75, 0.8, 0.85, 1)
    w.node_tree.nodes["Background"].inputs[1].default_value = 0.8
    sun = bpy.data.lights.new("sun", "SUN")
    sun.energy = 3.5
    so = bpy.data.objects.new("sun", sun)
    so.rotation_euler = (math.radians(50), 0, math.radians(-150))
    scn.collection.objects.link(so)
    scn.view_settings.view_transform = "Standard"
    try:
        scn.render.engine = "BLENDER_EEVEE_NEXT"
    except TypeError:
        pass
    scn.render.resolution_x, scn.render.resolution_y = 1600, 900
    scn.render.filepath = os.path.join(out_dir, "trafficlight_signs.png")
    bpy.ops.render.render(write_still=True)
    # the side the lights and buttons face (+Z)
    tgt = unity_to_blender((0.33, 1.4, -0.3))
    eye = unity_to_blender((-2.2, 2.3, 6.5))
    zax = (eye - tgt).normalized()
    xax = up.cross(zax).normalized()
    co.matrix_world = Matrix.Translation(eye) @ Matrix((xax, zax.cross(xax), zax)).transposed().to_4x4()
    scn.render.filepath = os.path.join(out_dir, "trafficlight_signs_front.png")
    bpy.ops.render.render(write_still=True)
    # close-ups straight onto each sign
    cam.angle_y = math.radians(30)
    for name, (px, pz) in TRAFFIC_LIGHTS.items():
        tgt = unity_to_blender((px + SIGN_OFFSET[0], BOARD_Z0 + BOARD_H / 2, pz + SIGN_OFFSET[1]))
        eye = tgt + sign_normal() * 1.9
        eye.z = tgt.z + 0.1
        zax = (eye - tgt).normalized()
        xax = up.cross(zax).normalized()
        co.matrix_world = Matrix.Translation(eye) @ Matrix((xax, zax.cross(xax), zax)).transposed().to_4x4()
        scn.render.filepath = os.path.join(out_dir, f"close_{name}.png")
        bpy.ops.render.render(write_still=True)
    # top-down check of the clearances to the carts
    cam.type = "ORTHO"
    cam.ortho_scale = 5.0
    c = unity_to_blender((0.33, 0, -0.2))
    co.matrix_world = Matrix.Translation((c.x, c.y, 10))
    scn.render.filepath = os.path.join(out_dir, "top.png")
    bpy.ops.render.render(write_still=True)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not SKIP_HTML:
        build_atlas_png()
    mat = make_material()
    signs = [build_sign(n, mat) for n in TRAFFIC_LIGHTS]
    if not NO_EXPORT:
        export_glb(OUT_GLB, signs)
    if PREVIEW_DIR:
        preview(PREVIEW_DIR)


main()
