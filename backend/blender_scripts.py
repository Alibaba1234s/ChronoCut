"""Scripts that run inside Blender. Each one gets a JSON file with its settings after `--`."""

_ARGS = '''import json, math, os, sys
import bpy
cfg = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
'''

# ---------------- 1) Real AgX + Fog Glow through Blender's compositor ----------------
AGX_COMPOSITOR = _ARGS + '''
clip = bpy.data.movieclips.load(cfg["src"])
clip.colorspace_settings.name = "sRGB"
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = clip.size[0], clip.size[1]
scene.render.resolution_percentage = 100
scene.render.fps, scene.render.fps_base = cfg["fps"], cfg["fps_base"]
scene.frame_start, scene.frame_end = cfg["first"], cfg["last"]
clip.frame_start = 1

def node_tree():
    if hasattr(scene, "compositing_node_group"):  # Blender 5.x
        tree = bpy.data.node_groups.new("ChronoCut AgX", "CompositorNodeTree")
        tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositing_node_group = tree
        return tree, tree.nodes.new("NodeGroupOutput")
    scene.use_nodes = True  # Blender 4.x
    scene.node_tree.nodes.clear()
    return scene.node_tree, scene.node_tree.nodes.new("CompositorNodeComposite")

tree, output = node_tree()
movie = tree.nodes.new("CompositorNodeMovieClip")
movie.clip = clip
expo = tree.nodes.new("CompositorNodeExposure")
expo.inputs["Exposure"].default_value = cfg["exposure"]
glare = tree.nodes.new("CompositorNodeGlare")
if "Type" in glare.inputs:
    glare.inputs["Type"].default_value = "Fog Glow"
    glare.inputs["Quality"].default_value = "Medium"
    glare.inputs["Threshold"].default_value = cfg["threshold"]
    glare.inputs["Strength"].default_value = cfg["bloom"]
    glare.inputs["Size"].default_value = 0.5
else:
    glare.glare_type, glare.quality, glare.threshold, glare.mix = "FOG_GLOW", "MEDIUM", cfg["threshold"], cfg["bloom"] - 1.0
sat = tree.nodes.new("CompositorNodeHueSat")
sat.inputs["Saturation"].default_value = cfg["saturation"]
tree.links.new(movie.outputs["Image"], expo.inputs["Image"])
tree.links.new(expo.outputs["Image"], glare.inputs["Image"])
tree.links.new(glare.outputs["Image"], sat.inputs["Image"])
tree.links.new(sat.outputs["Image"], output.inputs[0])

scene.view_settings.view_transform = "AgX"
scene.view_settings.look = cfg["look"]
scene.render.use_compositing = True
scene.render.use_sequencer = False
try:
    scene.render.compositor_device = "GPU"
except Exception:
    pass

img = scene.render.image_settings
if hasattr(img, "media_type"):
    img.media_type = "VIDEO"
img.file_format = "FFMPEG"
ff = scene.render.ffmpeg
ff.format, ff.codec = "MPEG4", "H264"
ff.constant_rate_factor = "PERC_LOSSLESS"
ff.ffmpeg_preset = "REALTIME"
ff.audio_codec = "NONE"
scene.render.use_file_extension = False
scene.render.filepath = cfg["out"]

def progress(sc, *_):
    print(f"CC_FRAME {sc.frame_current - cfg['first'] + 1}", flush=True)

bpy.app.handlers.render_post.append(progress)
bpy.ops.render.render(animation=True)
print("CC_DONE", flush=True)
'''

# ---------------- 2) CS2 map collision -> one clay mesh (SourceIO, isolated and cached) ----------------
MAP_CLAY = _ARGS + '''
import numpy as np
bpy.ops.wm.read_factory_settings(use_empty=True)
sys.path.insert(0, cfg["sourceio_parent"])
from SourceIO.library.shared.content_manager.providers.vpk_provider import VPKContentProvider
from SourceIO.library.source2 import CompiledModelResource
from SourceIO.library.source2.blocks.phys_block import PhysBlock
from SourceIO.library.utils.tiny_path import TinyPath

inner = TinyPath(f"maps/{cfg['map']}/world_physics.vmdl_c")
data = VPKContentProvider(TinyPath(cfg["vpk"])).find_file(inner)
if data is None:
    raise SystemExit("world_physics not found")
phys = CompiledModelResource.from_buffer(data, inner).get_block(PhysBlock, block_name="PHYS")

# Skip what a player never sees: clip brushes, sky, grenade clips, bullet-only volumes
hidden = set()
for i, attr in enumerate(phys["m_collisionAttributes"]):
    names = {str(n).lower() for n in attr["m_InteractAsStrings"]}
    if names & {"playerclip", "npcclip", "csgo_grenadeclip", "sky", "passbullets", "trigger", "blocklight"}:
        hidden.add(i)

def array(blob, dtype):
    return np.frombuffer(blob, dtype) if isinstance(blob, (bytes, bytearray, memoryview)) or hasattr(blob, "__buffer__") else np.asarray(blob, dtype)

verts, tris, offset = [], [], 0

def add(v, t):
    global offset
    if len(v) and len(t):
        verts.append(v)
        tris.append(t + offset)
        offset += len(v)

for part in phys["m_parts"]:
    shape = part["m_rnShape"]
    for m in shape["m_meshes"]:
        if int(m["m_nCollisionAttributeIndex"]) not in hidden:
            add(array(m["m_Mesh"]["m_Vertices"], np.float32).reshape(-1, 3), array(m["m_Mesh"]["m_Triangles"], np.uint32).reshape(-1, 3).astype(np.int64))
    for h in shape["m_hulls"]:
        if int(h["m_nCollisionAttributeIndex"]) in hidden:
            continue
        hull = h["m_Hull"]
        pos = hull["m_VertexPositions"] if "m_VertexPositions" in hull else hull["m_Vertices"]
        edges = array(hull["m_Edges"], np.uint8).reshape(-1, 4)  # next, twin, origin, face
        fan = []
        for start in array(hull["m_Faces"], np.uint8).tolist():
            loop, e = [], start
            while len(loop) < 256:
                loop.append(int(edges[e][2]))
                e = int(edges[e][0])
                if e == start:
                    break
            fan += [(loop[0], loop[k], loop[k + 1]) for k in range(1, len(loop) - 1)]
        add(array(pos, np.float32).reshape(-1, 3), np.asarray(fan, np.int64).reshape(-1, 3))

if not verts:
    raise SystemExit("no visible collision geometry")
v = np.concatenate(verts) * cfg["scale"]
t = np.concatenate(tris)
mesh = bpy.data.meshes.new("CS2_Map_Clay")
mesh.vertices.add(len(v))
mesh.vertices.foreach_set("co", v.astype(np.float32).ravel())
mesh.loops.add(len(t) * 3)
mesh.loops.foreach_set("vertex_index", t.astype(np.int32).ravel())
mesh.polygons.add(len(t))
mesh.polygons.foreach_set("loop_start", np.arange(0, len(t) * 3, 3, dtype=np.int32))
mesh.update(calc_edges=True)
mesh.validate()
obj = bpy.data.objects.new("CS2_Map_Clay", mesh)
bpy.context.scene.collection.objects.link(obj)
bpy.ops.wm.save_as_mainfile(filepath=cfg["out"], compress=True)
print(f"CC_MAP {len(v)} vertices {len(t)} triangles", flush=True)
'''

# ---------------- 3) The clip as a 3D scene ----------------
SCENE_3D = _ARGS + '''
import bmesh
from mathutils import Matrix, Vector

frames, kills, players = cfg["frames"], cfg["kills"], cfg["players"]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = cfg["width"], cfg["height"]
scene.render.resolution_percentage = 100
scene.render.fps = 64
scene.render.use_motion_blur = True
scene.render.motion_blur_shutter = cfg["shutter"]
scene.eevee.taa_render_samples = 32
try:  # bounced light gives the untextured clay its depth
    scene.eevee.use_raytracing = True
    scene.eevee.fast_gi_method = "GLOBAL_ILLUMINATION"
except Exception:
    pass
scene.view_settings.view_transform = "AgX"
try:
    scene.view_settings.look = "AgX - Medium High Contrast"
except Exception:
    pass
last = max(f["frame"] for f in frames)
scene.frame_start, scene.frame_end = 1, last

def material(name, color, rough=0.75, glow=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    b = mat.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*color, 1.0)
    b.inputs["Roughness"].default_value = rough
    if glow:
        b.inputs["Emission Color"].default_value = (*color, 1.0)
        b.inputs["Emission Strength"].default_value = glow
    return mat

def link(name, data):
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    return obj

# Map: cached clay mesh, or a plain floor
has_map = False
if cfg.get("map_blend"):
    with bpy.data.libraries.load(cfg["map_blend"], link=False) as (src, dst):
        dst.objects = [n for n in src.objects if n == "CS2_Map_Clay"]
    for obj in dst.objects:
        scene.collection.objects.link(obj)
        obj.data.materials.append(material("MapClay", (0.52, 0.50, 0.47), 0.9))
        has_map = True
if not has_map:
    cx = sum(f["loc"][0] for f in frames) / len(frames)
    cy = sum(f["loc"][1] for f in frames) / len(frames)
    me = bpy.data.meshes.new("Ground_Reference")
    z = min([f["feet"] for f in frames] + [k["z"] for p in players for k in p["keys"]])
    me.from_pydata([(cx - 90, cy - 90, z), (cx + 90, cy - 90, z), (cx + 90, cy + 90, z), (cx - 90, cy + 90, z)], [], [(0, 1, 2, 3)])
    link("Ground_Reference", me).data.materials.append(material("Floor", (0.16, 0.17, 0.2), 0.6))

world = bpy.data.worlds.new("ChronoWorld")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
bg.inputs[0].default_value = (0.36, 0.46, 0.62, 1.0)
bg.inputs[1].default_value = 0.75
sun_data = bpy.data.lights.new("KeySun", type="SUN")
sun_data.energy, sun_data.color, sun_data.angle = 3.2, (1.0, 0.9, 0.76), math.radians(1.5)
sun = link("KeySun", sun_data)
sun.rotation_euler = (math.radians(48), 0.0, math.radians(38))

# Human figure, 1.83 m tall, facing +X like a CS2 player with yaw 0
def rod(bm, a, b, r1, r2, seg=12):
    a, b = Vector(a), Vector(b)
    d = b - a
    m = Matrix.Translation((a + b) / 2) @ d.to_track_quat("Z", "Y").to_matrix().to_4x4()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=seg, radius1=r1, radius2=r2, depth=d.length, matrix=m)
    for p, r in ((a, r1), (b, r2)):
        bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=8, radius=r, matrix=Matrix.Translation(p))

def ball(bm, c, size):
    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=12, radius=1.0, matrix=Matrix.Translation(c) @ Matrix.Diagonal((*size, 1.0)))

def to_mesh(name, build):
    bm = bmesh.new()
    build(bm)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    return me

def torso(bm):
    ball(bm, (0, 0, 0.98), (0.13, 0.17, 0.13))
    rod(bm, (0, 0, 1.0), (0.02, 0, 1.34), 0.135, 0.165)
    ball(bm, (0.02, 0, 1.22), (0.17, 0.2, 0.24))                 # vest
    rod(bm, (0.02, 0, 1.42), (0.04, 0, 1.56), 0.06, 0.055)       # neck
    ball(bm, (0.06, 0, 1.69), (0.115, 0.095, 0.135))             # head
    ball(bm, (0.045, 0, 1.735), (0.135, 0.115, 0.11))            # helmet
    for s, hand in ((-1, (0.33, -0.05, 1.33)), (1, (0.56, 0.04, 1.37))):
        elbow = (0.17, s * 0.25, 1.17)
        rod(bm, (0.02, s * 0.21, 1.42), elbow, 0.06, 0.048)
        rod(bm, elbow, hand, 0.048, 0.036)
        ball(bm, hand, (0.05, 0.045, 0.05))

def gun(bm):
    def box(c, s):
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(c) @ Matrix.Diagonal((*s, 1.0)))
    box((0.42, -0.02, 1.40), (0.42, 0.045, 0.085))
    box((0.13, -0.02, 1.385), (0.22, 0.04, 0.1))
    box((0.40, -0.02, 1.29), (0.055, 0.035, 0.17))
    box((0.36, -0.02, 1.47), (0.16, 0.035, 0.04))
    rod(bm, (0.62, -0.02, 1.41), (0.95, -0.02, 1.41), 0.014, 0.012, 8)

def leg(bm):  # origin at the hip
    rod(bm, (0, 0, 0), (0.05, 0, -0.45), 0.085, 0.06)
    rod(bm, (0.05, 0, -0.45), (-0.01, 0, -0.88), 0.058, 0.045)
    ball(bm, (0.05, 0, -0.93), (0.135, 0.05, 0.045))

torso_me, gun_me, leg_me = to_mesh("Torso", torso), to_mesh("Rifle", gun), to_mesh("Leg", leg)
mats = {"T": material("Team_T", (0.86, 0.42, 0.08), 0.7), "CT": material("Team_CT", (0.09, 0.32, 0.78), 0.7)}
dark = material("Rifle", (0.03, 0.03, 0.035), 0.4)

def part(name, me, mat, parent, loc=(0, 0, 0)):
    obj = link(name, me)
    if not me.materials:
        me.materials.append(mat)
    obj.material_slots[0].link = "OBJECT"
    obj.material_slots[0].material = mat
    obj.parent = parent
    obj.location = loc
    return obj

FALL = 24
for n, p in enumerate(players, start=1):
    mat = mats.get(p["team"], mats["CT"])
    label = f"{p['team']}_{p['name'][:18]}"
    root = link(label, None)
    root.empty_display_size = 0.3
    body = [part(f"{label}_body", torso_me, mat, root), part(f"{label}_rifle", gun_me, dark, root)]
    legs = [part(f"{label}_leg{s}", leg_me, mat, root, (0, s * 0.095, 0.95)) for s in (-1, 1)]
    walked, prev = 0.0, None
    for k in p["keys"]:
        fr = k["frame"]
        pos = Vector((k["x"], k["y"], k["z"]))
        step = (pos - prev).length if prev else 0.0
        walked += step
        prev = pos
        root.location = pos
        root.rotation_euler = (0, 0, k["yaw"])
        root.scale = (1, 1, 1 - 0.27 * k["duck"])
        for path in ("location", "rotation_euler", "scale"):
            root.keyframe_insert(path, frame=fr)
        swing = min(1.0, step * 64 / 4.0) * 0.6
        for s, lg in zip((-1, 1), legs):
            lg.rotation_euler = (0, s * swing * math.sin(walked * 3.6), 0)
            lg.keyframe_insert("rotation_euler", frame=fr)
    if p["dies"]:
        # Falls backwards where it was hit and stays there
        k = p["keys"][-1]
        root.rotation_mode = "XYZ"
        root.rotation_euler = (0, math.radians(-88), k["yaw"])
        root.location = (k["x"], k["y"], k["z"] + 0.16)
        root.scale = (1, 1, 1)
        for path in ("location", "rotation_euler", "scale"):
            root.keyframe_insert(path, frame=k["frame"] + FALL)
    first, final = p["keys"][0]["frame"], p["keys"][-1]["frame"]
    marks = [(0, True), (first, False)] if first > 1 else [(1, False)]
    if final < last and not p["dies"]:
        marks.append((final + 1, True))
    for obj in body + legs:
        for fr, hide in marks:
            obj.hide_render = obj.hide_viewport = hide
            obj.keyframe_insert("hide_render", frame=fr)
            obj.keyframe_insert("hide_viewport", frame=fr)

# Player camera with the real CS2 field of view (73.74 degrees vertical = 90 at 4:3)
cam_data = bpy.data.cameras.new("CS2_POV_Camera")
cam_data.sensor_fit = "VERTICAL"
cam_data.angle = math.radians(73.74)
cam_data.clip_start, cam_data.clip_end = 0.05, 600.0
cam = link("CS2_POV_Camera", cam_data)
scene.camera = cam
lamp_data = bpy.data.lights.new("CameraLight", type="AREA")  # keeps rooms readable
lamp_data.shape, lamp_data.size, lamp_data.energy, lamp_data.color = "DISK", 0.6, 60.0, (1.0, 0.95, 0.88)
lamp = link("CameraLight", lamp_data)
lamp.parent, lamp.location = cam, (-0.5, 0.45, 0.1)
for f in frames:
    cam.location, cam.rotation_euler = f["loc"], f["rot"]
    cam.keyframe_insert("location", frame=f["frame"])
    cam.keyframe_insert("rotation_euler", frame=f["frame"])

# Bullet tracers
tracer = material("Tracer", (1.0, 0.72, 0.25), 0.5, 18.0)
for i, k in enumerate(kills, start=1):
    a, v = Vector(k["attacker_loc"]), Vector(k["victim_loc"])
    side = (v - a).cross(Vector((0, 0, 1)))
    side = side.normalized() * 0.12 if side.length else Vector((0.12, 0, 0))
    muzzle = a + (v - a).normalized() * min(1.6, (v - a).length * 0.4) + side - Vector((0, 0, 0.14))
    obj = link(f"Tracer_{i}", to_mesh(f"Tracer_{i}", lambda bm: rod(bm, muzzle, v, 0.006, 0.006, 6)))
    obj.data.materials.append(tracer)
    fr = k["frame"]
    for at, hide in ((0, True), (fr, False), (fr + 5, True)):
        obj.hide_render = obj.hide_viewport = hide
        obj.keyframe_insert("hide_render", frame=at)
        obj.keyframe_insert("hide_viewport", frame=at)

bpy.ops.wm.save_as_mainfile(filepath=cfg["blend"], compress=True)
print("CC_SAVED", "MAP" if has_map else "ABSTRACT", len(players), flush=True)

if cfg["render"]:
    os.makedirs(cfg["frames_dir"], exist_ok=True)
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.compression = 15
    scene.render.filepath = cfg["frames_dir"] + "/f_"
    bpy.app.handlers.render_post.append(lambda sc, *_: print(f"CC_FRAME {sc.frame_current}", flush=True))
    bpy.ops.render.render(animation=True)
'''
