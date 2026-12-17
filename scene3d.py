"""Blender scene library for "what if" Shorts. Run by render.py:

    blender -b --python scene3d.py -- shots.json frames_dir

shots.json: {"fps": 24, "width": 720, "height": 1280, "accent": [r,g,b],
             "shots": [{"frames": 96, "shot": "earth", ...params}, ...]}
Every shot is built from scratch in its own scene and rendered into one numbered
frame sequence (frames_dir/000001.jpg ...).

Shot types and their params (all optional except "shot"):
  earth     moon(bool) event: none|moon_vanish|spin_fast|freeze|darken|wobble  camera: push|orbit|pull
  space     wide view of Sun, Earth and Moon. moon(bool, default true) event: none|moon_vanish|sun_vanish|earth_closer
  ocean     beach + sea at sunset. event: none|tide_out|tide_in|wave_huge   moon(bool)
  night     landscape under the stars. moon(bool) event: none|moon_fade|sky_bright
  city      aerial city. time: day|night  event: none|flood|blackout|lights_on
  impact    asteroid hits Earth. (no params)
  title     big 3D text. text: "..."   (falls back for unknown shot types)
Event timing: "at" = fraction of the shot (default 0.45).
"""
import bpy, json, math, os, random, sys
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
SPEC = json.load(open(argv[0])); OUT = argv[1]
FPS, RW, RH = SPEC.get("fps", 24), SPEC.get("width", 720), SPEC.get("height", 1280)
ACCENT = tuple(c / 255 for c in SPEC.get("accent", [255, 204, 0]))
FONT = SPEC.get("font")

# ------------------------------------------------------------------ helpers
def new_scene(name):
    sc = bpy.data.scenes.new(name)
    r = sc.render
    r.engine = "BLENDER_EEVEE"; r.resolution_x, r.resolution_y = RW, RH; r.fps = FPS
    r.image_settings.file_format = "JPEG"; r.image_settings.quality = 93
    ee = sc.eevee; ee.taa_render_samples = 6; ee.use_bloom = True
    ee.bloom_intensity = 0.06; ee.bloom_threshold = 0.9; ee.use_gtao = True
    ee.use_soft_shadows = False; ee.shadow_cube_size = "512"; ee.shadow_cascade_size = "2048"
    sc.view_settings.view_transform = "Filmic"; sc.view_settings.look = "Medium High Contrast"
    w = bpy.data.worlds.new(name); sc.world = w; w.use_nodes = True
    return sc

def link(sc, ob):
    sc.collection.objects.link(ob); return ob

def mat(name):
    m = bpy.data.materials.new(name); m.use_nodes = True
    return m, m.node_tree.nodes, m.node_tree.links

def node(N, typ, **inputs):
    n = N.new(typ)
    for k, v in inputs.items():
        n.inputs[k].default_value = v
    return n

def ramp(N, stops):
    r = N.new("ShaderNodeValToRGB"); cr = r.color_ramp
    for i, (p, c) in enumerate(stops):
        e = cr.elements[i] if i < 2 else cr.elements.new(p)
        e.position = p; e.color = c if len(c) == 4 else (*c, 1)
    return r

def sphere(sc, name, r=1.0, loc=(0, 0, 0), seg=96):
    me = bpy.data.meshes.new(name)
    import bmesh
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=seg // 2, radius=r)
    for f in bm.faces: f.smooth = True
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me); ob.location = loc
    return link(sc, ob)

def plane(sc, name, size=10, loc=(0, 0, 0), cuts=0):
    import bmesh
    me = bpy.data.meshes.new(name); bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=cuts + 1, y_segments=cuts + 1, size=size / 2)
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me); ob.location = loc
    return link(sc, ob)

def cube(sc, name, loc, scale):
    import bmesh
    me = bpy.data.meshes.new(name); bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1)
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me); ob.location = loc; ob.scale = scale
    return link(sc, ob)

def key_input(socket, owner_tree, frame, value):
    socket.default_value = value
    socket.keyframe_insert("default_value", frame=frame)

def sun(sc, energy=4.0, rot=(0.9, 0.2, -0.9), color=(1, 0.97, 0.92)):
    li = bpy.data.lights.new("sun", "SUN"); li.energy = energy; li.color = color; li.angle = 0.02
    ob = bpy.data.objects.new("sun", li); ob.rotation_euler = rot
    return link(sc, ob)

def camera(sc, loc, target=(0, 0, 0), lens=35):
    cd = bpy.data.cameras.new("cam"); cd.lens = lens; cd.clip_end = 5000
    cam = link(sc, bpy.data.objects.new("cam", cd)); cam.location = loc
    tgt = link(sc, bpy.data.objects.new("target", None)); tgt.location = target
    c = cam.constraints.new("TRACK_TO"); c.target = tgt; c.track_axis = "TRACK_NEGATIVE_Z"; c.up_axis = "UP_Y"
    sc.camera = cam
    return cam, tgt

def star_world(sc, strength=1.0, tint=(0.0, 0.0, 0.004)):
    nt = sc.world.node_tree; N, L = nt.nodes, nt.links
    bg = N["Background"]
    tc = N.new("ShaderNodeTexCoord")
    vor = node(N, "ShaderNodeTexVoronoi", Scale=420.0)
    L.new(tc.outputs["Generated"], vor.inputs["Vector"])
    st = ramp(N, [(0.0, (1, 1, 1)), (0.06, (0, 0, 0))])
    L.new(vor.outputs["Distance"], st.inputs[0])
    nz = node(N, "ShaderNodeTexNoise", Scale=3.0, Detail=4.0)
    L.new(tc.outputs["Generated"], nz.inputs["Vector"])
    neb = ramp(N, [(0.45, tint), (0.8, (0.016, 0.01, 0.035))])
    L.new(nz.outputs["Fac"], neb.inputs[0])
    add = N.new("ShaderNodeMixRGB"); add.blend_type = "ADD"; add.inputs[0].default_value = strength
    L.new(neb.outputs[0], add.inputs[1]); L.new(st.outputs[0], add.inputs[2])
    L.new(add.outputs[0], bg.inputs["Color"]); bg.inputs["Strength"].default_value = 1.0
    return bg

def sky_world(sc, sun_elev=0.12, sun_rot=0.0, strength=0.6):
    nt = sc.world.node_tree; N, L = nt.nodes, nt.links
    sky = N.new("ShaderNodeTexSky"); sky.sky_type = "NISHITA"
    sky.sun_elevation = sun_elev; sky.sun_rotation = sun_rot; sky.altitude = 50; sky.sun_intensity = 0.15
    L.new(sky.outputs[0], N["Background"].inputs["Color"])
    N["Background"].inputs["Strength"].default_value = strength
    return sky, N["Background"]

# ------------------------------------------------------------------ assets
def earth(sc, r=1.0, loc=(0, 0, 0)):
    e = sphere(sc, "earth", r, loc, 128)
    m, N, L = mat("earth"); b = N["Principled BSDF"]
    tc = N.new("ShaderNodeTexCoord")
    nz = node(N, "ShaderNodeTexNoise", Scale=1.6, Detail=14.0, Roughness=0.62, Distortion=0.25)
    L.new(tc.outputs["Object"], nz.inputs["Vector"])
    land = ramp(N, [(0.52, (0.012, 0.05, 0.22)), (0.535, (0.05, 0.16, 0.04))])
    land.color_ramp.elements.new(0.6).color = (0.22, 0.2, 0.07, 1)
    land.color_ramp.elements.new(0.68).color = (0.33, 0.25, 0.13, 1)
    L.new(nz.outputs["Fac"], land.inputs[0])
    # polar ice
    sep = N.new("ShaderNodeSeparateXYZ"); L.new(tc.outputs["Object"], sep.inputs[0])
    ab = N.new("ShaderNodeMath"); ab.operation = "ABSOLUTE"; L.new(sep.outputs["Z"], ab.inputs[0])
    ice = ramp(N, [(0.9 * r, (0, 0, 0)), (0.95 * r, (1, 1, 1))])
    L.new(ab.outputs[0], ice.inputs[0])
    mix = N.new("ShaderNodeMixRGB"); L.new(ice.outputs[0], mix.inputs[0])
    L.new(land.outputs[0], mix.inputs[1]); mix.inputs[2].default_value = (0.55, 0.6, 0.66, 1)
    L.new(mix.outputs[0], b.inputs["Base Color"])
    rough = ramp(N, [(0.52, (0.25, 0.25, 0.25)), (0.535, (0.85, 0.85, 0.85))])
    L.new(nz.outputs["Fac"], rough.inputs[0]); L.new(rough.outputs[0], b.inputs["Roughness"])
    # night-side city lights
    cl = node(N, "ShaderNodeTexNoise", Scale=60.0, Detail=2.0); L.new(tc.outputs["Object"], cl.inputs["Vector"])
    clr = ramp(N, [(0.6, (0, 0, 0)), (0.7, (1.0, 0.6, 0.2))])
    L.new(cl.outputs["Fac"], clr.inputs[0])
    landmask = ramp(N, [(0.53, (0, 0, 0)), (0.54, (1, 1, 1))]); L.new(nz.outputs["Fac"], landmask.inputs[0])
    lm = N.new("ShaderNodeMixRGB"); lm.blend_type = "MULTIPLY"; lm.inputs[0].default_value = 1
    L.new(clr.outputs[0], lm.inputs[1]); L.new(landmask.outputs[0], lm.inputs[2])
    L.new(lm.outputs[0], b.inputs["Emission Color"]); b.inputs["Emission Strength"].default_value = 0.35
    e.data.materials.append(m)
    # clouds
    c = sphere(sc, "clouds", r * 1.012, loc, 96)
    cm, CN, CL = mat("clouds"); cb = CN["Principled BSDF"]
    ctc = CN.new("ShaderNodeTexCoord")
    cn = node(CN, "ShaderNodeTexNoise", Scale=3.5, Detail=10.0, Distortion=1.2)
    CL.new(ctc.outputs["Object"], cn.inputs["Vector"])
    ca = ramp(CN, [(0.55, (0, 0, 0)), (0.72, (1, 1, 1))]); CL.new(cn.outputs["Fac"], ca.inputs[0])
    CL.new(ca.outputs[0], cb.inputs["Alpha"]); cb.inputs["Base Color"].default_value = (1, 1, 1, 1)
    cm.blend_method = "BLEND"; cm.shadow_method = "NONE"; c.data.materials.append(cm)
    # atmosphere rim
    a = sphere(sc, "atmo", r * 1.045, loc, 96)
    am, AN, AL = mat("atmo"); AN.remove(AN["Principled BSDF"])
    lw = node(AN, "ShaderNodeLayerWeight", Blend=0.35)
    em = node(AN, "ShaderNodeEmission", Color=(0.25, 0.55, 1.0, 1), Strength=2.2)
    tr = AN.new("ShaderNodeBsdfTransparent"); mx = AN.new("ShaderNodeMixShader")
    pw = AN.new("ShaderNodeMath"); pw.operation = "POWER"; pw.inputs[1].default_value = 2.2
    AL.new(lw.outputs["Facing"], pw.inputs[0]); AL.new(pw.outputs[0], mx.inputs[0])
    AL.new(tr.outputs[0], mx.inputs[1]); AL.new(em.outputs[0], mx.inputs[2])
    AL.new(mx.outputs[0], AN["Material Output"].inputs[0])
    am.blend_method = "BLEND"; am.shadow_method = "NONE"; a.data.materials.append(am)
    return e, c, a

def moon(sc, r=0.27, loc=(2.4, 1.5, 0.4)):
    m_ = sphere(sc, "moon", r, loc, 96)
    m, N, L = mat("moon"); b = N["Principled BSDF"]
    tc = N.new("ShaderNodeTexCoord")
    nz = node(N, "ShaderNodeTexNoise", Scale=2.5, Detail=8.0); L.new(tc.outputs["Object"], nz.inputs["Vector"])
    cr = ramp(N, [(0.35, (0.22, 0.22, 0.23)), (0.7, (0.5, 0.5, 0.5))]); L.new(nz.outputs["Fac"], cr.inputs[0])
    L.new(cr.outputs[0], b.inputs["Base Color"]); b.inputs["Roughness"].default_value = 0.95
    vor = node(N, "ShaderNodeTexVoronoi", Scale=14.0); L.new(tc.outputs["Object"], vor.inputs["Vector"])
    bump = node(N, "ShaderNodeBump", Strength=0.12); L.new(vor.outputs["Distance"], bump.inputs["Height"])
    L.new(bump.outputs[0], b.inputs["Normal"])
    m_.data.materials.append(m)
    return m_, b

def emissive(name, color, strength):
    m, N, L = mat(name); b = N["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Emission Color"].default_value = (*color, 1); b.inputs["Emission Strength"].default_value = strength
    return m, b

def flash(sc, f, loc, power=3000, size=1.0):
    li = bpy.data.lights.new("flash", "POINT"); li.shadow_soft_size = size; li.color = (1, 0.85, 0.6)
    ob = link(sc, bpy.data.objects.new("flash", li)); ob.location = loc
    for fr, p in ((f - 2, 0), (f, power), (f + int(FPS * 0.8), 0)):
        li.energy = p; li.keyframe_insert("energy", frame=fr)
    s = sphere(sc, "flashball", 0.1, loc, 32)
    m, b = emissive("flash", (1, 0.9, 0.7), 6); m.blend_method = "BLEND"
    s.data.materials.append(m)
    for fr, sc_ in ((f - 1, 0.001), (f + 3, size * 0.8), (f + int(FPS * 0.8), 0.001)):
        s.scale = (sc_,) * 3; s.keyframe_insert("scale", frame=fr)
    return ob

def vanish(ob, f, dur, extra=()):
    ob.scale = ob.scale.copy(); ob.keyframe_insert("scale", frame=f - 1)
    ob.scale = (1.15 * ob.scale[0],) * 3; ob.keyframe_insert("scale", frame=f + 2)
    ob.scale = (0.0001,) * 3; ob.keyframe_insert("scale", frame=f + dur)
    for o in extra:
        o.hide_render = False; o.keyframe_insert("hide_render", frame=f + dur)
        o.hide_render = True; o.keyframe_insert("hide_render", frame=f + dur + 1)

def cam_move(cam, f0, f1, start, end):
    cam.location = start; cam.keyframe_insert("location", frame=f0)
    cam.location = end; cam.keyframe_insert("location", frame=f1)

# ------------------------------------------------------------------ shots
def shot_earth(sc, p, f0, f1):
    star_world(sc)
    e, c, a = earth(sc)
    sun(sc, 4.5, rot=(0.3, 1.1, 0.4))
    cam, tgt = camera(sc, (0, -4.0, 0.6), lens=40)
    mv = p.get("camera", "push")
    if mv == "push": cam_move(cam, f0, f1, (0, -4.6, 0.7), (0, -3.3, 0.45))
    elif mv == "pull": cam_move(cam, f0, f1, (0, -3.2, 0.4), (0, -5.0, 0.8))
    else:
        for i, fr in enumerate(range(f0, f1 + 1, max(1, (f1 - f0) // 4))):
            ang = -math.pi / 2 + 0.35 * i / 4
            cam.location = (4.2 * math.cos(ang), 4.2 * math.sin(ang), 0.6); cam.keyframe_insert("location", frame=fr)
    at = f0 + int((f1 - f0) * p.get("at", 0.45)); ev = p.get("event", "none")
    spin = 0.25 if ev != "spin_fast" else 0.25
    e.rotation_euler = (0.41, 0, 0); c.rotation_euler = (0.41, 0, 0)
    for ob, k in ((e, 1.0), (c, 1.25)):
        ob.rotation_euler[2] = 0; ob.keyframe_insert("rotation_euler", frame=f0)
        if ev == "spin_fast":
            ob.rotation_euler[2] = 0.15 * k; ob.keyframe_insert("rotation_euler", frame=at)
            ob.rotation_euler[2] = 0.15 * k + 6.0 * k; ob.keyframe_insert("rotation_euler", frame=f1)
        elif ev == "freeze":
            ob.rotation_euler[2] = 0.2 * k; ob.keyframe_insert("rotation_euler", frame=at); ob.keyframe_insert("rotation_euler", frame=f1)
        else:
            ob.rotation_euler[2] = spin * k; ob.keyframe_insert("rotation_euler", frame=f1)
    if ev == "wobble":  # axial tilt swinging back and forth
        for ob in (e, c):
            for j, fr in enumerate(range(at, f1 + 1, max(1, FPS // 2))):
                ob.rotation_euler[0] = 0.41 + (0.55 if j % 2 == 0 else -0.35) * min(1, j / 2)
                ob.keyframe_insert("rotation_euler", index=0, frame=fr)
    if p.get("moon", ev == "moon_vanish"):
        mo, _ = moon(sc, 0.2, (-0.38, -1.5, 0.98))
        if ev == "moon_vanish":
            vanish(mo, at, int(FPS * 0.35)); flash(sc, at + int(FPS * 0.3), mo.location, 400, 0.35)
    if ev == "darken":
        s = [o for o in sc.objects if o.type == "LIGHT"][0]
        s.data.energy = 4.5; s.data.keyframe_insert("energy", frame=at)
        s.data.energy = 0.05; s.data.keyframe_insert("energy", frame=at + int(FPS * 1.5))

def shot_space(sc, p, f0, f1):
    star_world(sc)
    sn = sphere(sc, "sunball", 1.4, (-6.5, 3.0, 1.2), 64)
    m, b = emissive("sun", (1.0, 0.7, 0.3), 8); sn.data.materials.append(m)
    li = bpy.data.lights.new("sunlight", "POINT"); li.energy = 60000; li.shadow_soft_size = 1.6
    sl = link(sc, bpy.data.objects.new("sunlight", li)); sl.location = sn.location
    e, c, a = earth(sc, 0.6, (1.5, -0.5, 0))
    mo, _ = moon(sc, 0.17, (2.6, 0.2, 0.25))
    cam, tgt = camera(sc, (2.4, -5.2, 1.2), target=(1.3, 0, 0.1), lens=30)
    cam_move(cam, f0, f1, (2.5, -5.4, 1.3), (2.0, -4.3, 0.9))
    for ob in (e, c):
        ob.rotation_euler = (0.41, 0, 0); ob.keyframe_insert("rotation_euler", frame=f0)
        ob.rotation_euler = (0.41, 0, 0.4); ob.keyframe_insert("rotation_euler", frame=f1)
    # moon orbits
    piv = link(sc, bpy.data.objects.new("pivot", None)); piv.location = e.location
    mo.parent = piv; mo.location = Vector((2.6, 0.2, 0.25)) - e.location
    piv.rotation_euler = (0, 0, 0); piv.keyframe_insert("rotation_euler", frame=f0)
    piv.rotation_euler = (0, 0, 0.6); piv.keyframe_insert("rotation_euler", frame=f1)
    at = f0 + int((f1 - f0) * p.get("at", 0.45)); ev = p.get("event", "none")
    if not p.get("moon", True): mo.hide_render = True
    if ev == "moon_vanish":
        vanish(mo, at, int(FPS * 0.35)); flash(sc, at + int(FPS * 0.3), Vector((2.6, 0.2, 0.25)), 300, 0.3)
    elif ev == "sun_vanish":
        vanish(sn, at, int(FPS * 0.6))
        li.keyframe_insert("energy", frame=at); li.energy = 0; li.keyframe_insert("energy", frame=at + int(FPS * 0.6))
    elif ev == "earth_closer":
        for ob in (e, c, a):
            ob.keyframe_insert("location", frame=at); ob.location = (-2.5, 2.8, 0); ob.keyframe_insert("location", frame=f1)

def shot_ocean(sc, p, f0, f1):
    sky, bg = sky_world(sc, sun_elev=math.radians(3), sun_rot=math.radians(180), strength=0.12)
    sun(sc, 1.2, rot=(math.radians(84), 0, math.radians(180)), color=(1, 0.72, 0.45))
    # beach terrain sloping into the sea
    t = plane(sc, "beach", 60, (0, 0, 0), 120)
    for v in t.data.vertices:
        y = v.co.y
        v.co.z = -0.08 * y + 0.25 * math.sin(v.co.x * 0.7) * math.sin(y * 0.5) + random.uniform(-0.03, 0.03)
    t.data.polygons.foreach_set("use_smooth", [True] * len(t.data.polygons))
    m, N, L = mat("sand"); b = N["Principled BSDF"]
    nz = node(N, "ShaderNodeTexNoise", Scale=40.0, Detail=6.0)
    rc = ramp(N, [(0.3, (0.55, 0.42, 0.26)), (0.7, (0.7, 0.58, 0.4))])
    L.new(nz.outputs["Fac"], rc.inputs[0]); L.new(rc.outputs[0], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.9; t.data.materials.append(m)
    # water
    w = plane(sc, "water", 200, (0, 0, 0.3), 0)
    oc = w.modifiers.new("ocean", "OCEAN"); oc.resolution = 9; oc.spatial_size = 40; oc.wave_scale = 1.2
    oc.size = 1.0; oc.repeat_x = oc.repeat_y = 1; oc.geometry_mode = "GENERATE"; oc.size = 5
    oc.time = 1; oc.keyframe_insert("time", frame=f0); oc.time = 1 + (f1 - f0) / FPS; oc.keyframe_insert("time", frame=f1)
    for fc in w.animation_data.action.fcurves:
        for k in fc.keyframe_points: k.interpolation = "LINEAR"
    wm, WN, WL = mat("water"); wb = WN["Principled BSDF"]
    wb.inputs["Base Color"].default_value = (0.005, 0.03, 0.05, 1); wb.inputs["Roughness"].default_value = 0.12
    wb.inputs["Specular IOR Level"].default_value = 0.8
    w.data.materials.append(wm)
    cam, tgt = camera(sc, (0, -9, 2.2), target=(0, 6, 0.8), lens=28)
    cam_move(cam, f0, f1, (0.4, -9.5, 2.3), (-0.3, -7.5, 2.0))
    at = f0 + int((f1 - f0) * p.get("at", 0.35)); ev = p.get("event", "none")
    w.keyframe_insert("location", frame=at)
    if ev == "tide_out": w.location = (0, 0, -1.6); w.keyframe_insert("location", frame=f1)
    elif ev == "tide_in": w.location = (0, 0, 1.6); w.keyframe_insert("location", frame=f1)
    elif ev == "wave_huge":
        w.location = (0, 0, -0.8); w.keyframe_insert("location", frame=at + int(FPS * 0.8))
        w.location = (0, 0, 3.2); w.keyframe_insert("location", frame=f1)
    if p.get("moon"):
        mo = sphere(sc, "skymoon", 1.4, (14, 60, 12), 48)
        mm, mb = emissive("moonlit", (0.9, 0.9, 0.85), 1.5); mo.data.materials.append(mm)

def landscape(sc):
    t = plane(sc, "hills", 120, (0, 30, 0), 140)
    rnd = random.Random(3)
    ph = [rnd.uniform(0, 6) for _ in range(4)]
    for v in t.data.vertices:
        x, y = v.co.x, v.co.y
        v.co.z = 2.2 * math.sin(x * 0.08 + ph[0]) * math.cos(y * 0.07 + ph[1]) + 1.2 * math.sin(x * 0.21 + ph[2]) * math.sin(y * 0.17 + ph[3]) + max(0, y) * 0.06
    t.data.polygons.foreach_set("use_smooth", [True] * len(t.data.polygons))
    m, N, L = mat("grass"); b = N["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.02, 0.05, 0.03, 1); b.inputs["Roughness"].default_value = 1
    t.data.materials.append(m)
    return t

def shot_night(sc, p, f0, f1):
    bg = star_world(sc, 1.0, tint=(0.004, 0.006, 0.02))
    landscape(sc)
    mo = sphere(sc, "skymoon", 4.0, (-8, 80, 20), 64)
    mm, mb = emissive("moonglow", (0.92, 0.92, 0.86), 6); mo.data.materials.append(mm)
    ml = bpy.data.lights.new("moonlight", "SUN"); ml.energy = 0.9; ml.color = (0.7, 0.8, 1)
    mlo = link(sc, bpy.data.objects.new("moonlight", ml)); mlo.rotation_euler = (math.radians(70), 0, math.radians(190))
    cam, tgt = camera(sc, (0, -8, 2.6), target=(0, 40, 9), lens=26)
    cam_move(cam, f0, f1, (0, -8, 2.4), (0, -6, 2.9))
    at = f0 + int((f1 - f0) * p.get("at", 0.45)); ev = p.get("event", "none")
    if not p.get("moon", True): mo.hide_render = True; ml.energy = 0.02
    if ev == "moon_fade":
        mb.inputs["Emission Strength"].keyframe_insert("default_value", frame=at)
        mb.inputs["Emission Strength"].default_value = 0.0; mb.inputs["Emission Strength"].keyframe_insert("default_value", frame=at + int(FPS * 1.2))
        mo.keyframe_insert("scale", frame=at); mo.scale = (0.001,) * 3; mo.keyframe_insert("scale", frame=at + int(FPS * 1.2))
        ml.keyframe_insert("energy", frame=at); ml.energy = 0.01; ml.keyframe_insert("energy", frame=at + int(FPS * 1.2))
    elif ev == "sky_bright":
        bg.inputs["Strength"].keyframe_insert("default_value", frame=at)
        bg.inputs["Strength"].default_value = 6.0; bg.inputs["Strength"].keyframe_insert("default_value", frame=f1)

def shot_city(sc, p, f0, f1):
    night = p.get("time", "day") == "night" or p.get("event") in ("blackout", "lights_on")
    if night: star_world(sc, 1.0, tint=(0.005, 0.008, 0.03))
    else: sky_world(sc, sun_elev=math.radians(35), sun_rot=math.radians(60), strength=0.6)
    sun(sc, 0.15 if night else 3.5, rot=(math.radians(50), 0, math.radians(40)))
    g = plane(sc, "ground", 400, (0, 0, 0))
    gm, GN, GL = mat("asphalt"); GN["Principled BSDF"].inputs["Base Color"].default_value = (0.03, 0.03, 0.035, 1)
    g.data.materials.append(gm)
    bm, BN, BL = mat("building"); bb = BN["Principled BSDF"]
    bb.inputs["Base Color"].default_value = (0.12, 0.13, 0.15, 1); bb.inputs["Roughness"].default_value = 0.4
    tc = BN.new("ShaderNodeNewGeometry"); br = node(BN, "ShaderNodeTexBrick", Scale=2.2, **{"Mortar Size": 0.09, "Brick Width": 0.4, "Row Height": 0.3})
    BL.new(tc.outputs["Position"], br.inputs["Vector"])
    win = ramp(BN, [(0.5, (1.0, 0.72, 0.38)), (0.51, (0, 0, 0))])
    BL.new(br.outputs["Fac"], win.inputs[0])
    rnd = node(BN, "ShaderNodeTexVoronoi", Scale=1.3); BL.new(tc.outputs["Position"], rnd.inputs["Vector"])
    on = ramp(BN, [(0.62, (0, 0, 0)), (0.63, (1, 1, 1))])
    BL.new(rnd.outputs["Color"], on.inputs[0]); 
    mul = BN.new("ShaderNodeMixRGB"); mul.blend_type = "MULTIPLY"; mul.inputs[0].default_value = 1
    BL.new(win.outputs[0], mul.inputs[1]); BL.new(on.outputs[0], mul.inputs[2])
    BL.new(mul.outputs[0], bb.inputs["Emission Color"])
    es = bb.inputs["Emission Strength"]; es.default_value = 2.5 if night else 0.0
    rng = random.Random(7)
    for ix in range(-7, 8):
        for iy in range(-7, 12):
            if rng.random() < 0.12: continue
            h = rng.uniform(1.5, 6) * (1 + 2.5 * math.exp(-(ix * ix + (iy - 3) ** 2) / 18))
            ob = cube(sc, "b", (ix * 3.2, iy * 3.2, h / 2), (rng.uniform(1.6, 2.4), rng.uniform(1.6, 2.4), h))
            ob.data.materials.append(bm)
    cam, tgt = camera(sc, (14, -30, 20), target=(0, 6, 3), lens=30)
    for i, fr in enumerate(range(f0, f1 + 1, max(1, (f1 - f0) // 4))):
        ang = -1.9 + 0.5 * i / 4
        cam.location = (55 * math.cos(ang), 55 * math.sin(ang) + 6, 34 - 1.5 * i); cam.keyframe_insert("location", frame=fr)
    at = f0 + int((f1 - f0) * p.get("at", 0.45)); ev = p.get("event", "none")
    if ev == "flood":
        w = plane(sc, "flood", 400, (0, 0, -0.2))
        wm, WN, WL = mat("floodwater"); wb = WN["Principled BSDF"]
        wb.inputs["Base Color"].default_value = (0.03, 0.12, 0.15, 1); wb.inputs["Roughness"].default_value = 0.08
        w.data.materials.append(wm)
        w.keyframe_insert("location", frame=at); w.location = (0, 0, 7); w.keyframe_insert("location", frame=f1)
    elif ev == "blackout":
        es.keyframe_insert("default_value", frame=at)
        es.default_value = 0.0; es.keyframe_insert("default_value", frame=at + 4)
    elif ev == "lights_on":
        es.default_value = 0.0; es.keyframe_insert("default_value", frame=at)
        es.default_value = 2.5; es.keyframe_insert("default_value", frame=at + int(FPS * 0.6))

def shot_impact(sc, p, f0, f1):
    star_world(sc)
    e, c, a = earth(sc, 1.0)
    sun(sc, 4.5, rot=(0.3, 1.1, 0.4))
    for ob in (e, c):
        ob.rotation_euler = (0.41, 0, 1.0)
    cam, tgt = camera(sc, (0.8, -3.6, 0.9), target=(0.25, 0, 0.3), lens=38)
    cam_move(cam, f0, f1, (0.9, -3.8, 1.0), (0.7, -3.2, 0.8))
    rk = sphere(sc, "rock", 0.06, (0, 0, 0), 24)
    for v in rk.data.vertices: v.co *= random.uniform(0.8, 1.2)
    rm, RN, RL = mat("rock"); RN["Principled BSDF"].inputs["Base Color"].default_value = (0.08, 0.06, 0.05, 1)
    rk.data.materials.append(rm)
    tail = sphere(sc, "trail", 0.06, (0, 0, 0), 24)
    tm, tb = emissive("trail", (1, 0.5, 0.15), 18); tail.data.materials.append(tm)
    tail.parent = rk; tail.scale = (1, 1, 6); tail.location = (0, 0, 0.3)
    target = Vector((0.45, -0.75, 0.48)).normalized()
    hit = f0 + int((f1 - f0) * p.get("at", 0.55))
    start = target * 1.0 + Vector((1.8, -0.6, 1.6))
    rk.location = start; rk.keyframe_insert("location", frame=f0)
    rk.location = target * 1.0; rk.keyframe_insert("location", frame=hit)
    d = (target - start).normalized()
    rk.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
    rk.rotation_euler.rotate_axis("X", math.pi)
    rk.keyframe_insert("hide_render", frame=hit - 1); rk.hide_render = True; rk.keyframe_insert("hide_render", frame=hit)
    tail.keyframe_insert("hide_render", frame=hit - 1); tail.hide_render = True; tail.keyframe_insert("hide_render", frame=hit)
    flash(sc, hit, target * 1.02, 4000, 0.5)
    sw = sphere(sc, "shock", 0.02, target * 1.0, 48)
    smat, sb = emissive("shock", (1, 0.55, 0.2), 8); smat.blend_method = "BLEND"; sw.data.materials.append(smat)
    sw.scale = (0.01,) * 3; sw.keyframe_insert("scale", frame=hit)
    sw.scale = (25, 25, 25); sw.keyframe_insert("scale", frame=min(f1, hit + int(FPS * 1.5)))
    sb.inputs["Alpha"].default_value = 1.0; sb.inputs["Alpha"].keyframe_insert("default_value", frame=hit)
    sb.inputs["Alpha"].default_value = 0.0; sb.inputs["Alpha"].keyframe_insert("default_value", frame=min(f1, hit + int(FPS * 1.5)))

def shot_title(sc, p, f0, f1):
    star_world(sc, 1.0, tint=tuple(c * 0.008 for c in ACCENT))
    cu = bpy.data.curves.new("txt", "FONT"); cu.body = p.get("text", "WHAT IF?").upper()
    if FONT and os.path.exists(FONT): cu.font = bpy.data.fonts.load(FONT)
    cu.align_x = "CENTER"; cu.align_y = "CENTER"; cu.extrude = 0.12; cu.bevel_depth = 0.015; cu.size = 1.0
    words = cu.body.split(); lines, cur = [], ""
    for w_ in words:
        if len(cur) + len(w_) + 1 > 9 and cur: lines.append(cur); cur = w_
        else: cur = (cur + " " + w_).strip()
    lines.append(cur); cu.body = "\n".join(lines); cu.space_line = 0.9
    t = link(sc, bpy.data.objects.new("title", cu)); t.rotation_euler = (math.radians(90), 0, 0); t.location = (0, 0, 0.55)
    m, b = emissive("title", ACCENT, 1.0); b.inputs["Metallic"].default_value = 0.6; b.inputs["Roughness"].default_value = 0.25
    cu.materials.append(m)
    dg = sc.view_layers[0].depsgraph; dg.update()       # measure the real text size
    bb = [Vector(c) for c in t.evaluated_get(dg).bound_box]
    tw = max(v.x for v in bb) - min(v.x for v in bb); th = max(v.y for v in bb) - min(v.y for v in bb)
    s = min(2.7 / max(tw, 0.1), 2.4 / max(th, 0.1)); t.scale = (s, s, s)
    print(f"TITLE size {tw:.2f}x{th:.2f} -> scale {s:.2f}", flush=True)
    sun(sc, 3.0, rot=(0.6, 0.4, 0.5))
    li = bpy.data.lights.new("rim", "AREA"); li.energy = 400; li.size = 4
    rl = link(sc, bpy.data.objects.new("rim", li)); rl.location = (0, 3, 3); rl.rotation_euler = (math.radians(-130), 0, 0)
    cam, tgt = camera(sc, (0, -9, 0), lens=50)
    t.keyframe_insert("rotation_euler", frame=f0)
    t.rotation_euler = (math.radians(90), 0, math.radians(-8)); t.keyframe_insert("rotation_euler", frame=f1)
    t.scale = (s * 0.6,) * 3; t.keyframe_insert("scale", frame=f0)
    t.scale = (s,) * 3; t.keyframe_insert("scale", frame=f0 + int(FPS * 0.4))
    cam_move(cam, f0, f1, (0, -9.4, 0), (0, -8.8, 0))

SHOTS = {"earth": shot_earth, "space": shot_space, "ocean": shot_ocean, "night": shot_night,
         "city": shot_city, "impact": shot_impact, "title": shot_title}

# ------------------------------------------------------------------ main
os.makedirs(OUT, exist_ok=True)
start = 1
for i, s in enumerate(SPEC["shots"]):
    random.seed(i)
    n = int(s["frames"]); f0, f1 = start, start + n - 1
    sc = new_scene(f"shot{i}")
    fn = SHOTS.get(s.get("shot"), shot_title)
    if fn is shot_title and "text" not in s:
        s = dict(s, text=s.get("shot", "WHAT IF?"))
    fn(sc, s, f0, f1)
    sc.frame_start, sc.frame_end = f0, f1
    if os.environ.get("PREVIEW"):  # one still per shot, at PREVIEW fraction
        sc.frame_set(f0 + int(n * float(os.environ["PREVIEW"])))
        sc.render.filepath = os.path.join(OUT, f"preview_{i:02d}_{s.get('shot')}.jpg")
        bpy.ops.render.render(write_still=True, scene=sc.name)
    else:
        sc.render.filepath = os.path.join(OUT, "######")
        bpy.ops.render.render(animation=True, scene=sc.name)
    print(f"SHOT {i} {s.get('shot')} frames {f0}-{f1} done", flush=True)
    start = f1 + 1
