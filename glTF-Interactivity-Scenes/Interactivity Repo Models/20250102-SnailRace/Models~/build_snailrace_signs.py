"""Info boards for the SnailRace interactivity sample (one board in front of each track, under its GO! button).

Run headless (Blender 4.5):
  blender --background --factory-startup --python build_snailrace_signs.py [-- --skip-html] [--no-export]

Reads   source/logo_needle_lockup.svg    (Needle lockup: color symbol + wordmark, from the brand guide)
Writes  textures/sign_atlas.png          (three printed board faces + colour cells, HTML via headless Edge)
        ../SnailRace_Signs.glb           (static: 3 boards, 1 material "Sign", 1 texture; placed at the scene origin)

The three race tracks in SnailRace.unity (world space; each track is 8.5 m wide (x), runs along Z, the snails start
at z ~8 and move towards -Z, the GO! button sits at the start end, z ~12.6, the track ends at z 12.5):
  "Snail Race 04 (Random Flow)"          track centre x  0.545  math/random -> flow/switch -> one fixed snail per branch
  "Snail Race 03 (Event with Args)"      track centre x 10.045  event/send carries the snail, event/receive moves it
  "Snail Race 01 (Dynamic Pointer Set)"  track centre x 19.545  variable/set + math/rem pick the {nodeRef} of pointer/set
The tracks stand TRACK_PITCH apart. The Main Camera looks along -Z from far behind the start (FOV 15, pitch 60 deg):
screen right = world -X. Each board is just the printed plate, without posts or base: its top edge hangs at the front
edge of its track (z 12.5, just below the track surface at y 0.64), right under the GO! button, and the plate leans
back by LEAN deg so that it faces the camera. A board is modelled facing +X and then turned by YAW around Unity Y:
with -90 it faces +Z, its text runs towards -X and its top edge points towards -Z.
The track surface is at y 0.64. Coordinates: Blender (x, y, z) -> Unity (-x, z, -y).
"""
import bpy, bmesh, math, os, sys, subprocess
from mathutils import Vector, Matrix

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO_SVG = os.path.join(HERE, "source", "logo_needle_lockup.svg")
TEX_DIR = os.path.join(HERE, "textures")
ATLAS_PNG = os.path.join(TEX_DIR, "sign_atlas.png")
OUT_GLB = os.path.join(HERE, "..", "SnailRace_Signs.glb")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
NUNITO = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts",
                      "NunitoSans-VariableFont_YTLC,opsz,wdth,wght.ttf")

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
SKIP_HTML = "--skip-html" in argv
NO_EXPORT = "--no-export" in argv

# ---------------------------------------------------------------- brand palette (needle brand guide)
C = {
    "dark_green": "#74AF52", "green": "#99CC33", "light_green": "#D7DB0A",
    "page": "#F0F4EF", "panel": "#FFFFFF", "info": "#DBEBE1",
    "ink": "#1A1A1A", "ink2": "#4A4E4A", "muted": "#767A76",
    "border": "#D9E2D7", "charcoal": "#2B282A", "charcoal_light": "#40393B",
}

# ---------------------------------------------------------------- boards: content + placement (Unity space)
TRACK_X0, TRACK_PITCH = 0.545, 9.5   # centre x of the first track, distance between track centres
SIGNS = [  # glb node name, board centre x (= track centre), title, body, glTF nodes shown as chips
    ("Sign_RandomFlow", TRACK_X0, "Random flow",
     "A random number picks which snail moves. Every race has a new winner.",
     ["math/random", "flow/switch", "pointer/set"]),
    ("Sign_EventWithArgs", TRACK_X0 + TRACK_PITCH, "Custom event",
     "GO! sends an event that carries the snail to move. The snails take turns.",
     ["event/send", "event/receive", "pointer/set"]),
    ("Sign_DynamicPointer", TRACK_X0 + 2 * TRACK_PITCH, "Dynamic pointer",
     "A click counter picks the snail inside the pointer path. The snails take turns.",
     ["variable/set", "math/rem", "pointer/set", "/nodes/{nodeRef}/translation"]),
]
TOP_Y, TOP_Z = 0.62, 12.62  # centre of the board's top edge: track front edge is at z 12.5, surface at y 0.64
YAW = -90.0              # turn of the whole board around Unity Y (modelled facing +X)
LEAN = 60.0              # board tilt from vertical, top edge away from the camera (= camera pitch: faces it)
BOARD_W, BOARD_H, BOARD_T = 8.8, 5.5, 0.14

# ---------------------------------------------------------------- atlas layout (pixels, y down)
AW, AH = 1024, 2048
FACE_PX = (AW, round(AW * BOARD_H / BOARD_W))          # 1024 x 640 (1.6 : 1)
CELL_Y, CELL = 3 * FACE_PX[1] + 16, 64
CELLS = ["board_back", "white"]
CELL_COL = {"board_back": "#C9CDD0", "white": "#F4F4F2"}


def face_y(i):
    return i * FACE_PX[1]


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


def face_html(i, title, body, chips):
    """One printed face. The top strip (above the title) stays empty: the real GO! button overlaps it in the view."""
    W, H = FACE_PX
    chip_html = "".join(f'<span class="chip{" path" if c.startswith("/") else ""}">{c}</span>' for c in chips)
    return f'''<div class="face" style="top:{face_y(i)}px;width:{W}px;height:{H}px">
  <div class="rim"></div>
  <div class="title">{title}</div>
  <div class="body">{body}</div>
  <div class="nodes"><div class="caption">glTF nodes</div>{chip_html}</div>
  <img class="logo" src="{os.path.basename(LOGO_SVG)}">
</div>'''


def build_atlas_png():
    font_url = "file:///" + NUNITO.replace("\\", "/")
    faces = "".join(face_html(i, s[2], s[3], s[4]) for i, s in enumerate(SIGNS))
    cells = "".join(f'<div class="cell" style="left:{i * CELL * 2}px;background:{CELL_COL[n]}"></div>'
                    for i, n in enumerate(CELLS))
    html = f'''<!DOCTYPE html><html><head><style>
@font-face {{ font-family: "Nunito Sans"; src: url("{font_url}"); font-weight: 200 1000; }}
html, body {{ margin: 0; padding: 0; width: {AW}px; height: {AH}px; background: {CELL_COL["white"]}; overflow: hidden;
             font-family: "Nunito Sans"; }}
.face {{ position: absolute; left: 0; background: {C["panel"]}; overflow: hidden; }}
.rim {{ position: absolute; inset: 16px; border: 12px solid {C["charcoal"]}; border-radius: 34px; }}
.title {{ position: absolute; left: 68px; top: 132px; font-weight: 900; font-size: 106px; line-height: 1.05;
         letter-spacing: -0.01em; color: {C["ink"]}; white-space: nowrap; }}
.body {{ position: absolute; left: 74px; right: 70px; top: 266px; font-weight: 700; font-size: 47px; line-height: 1.24;
        color: {C["ink2"]}; }}
.nodes {{ position: absolute; left: 70px; right: 300px; top: 418px; display: flex; flex-wrap: wrap; gap: 12px 12px;
         align-items: center; }}
.caption {{ width: 100%; font-weight: 800; font-size: 27px; letter-spacing: 0.04em;
           color: {C["muted"]}; margin: 0 0 2px 4px; }}
.chip {{ font-family: Consolas, "Cascadia Mono", monospace; font-weight: 700; font-size: 29px; color: {C["ink"]};
        background: {C["info"]}; border-radius: 12px; padding: 5px 14px 6px; }}
.chip.path {{ background: transparent; border: 3px solid {C["info"]}; padding: 2px 11px 3px; color: {C["ink2"]}; }}
.logo {{ position: absolute; right: 64px; bottom: 50px; height: 50px; }}
.cell {{ position: absolute; top: {CELL_Y}px; width: {CELL * 2}px; height: {CELL}px; }}
</style></head><body>
{faces}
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

    def box(self, m, size, uv_front=None, uv_other=(0.5, 0.5), bevel=0.0, uv_top=None):
        """Box of `size` (x, y, z) transformed by Matrix m. uv_front(x01, z01) maps the -Y face (the printed front),
        uv_top (a single uv) colours the flat +Z face."""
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
            top = uv_top is not None and f.normal.z > 0.99
            uvs = [uv_front(v.co.x / size[0] + 0.5, v.co.z / size[2] + 0.5) if front else
                   (uv_top if top else uv_other) for v in f.verts]
            self.face([m @ v.co for v in f.verts], uvs, smooth=bevel > 0 and not front)
        tmp.free()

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


def build_sign(i, mat):
    name, sign_x = SIGNS[i][0], SIGNS[i][1]
    lean = math.radians(LEAN)
    s, c = math.sin(lean), math.cos(lean)
    # board frame in Blender space: local X = text right = Unity +Z, local -Y = printed front = Unity (cos, sin, 0)
    rot = Matrix(((0.0, c, s), (-1.0, 0.0, 0.0), (0.0, -s, c))).to_4x4()
    # modelled with the top edge at the local origin (Unity x 0), the plate hangs down towards +X before YAW
    centre = unity_to_blender((BOARD_H / 2 * s, TOP_Y - BOARD_H / 2 * c, 0.0))
    m = Matrix.Translation(centre) @ rot

    fy = face_y(i)
    face_uv = lambda u, v: px_uv(u * FACE_PX[0], fy + (1 - v) * FACE_PX[1])
    mb = MB()
    mb.box(m, (BOARD_W, BOARD_T, BOARD_H), uv_front=face_uv, uv_other=cell_uv("board_back"), bevel=0.02)
    # Unity rotation by YAW around Y == Blender rotation by -YAW around Z
    place = Matrix.Translation(unity_to_blender((sign_x, 0.0, TOP_Z))) @ Matrix.Rotation(math.radians(-YAW), 4, "Z")
    bmesh.ops.transform(mb.bm, matrix=place, verts=mb.bm.verts)
    return mb.to_object(name, mat)


def make_material():
    img = bpy.data.images.load(ATLAS_PNG)
    img.name = "sign_atlas"
    m = bpy.data.materials.new("Sign")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = 0.6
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


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not SKIP_HTML:
        build_atlas_png()
    mat = make_material()
    signs = [build_sign(i, mat) for i in range(len(SIGNS))]
    if not NO_EXPORT:
        export_glb(OUT_GLB, signs)


main()
