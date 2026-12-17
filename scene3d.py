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
  underwater  coral reef, fish, a distant whale. event: none|clear (murky -> crystal clear)|murky
  insects   ground-level ants and beetles in grass. event: none|grow  factor: 2  count: 7
  pets      dog and cat in a living room. who: dog|cat|both  event: none|talk  bubble: "short line"
  crowd     plaza full of people. event: none|jump|float (gravity flips; seconds: 3)|vanish_all_but_one
  chat      phone with a group chat. title: "Group name"
            messages: [{"from": "Napoleon", "text": "..."}, ...]  (max 5, short texts; first sender = right side)
  fire      forest. event: none|ignite (flames spread, smoke, sky darkens)
Event timing: "at" = fraction of the shot (default 0.45).
"""
import bpy, json, math, os, random, sys
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
SPEC = json.load(open(argv[0])); OUT = argv[1]
FPS, RW, RH = SPEC.get("fps", 24), SPEC.get("width", 720), SPEC.get("height", 1280)
ACCENT = tuple(c / 255 for c in SPEC.get("accent", [255, 204, 0]))
FONT = SPEC.get("font")
F_BOLD = FONT.replace("Black", "Bold") if FONT else None
F_SEMI = FONT.replace("Black", "SemiBold") if FONT else None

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

# ------------------------------------------------------------------ building blocks for new shots
import bmesh

def pmat(name, color, rough=0.5, metal=0.0, emit=0.0):
    m, N, L = mat(name); b = N["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1); b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = (*color, 1); b.inputs["Emission Strength"].default_value = emit
    return m

def _mesh_ob(sc, name, bm, m=None, smooth=True):
    if smooth:
        for f in bm.faces: f.smooth = True
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    ob = link(sc, bpy.data.objects.new(name, me))
    if m: ob.data.materials.append(m)
    return ob

def blob(sc, name, r, loc=(0, 0, 0), scale=(1, 1, 1), m=None, parent=None, seg=24):
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=seg // 2, radius=r)
    ob = _mesh_ob(sc, name, bm, m); ob.location = loc; ob.scale = scale
    if parent: ob.parent = parent
    return ob

def cone(sc, name, r1, r2, depth, loc=(0, 0, 0), rot=(0, 0, 0), m=None, parent=None, seg=16, smooth=True):
    bm = bmesh.new(); bmesh.ops.create_cone(bm, cap_ends=True, segments=seg, radius1=r1, radius2=r2, depth=depth)
    ob = _mesh_ob(sc, name, bm, m, smooth); ob.location = loc; ob.rotation_euler = rot
    if parent: ob.parent = parent
    return ob

def empty(sc, name, loc=(0, 0, 0)):
    ob = link(sc, bpy.data.objects.new(name, None)); ob.location = loc; return ob

def boxm(sc, name, loc, size, m=None, bevel=0.0, parent=None):
    ob = cube(sc, name, loc, size)
    if m: ob.data.materials.append(m)
    if bevel:
        bv = ob.modifiers.new("bv", "BEVEL"); bv.width = bevel; bv.segments = 4
    if parent: ob.parent = parent
    return ob

def text_ob(sc, body, size, loc, color=(1, 1, 1), font=None, align="CENTER", emit=0.0, rot=(math.radians(90), 0, 0), parent=None):
    cu = bpy.data.curves.new("t", "FONT"); cu.body = body; cu.size = size; cu.align_x = align; cu.align_y = "CENTER"
    f = font or FONT
    if f and os.path.exists(f): cu.font = bpy.data.fonts.load(f, check_existing=True)
    ob = link(sc, bpy.data.objects.new("t", cu)); ob.location = loc; ob.rotation_euler = rot
    cu.materials.append(pmat("txt", color, 0.5, 0, emit))
    if parent: ob.parent = parent
    return ob

def wrap_text(s, n):
    out, cur = [], ""
    for w in s.split():
        if cur and len(cur) + len(w) + 1 > n: out.append(cur); cur = w
        else: cur = (cur + " " + w).strip()
    if cur: out.append(cur)
    return "\n".join(out)

def noise_mod(ob, path, index, scale=4.0, strength=0.3, phase=None, data=None):
    tgt = data or ob
    if index < 0: tgt.keyframe_insert(path, frame=1)
    else: tgt.keyframe_insert(path, index=index, frame=1)
    for fc in tgt.animation_data.action.fcurves:
        if fc.data_path == path and fc.array_index == max(index, 0) and not any(m.type == "NOISE" for m in fc.modifiers):
            mod = fc.modifiers.new("NOISE"); mod.scale = scale; mod.strength = strength
            mod.phase = phase if phase is not None else random.uniform(0, 100)

def cycle_keys(ob, path, index, frames_vals):
    for fr, v in frames_vals:
        vec = getattr(ob, path); vec[index] = v; ob.keyframe_insert(path, index=index, frame=fr)
    for fc in ob.animation_data.action.fcurves:
        if fc.data_path == path and fc.array_index == index and not fc.modifiers:
            fc.modifiers.new("CYCLES")

def day_ground(sc, color=(0.18, 0.3, 0.1), size=300):
    g = plane(sc, "ground", size, (0, 0, 0))
    m, N, L = mat("ground"); b = N["Principled BSDF"]
    nz = node(N, "ShaderNodeTexNoise", Scale=0.4, Detail=6.0)
    rc = ramp(N, [(0.3, tuple(c * 0.7 for c in color)), (0.7, color)])
    L.new(nz.outputs["Fac"], rc.inputs[0]); L.new(rc.outputs[0], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.95; g.data.materials.append(m)
    return g

SKIN = [(0.94, 0.75, 0.6), (0.8, 0.57, 0.42), (0.55, 0.37, 0.25), (0.36, 0.23, 0.15)]
SHIRTS = [(0.8, 0.15, 0.15), (0.15, 0.35, 0.8), (0.95, 0.75, 0.1), (0.15, 0.6, 0.3), (0.9, 0.9, 0.9),
          (0.5, 0.2, 0.6), (0.95, 0.45, 0.1), (0.1, 0.1, 0.12)]
_matcache = {}
def cmat(color, rough=0.6, emit=0.0):
    k = (tuple(round(c, 3) for c in color), rough, emit)
    if k not in _matcache: _matcache[k] = pmat("c", color, rough, 0, emit)
    return _matcache[k]

def person(sc, loc, shirt=None, skin=None, rng=random):
    root = empty(sc, "person", loc); root.rotation_euler[2] = rng.uniform(-0.6, 0.6)
    sh = cmat(shirt or rng.choice(SHIRTS)); sk = cmat(skin or rng.choice(SKIN))
    pants = cmat(rng.choice([(0.1, 0.12, 0.25), (0.2, 0.2, 0.2), (0.35, 0.28, 0.2)]))
    blob(sc, "torso", 0.24, (0, 0, 1.05), (1, 0.65, 1.45), sh, root, 16)
    blob(sc, "head", 0.17, (0, 0, 1.58), (1, 1, 1.08), sk, root, 16)
    blob(sc, "hair", 0.175, (0, 0.02, 1.63), (1.02, 1.02, 0.8), cmat(rng.choice([(0.05, 0.03, 0.02), (0.3, 0.18, 0.08), (0.6, 0.45, 0.2)])), root, 12)
    for sx in (-1, 1):
        cone(sc, "leg", 0.085, 0.07, 0.75, (0.1 * sx, 0, 0.38), m=pants, parent=root, seg=10)
        cone(sc, "arm", 0.06, 0.05, 0.62, (0.3 * sx, 0, 1.08), (0, 0.15 * sx, 0), sh, root, 10)
    return root

# ------------------------------------------------------------------ new shots
def shot_crowd(sc, p, f0, f1):
    """Plaza full of people. event: none|jump|float|vanish_all_but_one"""
    sky_world(sc, sun_elev=math.radians(40), sun_rot=math.radians(70), strength=0.35)
    sun(sc, 2.5, rot=(math.radians(45), 0, math.radians(30)))
    day_ground(sc, (0.2, 0.19, 0.18))
    rng = random.Random(11)
    people = []
    for ix in range(-8, 9):
        for iy in range(-6, 14):
            if rng.random() < 0.3: continue
            people.append(person(sc, (ix * 1.3 + rng.uniform(-0.4, 0.4), iy * 1.3 + rng.uniform(-0.4, 0.4), 0), rng=rng))
    hero = min(people, key=lambda o: o.location.length)
    ev = p.get("event", "none"); at = f0 + int((f1 - f0) * p.get("at", 0.4))
    cam, tgt = camera(sc, (0, -16, 9), target=(0, 3, 1), lens=30)
    cam_move(cam, f0, f1, (2, -17, 9.5), (-1, -13, 7))
    if ev == "jump":
        for o in people:
            z0 = 0; d = rng.uniform(-1, 1)
            for fr, z in ((at - 4, 0), (at - 1, -0.12), (at + int(FPS * 0.3), 0.75), (at + int(FPS * 0.6), 0), (at + int(FPS * 0.7), -0.06), (at + int(FPS * 0.8), 0)):
                o.location.z = z; o.keyframe_insert("location", index=2, frame=fr + int(d))
        sw = plane(sc, "shock", 1, (0, 3, 0.02)); smat = pmat("dust", (0.8, 0.75, 0.65), 1); smat.blend_method = "BLEND"
        sw.data.materials.append(smat); sw.scale = (0.01,) * 3; sw.keyframe_insert("scale", frame=at + int(FPS * 0.6))
        sw.scale = (40, 40, 1); sw.keyframe_insert("scale", frame=min(f1, at + int(FPS * 2)))
    elif ev == "float":
        dur = int(FPS * p.get("seconds", 3))
        for o in people:
            h = rng.uniform(2.5, 6)
            o.keyframe_insert("location", index=2, frame=at); o.keyframe_insert("rotation_euler", frame=at)
            o.location.z = h; o.rotation_euler[0] += rng.uniform(-1.2, 1.2); o.rotation_euler[1] += rng.uniform(-1.2, 1.2)
            o.keyframe_insert("location", index=2, frame=at + dur); o.keyframe_insert("rotation_euler", frame=at + dur)
            o.location.z = 0; o.keyframe_insert("location", index=2, frame=at + dur + int(FPS * 0.6))
            o.rotation_euler[0] = 0; o.rotation_euler[1] = 0; o.keyframe_insert("rotation_euler", frame=at + dur + int(FPS * 0.6))
        cam_move(cam, f0, f1, (2, -18, 6), (0, -16, 11))
    elif ev == "vanish_all_but_one":
        for o in people:
            if o is hero: continue
            fr = at + int(rng.uniform(0, 0.7) * (f1 - at))
            o.keyframe_insert("scale", frame=fr); o.scale = (0.001,) * 3; o.keyframe_insert("scale", frame=fr + 3)
        cam.keyframe_insert("location", frame=at)
        cam.location = (0.5, -5, 2.2); cam.keyframe_insert("location", frame=f1)
        tgt.location = hero.location + Vector((0, 0, 1.2))

def insect(sc, loc, kind, rng, s=1.0):
    root = empty(sc, "bug", loc); root.scale = (s,) * 3
    if kind == "beetle":
        shell = cmat(rng.choice([(0.05, 0.25, 0.1), (0.45, 0.05, 0.05), (0.1, 0.1, 0.35)]), 0.2)
        blob(sc, "abd", 0.5, (0, -0.35, 0.45), (0.8, 1.1, 0.55), shell, root)
        blob(sc, "head", 0.22, (0, 0.45, 0.38), (1, 0.9, 0.8), cmat((0.03, 0.03, 0.03), 0.3), root)
    else:
        body = cmat((0.12, 0.04, 0.02), 0.25)
        blob(sc, "abd", 0.4, (0, -0.75, 0.5), (0.8, 1.15, 0.8), body, root)
        blob(sc, "thx", 0.2, (0, -0.1, 0.45), (0.8, 1.4, 0.8), body, root)
        blob(sc, "head", 0.27, (0, 0.45, 0.5), (1, 0.9, 0.85), body, root)
    leg_m = cmat((0.05, 0.03, 0.02), 0.4)
    legs = []
    for i, yy in enumerate((0.15, -0.1, -0.35)):
        for sx in (-1, 1):
            lg = cone(sc, "leg", 0.04, 0.02, 0.9, (0.35 * sx, yy, 0.3), (0, math.radians(55) * sx, 0), leg_m, root, 8)
            ph = (i + (sx > 0)) % 2
            cycle_keys(lg, "rotation_euler", 0, [(1 + ph * 4, -0.35), (5 + ph * 4, 0.35), (9 + ph * 4, -0.35)])
    for sx in (-1, 1):
        cone(sc, "ant", 0.015, 0.01, 0.7, (0.12 * sx, 0.8, 0.75), (math.radians(-50), math.radians(20) * sx, 0), leg_m, root, 6)
    for sx in (-1, 1):
        blob(sc, "eye", 0.06, (0.17 * sx, 0.62, 0.58), m=cmat((0.0, 0.0, 0.0), 0.05), parent=root, seg=10)
    return root

def shot_insects(sc, p, f0, f1):
    """Ground-level close-up of ants and beetles. event: none|grow  factor: 2"""
    sky_world(sc, sun_elev=math.radians(30), sun_rot=math.radians(120), strength=0.5)
    sun(sc, 3.5, rot=(math.radians(50), 0, math.radians(140)))
    day_ground(sc, (0.3, 0.22, 0.12))
    rng = random.Random(5)
    gm = [cmat((0.06, 0.2 + rng.uniform(0, 0.08), 0.04), 0.7) for _ in range(3)]
    for _ in range(260):
        x, y = rng.uniform(-9, 9), rng.uniform(-3, 18)
        if abs(x) < 2.5 and -1 < y < 6: continue
        h = rng.uniform(1.0, 3.0)
        g = cone(sc, "grass", 0.06, 0.0, h, (x, y, h / 2), (rng.uniform(-0.25, 0.25), rng.uniform(-0.25, 0.25), 0), rng.choice(gm), seg=4, smooth=False)
    for _ in range(14):
        r = rng.uniform(0.2, 0.7)
        blob(sc, "pebble", r, (rng.uniform(-6, 6), rng.uniform(0, 14), r * 0.3), (1, rng.uniform(0.7, 1.2), 0.6), cmat((0.4, 0.38, 0.35), 0.8), seg=12)
    bugs = []
    for i in range(int(p.get("count", 7))):
        kind = "beetle" if i % 3 == 2 else "ant"
        b = insect(sc, (rng.uniform(-2.2, 2.2), rng.uniform(-0.5, 6), 0), kind, rng, rng.uniform(0.8, 1.1))
        b.rotation_euler[2] = rng.uniform(-0.6, 0.6) + math.pi * (rng.random() < 0.3)
        d = Vector((-math.sin(b.rotation_euler[2]), math.cos(b.rotation_euler[2]), 0)) * (f1 - f0) / FPS * 0.6
        b.keyframe_insert("location", frame=f0); b.location += d; b.keyframe_insert("location", frame=f1)
        for fc in b.animation_data.action.fcurves:
            for k in fc.keyframe_points: k.interpolation = "LINEAR"
        bugs.append(b)
    cam, tgt = camera(sc, (0.6, -5.5, 1.6), target=(0, 3, 0.4), lens=28)
    cam_move(cam, f0, f1, (0.8, -6.0, 1.7), (0.2, -4.6, 1.4))
    if p.get("event") == "grow":
        at = f0 + int((f1 - f0) * p.get("at", 0.35)); k = p.get("factor", 2.0)
        for b in bugs:
            s0 = b.scale[0]; b.keyframe_insert("scale", frame=at)
            b.scale = (s0 * k * 1.08,) * 3; b.keyframe_insert("scale", frame=at + int(FPS * 0.5))
            b.scale = (s0 * k,) * 3; b.keyframe_insert("scale", frame=at + int(FPS * 0.7))
        cam.keyframe_insert("location", frame=at)
        cam.location = (0.4, -9, 3.0); cam.keyframe_insert("location", frame=at + int(FPS * 0.8))

def pet(sc, kind, loc, rng):
    root = empty(sc, kind, loc)
    if kind == "dog":
        fur = cmat((0.62, 0.4, 0.2), 0.8); dark = cmat((0.3, 0.18, 0.08), 0.8)
        blob(sc, "body", 0.55, (0, 0, 0.85), (0.8, 1.4, 0.75), fur, root)
        head = empty(sc, "headpivot", (0, 0.75, 1.35)); head.parent = root
        blob(sc, "head", 0.4, (0, 0, 0), (1, 1, 0.95), fur, head)
        blob(sc, "snout", 0.2, (0, 0.38, -0.08), (0.9, 1.1, 0.7), cmat((0.85, 0.7, 0.5), 0.8), head)
        blob(sc, "nose", 0.07, (0, 0.6, -0.02), m=cmat((0.02, 0.02, 0.02), 0.2), parent=head, seg=10)
        jaw = empty(sc, "jaw", (0, 0.22, -0.2)); jaw.parent = head
        blob(sc, "lowjaw", 0.16, (0, 0.18, -0.02), (0.85, 1.1, 0.4), cmat((0.85, 0.7, 0.5), 0.8), jaw)
        blob(sc, "tongue", 0.09, (0, 0.18, 0.04), (0.8, 1.2, 0.3), cmat((0.85, 0.25, 0.3), 0.4), jaw, 10)
        for sx in (-1, 1):
            blob(sc, "ear", 0.2, (0.33 * sx, -0.05, 0.05), (0.35, 0.6, 1.2), dark, head)
            cone(sc, "leg", 0.12, 0.1, 0.7, (0.3 * sx, 0.5, 0.35), m=fur, parent=root, seg=10)
            cone(sc, "leg", 0.12, 0.1, 0.7, (0.3 * sx, -0.5, 0.35), m=fur, parent=root, seg=10)
        tail = cone(sc, "tail", 0.07, 0.03, 0.6, (0, -0.85, 1.15), (math.radians(-40), 0, 0), fur, root, 8)
        cycle_keys(tail, "rotation_euler", 1, [(1, -0.5), (5, 0.5), (9, -0.5)])
        eye_y, eye_z, eye_x = 0.3, 0.12, 0.15
    else:
        fur = cmat((0.35, 0.35, 0.38), 0.8)
        blob(sc, "body", 0.42, (0, 0, 0.6), (0.75, 1.2, 0.8), fur, root)
        head = empty(sc, "headpivot", (0, 0.45, 1.1)); head.parent = root
        blob(sc, "head", 0.32, (0, 0, 0), (1.05, 0.95, 0.9), fur, head)
        blob(sc, "muzzle", 0.12, (0, 0.27, -0.08), (1.1, 0.6, 0.6), cmat((0.85, 0.85, 0.85), 0.8), head)
        blob(sc, "nose", 0.04, (0, 0.33, -0.02), m=cmat((0.8, 0.4, 0.45), 0.4), parent=head, seg=10)
        jaw = empty(sc, "jaw", (0, 0.2, -0.15)); jaw.parent = head
        blob(sc, "lowjaw", 0.09, (0, 0.06, 0), (1, 0.8, 0.45), cmat((0.85, 0.85, 0.85), 0.8), jaw, 10)
        for sx in (-1, 1):
            cone(sc, "ear", 0.13, 0.0, 0.28, (0.2 * sx, -0.02, 0.3), (0, math.radians(18) * sx, 0), fur, head, 4, False)
            cone(sc, "leg", 0.08, 0.07, 0.5, (0.2 * sx, 0.3, 0.25), m=fur, parent=root, seg=10)
        tail = cone(sc, "tail", 0.05, 0.04, 0.9, (0, -0.5, 1.0), (math.radians(-20), 0, 0), fur, root, 8)
        cycle_keys(tail, "rotation_euler", 1, [(1, -0.3), (12, 0.3), (23, -0.3)])
        eye_y, eye_z, eye_x = 0.24, 0.08, 0.13
    for sx in (-1, 1):
        e = blob(sc, "eye", 0.085, (eye_x * sx, eye_y, eye_z), m=cmat((0.95, 0.95, 0.95), 0.2), parent=head, seg=12)
        blob(sc, "pupil", 0.05, (eye_x * sx, eye_y + 0.06, eye_z), m=cmat((0.02, 0.02, 0.02), 0.1), parent=head, seg=10)
    return root, head, jaw

def bubble(sc, text, loc, scale=1.0):
    root = empty(sc, "bubble", loc); root.rotation_euler = (math.radians(90), 0, 0)
    body = text if len(text) < 60 else text[:57] + "..."
    wrapped = wrap_text(body, 16); nl = wrapped.count("\n") + 1
    w = 0.13 * min(16, max(len(l) for l in wrapped.split("\n"))) + 0.4; h = 0.32 * nl + 0.35
    boxm(sc, "bg", (0, 0, -0.03), (w, h, 0.06), cmat((0.98, 0.98, 0.98), 0.4), 0.12, root)
    tl = cone(sc, "tail", 0.18, 0.0, 0.35, (-w * 0.25, -h / 2 - 0.12, -0.03), (math.radians(90), 0, math.radians(180)), cmat((0.98, 0.98, 0.98), 0.4), root, 3, False)
    tl.scale = (1, 0.2, 1)
    text_ob(sc, wrapped, 0.27, (0, 0, 0.02), (0.05, 0.05, 0.08), rot=(0, 0, 0), parent=root)
    root.scale = (scale,) * 3
    return root

def shot_pets(sc, p, f0, f1):
    """Dog and cat in a living room. who: dog|cat|both  event: none|talk  bubble: "text" """
    w = bpy.data.worlds[sc.world.name]; w.node_tree.nodes["Background"].inputs[0].default_value = (0.5, 0.45, 0.4, 1)
    w.node_tree.nodes["Background"].inputs[1].default_value = 0.4
    floor = plane(sc, "floor", 40); fm, FN, FL = mat("wood"); fb = FN["Principled BSDF"]
    wv = node(FN, "ShaderNodeTexWave", Scale=1.2, Distortion=4.0); wr = ramp(FN, [(0.2, (0.3, 0.16, 0.07)), (0.8, (0.45, 0.26, 0.12))])
    FL.new(wv.outputs["Fac"], wr.inputs[0]); FL.new(wr.outputs[0], fb.inputs["Base Color"]); fb.inputs["Roughness"].default_value = 0.4
    floor.data.materials.append(fm)
    wall = plane(sc, "wall", 40, (0, 6, 0)); wall.rotation_euler = (math.radians(90), 0, 0)
    wall.data.materials.append(cmat((0.55, 0.62, 0.58), 0.9))
    sofa = cmat((0.18, 0.28, 0.5), 0.8)
    boxm(sc, "sofa", (0, 4.6, 0.6), (5, 1.4, 1.2), sofa, 0.15); boxm(sc, "back", (0, 5.3, 1.4), (5, 0.4, 1.6), sofa, 0.15)
    boxm(sc, "rug", (0, 1.2, 0.01), (5.5, 3.5, 0.02), cmat((0.6, 0.25, 0.2), 1.0))
    win = plane(sc, "window", 1, (-3.2, 5.95, 2.6)); win.rotation_euler = (math.radians(90), 0, 0); win.scale = (2.2, 1.8, 1)
    win.data.materials.append(pmat("win", (1, 0.95, 0.8), 0.5, 0, 3))
    lamp = bpy.data.lights.new("lamp", "AREA"); lamp.energy = 900; lamp.size = 5
    lo = link(sc, bpy.data.objects.new("lamp", lamp)); lo.location = (2, -3, 5); lo.rotation_euler = (math.radians(35), 0, math.radians(20))
    sun(sc, 1.5, rot=(math.radians(60), 0, math.radians(200)), color=(1, 0.9, 0.75))
    rng = random.Random(4); who = p.get("who", "both")
    pets = []
    if who in ("dog", "both"): pets.append(pet(sc, "dog", (-0.9 if who == "both" else 0, 1.0, 0), rng))
    if who in ("cat", "both"): pets.append(pet(sc, "cat", (1.0 if who == "both" else 0, 0.6, 0), rng))
    for root, head, jaw in pets:
        root.rotation_euler[2] = math.pi + (0.35 if root.location.x < 0 else -0.35)
        noise_mod(head, "rotation_euler", 2, scale=25, strength=0.25)
        noise_mod(head, "rotation_euler", 0, scale=30, strength=0.12)
    at = f0 + int((f1 - f0) * p.get("at", 0.2))
    if p.get("event") == "talk" and pets:
        for k, (root, head, jaw) in enumerate(pets):
            fr = at + k * int(FPS * 0.15); r2 = random.Random(k)
            jaw.keyframe_insert("rotation_euler", index=0, frame=fr)
            while fr < f1 - 3:
                jaw.rotation_euler[0] = r2.uniform(0.25, 0.5); jaw.keyframe_insert("rotation_euler", index=0, frame=fr + 2)
                jaw.rotation_euler[0] = 0.0; jaw.keyframe_insert("rotation_euler", index=0, frame=fr + 4)
                fr += r2.choice((4, 5, 6, 9))
        if p.get("bubble"):
            hx = pets[0][0].location.x
            b = bubble(sc, p["bubble"], (hx * 0.4, 0.2, 2.45), 0.75)
            b.keyframe_insert("scale", frame=at); b.scale = (0.001,) * 3; b.keyframe_insert("scale", frame=at - 1)
            b.scale = (0.001,) * 3; b.keyframe_insert("scale", frame=f0)
    cam, tgt = camera(sc, (0, -4.5, 1.6), target=(0, 0.8, 1.15), lens=32)
    cam_move(cam, f0, f1, (0.4, -5.0, 1.7), (-0.2, -4.0, 1.5))

def shot_chat(sc, p, f0, f1):
    """A phone showing a group chat; messages pop in one by one.
    title: "Group name"  messages: [{"from": "Napoleon", "text": "..."}, ...] (max 5)"""
    star_world(sc, 1.0, tint=tuple(c * 0.01 for c in ACCENT))
    phone = empty(sc, "phone", (0, 0, 0)); phone.rotation_euler = (math.radians(90), 0, 0)
    boxm(sc, "body", (0, 0, -0.08), (3.3, 6.6, 0.16), cmat((0.05, 0.05, 0.06), 0.25), 0.25, phone).data.materials[0] = pmat("ph", (0.04, 0.04, 0.05), 0.2, 0.8)
    boxm(sc, "screen", (0, 0, 0.005), (3.05, 6.3, 0.01), pmat("scr", (0.012, 0.012, 0.018), 1.0, 0, 1.0), 0.18, phone)
    boxm(sc, "header", (0, 2.75, 0.02), (3.05, 0.8, 0.012), pmat("hdr", (0.05, 0.05, 0.07), 1.0, 0, 1.0), 0.0, phone)
    text_ob(sc, p.get("title", "Group chat")[:22], 0.24, (0, 2.75, 0.035), (1, 1, 1), F_BOLD, rot=(0, 0, 0), parent=phone, emit=1.5)
    msgs = (p.get("messages") or [{"from": "?", "text": "..."}])[:5]
    senders = []
    for m in msgs:
        if m.get("from") not in senders: senders.append(m.get("from"))
    palette = [ACCENT, (0.25, 0.55, 1.0), (0.3, 0.8, 0.45), (0.95, 0.45, 0.3), (0.7, 0.45, 0.95)]
    y = 2.15
    n = len(msgs); start = f0 + int(FPS * 0.3); step = max(6, int((f1 - start - FPS * 0.5) / max(1, n)))
    for i, m in enumerate(msgs):
        si = senders.index(m.get("from")); right = si == 0
        wrapped = wrap_text(m.get("text", ""), 20); nl = wrapped.count("\n") + 1
        h = 0.27 * nl + 0.5; wdt = min(2.5, 0.13 * max(len(l) for l in wrapped.split("\n")) + 0.4)
        x = (1.4 - wdt / 2) if right else (-1.4 + wdt / 2)
        col = palette[si % len(palette)]
        bub = empty(sc, "msg", (x, y - h / 2, 0.03)); bub.parent = phone
        bg = (col if right else (0.2, 0.2, 0.24))
        boxm(sc, "mbg", (0, 0, 0), (wdt, h, 0.02), pmat("mb", bg, 0.4, 0, 0.9), 0.1, bub)
        text_ob(sc, (m.get("from") or "")[:18], 0.17, (-wdt / 2 + 0.15, h / 2 - 0.18, 0.02), col if not right else (0.1, 0.1, 0.1), F_BOLD, "LEFT", 1.5, (0, 0, 0), bub)
        text_ob(sc, wrapped, 0.2, (-wdt / 2 + 0.15, -0.1, 0.02), (1, 1, 1) if not right else (0.05, 0.05, 0.05), F_SEMI, "LEFT", 1.2, (0, 0, 0), bub)
        fr = start + i * step
        bub.scale = (0.001,) * 3; bub.keyframe_insert("scale", frame=fr - 1)
        bub.scale = (1.08,) * 3; bub.keyframe_insert("scale", frame=fr + 3)
        bub.scale = (1, 1, 1); bub.keyframe_insert("scale", frame=fr + 6)
        y -= h + 0.18
    cam, tgt = camera(sc, (0, -11, 0), lens=50)
    phone.keyframe_insert("rotation_euler", frame=f0)
    phone.rotation_euler = (math.radians(90), math.radians(-6), math.radians(8)); phone.keyframe_insert("rotation_euler", frame=f1)
    cam_move(cam, f0, f1, (0.3, -11.8, 0.3), (0, -10.6, 0))
    li = bpy.data.lights.new("key", "AREA"); li.energy = 500; li.size = 6
    lo = link(sc, bpy.data.objects.new("key", li)); lo.location = (3, -5, 4); lo.rotation_euler = (math.radians(50), 0, math.radians(30))

def tree(sc, loc, rng, leaf_m, trunk_m):
    root = empty(sc, "tree", loc); h = rng.uniform(3, 6)
    cone(sc, "trunk", 0.2, 0.14, h * 0.5, (0, 0, h * 0.25), m=trunk_m, parent=root, seg=8)
    for k in range(3):
        r = (1.5 - 0.35 * k) * h / 5
        cone(sc, "leaf", r, 0.0, h * 0.45, (0, 0, h * (0.45 + 0.2 * k)), m=leaf_m, parent=root, seg=10)
    return root, h

def shot_fire(sc, p, f0, f1):
    """Forest. event: none|ignite (flames spread through the trees)"""
    sky, bg = sky_world(sc, sun_elev=math.radians(12), sun_rot=math.radians(200), strength=0.35)
    sun(sc, 2.0, rot=(math.radians(70), 0, math.radians(200)), color=(1, 0.85, 0.7))
    day_ground(sc, (0.14, 0.22, 0.07))
    rng = random.Random(9)
    leaf_ms = [cmat((0.03, 0.18 + rng.uniform(0, 0.1), 0.05), 0.8) for _ in range(3)]
    trunk = cmat((0.2, 0.12, 0.06), 0.9)
    trees = []
    for _ in range(110):
        x, y = rng.uniform(-22, 22), rng.uniform(-4, 40)
        if abs(x) < 1.5 and y < 6: continue
        trees.append(tree(sc, (x, y, 0), rng, rng.choice(leaf_ms), trunk))
    cam, tgt = camera(sc, (0, -14, 4), target=(0, 10, 3), lens=28)
    cam_move(cam, f0, f1, (1, -15, 4.5), (-1, -11, 3.6))
    if p.get("event") == "ignite":
        at = f0 + int((f1 - f0) * p.get("at", 0.3))
        flame_ms = [pmat("flame", (1.0, 0.08, 0.0), 0.5, 0, 0.9), pmat("flame2", (1.0, 0.22, 0.0), 0.5, 0, 1.1),
                    pmat("core", (1.0, 0.4, 0.02), 0.5, 0, 1.4)]
        for fm_ in flame_ms:  # pure glow: no lighting on the flames themselves
            fm_.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0, 0, 0, 1)
            fm_.node_tree.nodes["Principled BSDF"].inputs["Specular IOR Level"].default_value = 0
        smoke_m = pmat("smoke", (0.025, 0.025, 0.025), 1.0); smoke_m.blend_method = "BLEND"
        sb = smoke_m.node_tree.nodes["Principled BSDF"]; sb.inputs["Alpha"].default_value = 0.55
        origin = Vector((0, 10, 0)); spread = p.get("spread", 0.045)
        burning = sorted(trees, key=lambda t: (t[0].location - origin).length)
        for root, h in burning:
            fr = at + int((root.location - origin).length * FPS * spread)
            if fr >= f1 - 4: continue
            for k, (zf, rf, hf) in enumerate(((0.45, 0.36, 0.75), (0.75, 0.27, 0.6), (1.0, 0.17, 0.45), (0.3, 0.2, 0.35), (0.6, 0.2, 0.4))):
                r = h * rf
                fl = cone(sc, "fire", r, 0.0, h * hf, (rng.uniform(-0.15, 0.15), rng.uniform(-0.15, 0.15) - (0.25 * h if k > 2 else 0), h * zf),
                          m=flame_ms[min(2, k)] if k < 3 else flame_ms[2], parent=root, seg=7)
                fl.scale = (0.001,) * 3; fl.keyframe_insert("scale", frame=fr + k)
                fl.scale = (1, 1, 1); fl.keyframe_insert("scale", frame=fr + k + int(FPS * 0.5))
                noise_mod(fl, "scale", 2, scale=2.5, strength=0.7)
                noise_mod(fl, "scale", 0, scale=3.0, strength=0.3)
            if rng.random() < 0.22:
                for k in range(2):
                    sm = blob(sc, "smoke", h * 0.35, (root.location.x, root.location.y, h * 1.2), m=smoke_m, seg=16)
                    t0 = fr + int(FPS * (0.4 + 0.5 * k))
                    if t0 >= f1: continue
                    sm.scale = (0.001,) * 3; sm.keyframe_insert("scale", frame=t0); sm.keyframe_insert("location", frame=t0)
                    sm.scale = (1.6,) * 3; sm.location.z += h * 2.2; sm.location.x += rng.uniform(1, 3)
                    sm.keyframe_insert("scale", frame=f1); sm.keyframe_insert("location", frame=f1)
        for k in range(6):
            li = bpy.data.lights.new("firelight", "POINT"); li.color = (1, 0.45, 0.12); li.shadow_soft_size = 3
            lo = link(sc, bpy.data.objects.new("firelight", li)); lo.location = (rng.uniform(-12, 12), rng.uniform(2, 25), 3)
            li.energy = 0; li.keyframe_insert("energy", frame=at); li.energy = 4000; li.keyframe_insert("energy", frame=min(f1, at + int(FPS * 1.5)))
            noise_mod(lo, "energy", -1, scale=2, strength=1200, data=li)
        bg.inputs["Strength"].keyframe_insert("default_value", frame=at)
        bg.inputs["Strength"].default_value = 0.04; bg.inputs["Strength"].keyframe_insert("default_value", frame=min(f1, at + int(FPS * 2)))
        sl = [o for o in sc.objects if o.type == "LIGHT" and o.data.type == "SUN"][0]
        sl.data.keyframe_insert("energy", frame=at); sl.data.energy = 0.3; sl.data.keyframe_insert("energy", frame=min(f1, at + int(FPS * 2)))

def shot_underwater(sc, p, f0, f1):
    """Coral reef seen underwater. event: none|clear (murky water turns crystal clear)|murky"""
    w = sc.world; N, L = w.node_tree.nodes, w.node_tree.links
    tc = N.new("ShaderNodeTexCoord"); sep = N.new("ShaderNodeSeparateXYZ"); L.new(tc.outputs["Generated"], sep.inputs[0])
    wr = ramp(N, [(0.35, (0.0, 0.02, 0.05)), (0.8, (0.03, 0.22, 0.35))]); L.new(sep.outputs["Z"], wr.inputs[0])
    L.new(wr.outputs[0], N["Background"].inputs["Color"]); N["Background"].inputs["Strength"].default_value = 1.0
    li = sun(sc, 2.2, rot=(math.radians(10), 0, 0), color=(0.55, 0.85, 1.0))
    # floor with moving caustics
    fl = plane(sc, "seabed", 140, (0, 20, 0), 100)
    for v in fl.data.vertices:
        v.co.z = 0.6 * math.sin(v.co.x * 0.3) * math.cos(v.co.y * 0.25) + random.uniform(-0.05, 0.05)
    fl.data.polygons.foreach_set("use_smooth", [True] * len(fl.data.polygons))
    m, MN, ML = mat("seabed"); b = MN["Principled BSDF"]
    vor = MN.new("ShaderNodeTexVoronoi"); vor.voronoi_dimensions = "4D"; vor.feature = "SMOOTH_F1"
    vor.inputs["Scale"].default_value = 0.9
    tcm = MN.new("ShaderNodeTexCoord"); ML.new(tcm.outputs["Object"], vor.inputs["Vector"])
    vor.inputs["W"].default_value = 0; vor.inputs["W"].keyframe_insert("default_value", frame=f0)
    vor.inputs["W"].default_value = (f1 - f0) / FPS * 0.6; vor.inputs["W"].keyframe_insert("default_value", frame=f1)
    cr = ramp(MN, [(0.0, (0.9, 0.95, 1.0)), (0.25, (0, 0, 0))]); ML.new(vor.outputs["Distance"], cr.inputs[0])
    ML.new(cr.outputs[0], b.inputs["Emission Color"]); b.inputs["Emission Strength"].default_value = 0.2
    b.inputs["Base Color"].default_value = (0.32, 0.27, 0.18, 1); fl.data.materials.append(m)
    rng = random.Random(21)
    coral_cols = [(0.95, 0.35, 0.45), (1.0, 0.6, 0.2), (0.6, 0.3, 0.85), (0.95, 0.85, 0.3), (0.2, 0.75, 0.7)]
    for _ in range(70):
        x, y = rng.uniform(-14, 14), rng.uniform(2, 45); col = cmat(rng.choice(coral_cols), 0.6)
        kind = rng.random()
        if kind < 0.4:
            for k in range(rng.randint(3, 6)):
                h = rng.uniform(0.6, 1.8)
                cone(sc, "coral", 0.12, 0.07, h, (x + rng.uniform(-0.4, 0.4), y + rng.uniform(-0.4, 0.4), h / 2), (rng.uniform(-0.4, 0.4), rng.uniform(-0.4, 0.4), 0), col, seg=8)
        elif kind < 0.75:
            r = rng.uniform(0.5, 1.2); blob(sc, "brain", r, (x, y, r * 0.4), (1, 1, 0.7), col, seg=16)
        else:
            h = rng.uniform(2, 4.5)
            sw = cone(sc, "weed", 0.08, 0.02, h, (x, y, h / 2), m=cmat((0.1, 0.5, 0.15), 0.6), seg=6)
            noise_mod(sw, "rotation_euler", 0, scale=20, strength=0.25)
    fish_cols = [(1.0, 0.55, 0.1), (0.95, 0.9, 0.2), (0.2, 0.5, 1.0), (0.95, 0.95, 0.95)]
    for s_ in range(4):
        center = Vector((rng.uniform(-6, 6), rng.uniform(6, 22), rng.uniform(2.5, 5)))
        col = cmat(rng.choice(fish_cols), 0.3); school = empty(sc, "school", center)
        for _ in range(14):
            f = empty(sc, "fish", (rng.uniform(-1.5, 1.5), rng.uniform(-1.5, 1.5), rng.uniform(-0.8, 0.8))); f.parent = school
            blob(sc, "fb", 0.22, (0, 0, 0), (0.45, 1, 0.7), col, f, 12)
            tl = cone(sc, "ft", 0.15, 0.0, 0.25, (0, -0.28, 0), (math.radians(-90), 0, 0), col, f, 4, False); tl.scale = (0.3, 1, 1)
            cycle_keys(tl, "rotation_euler", 2, [(1, -0.4), (4, 0.4), (7, -0.4)])
        d = rng.choice((-1, 1))
        school.rotation_euler[2] = 0; school.keyframe_insert("rotation_euler", index=2, frame=f0)
        school.rotation_euler[2] = d * 0.8; school.keyframe_insert("rotation_euler", index=2, frame=f1)
        school.keyframe_insert("location", frame=f0); school.location.x += d * 3; school.keyframe_insert("location", frame=f1)
    whale = empty(sc, "whale", (8, 55, 9)); wm = cmat((0.2, 0.24, 0.3), 0.6)
    blob(sc, "wb", 3.0, (0, 0, 0), (0.7, 2.4, 0.6), wm, whale, 24)
    cone(sc, "wt", 1.8, 0.0, 2.0, (0, -7.2, 0), (math.radians(-90), 0, 0), wm, whale, 4, False).scale = (1.6, 1, 0.25)
    whale.rotation_euler[2] = math.radians(70)
    whale.keyframe_insert("location", frame=f0); whale.location.x -= 8; whale.keyframe_insert("location", frame=f1)
    # fog via mist pass composited over the image
    vl = sc.view_layers[0]; vl.use_pass_mist = True
    ms = w.mist_settings; ms.start = 0.5; ms.falloff = "QUADRATIC"
    sc.use_nodes = True; nt = sc.node_tree
    for n_ in list(nt.nodes): nt.nodes.remove(n_)
    rl = nt.nodes.new("CompositorNodeRLayers"); rl.scene = sc
    mix = nt.nodes.new("CompositorNodeMixRGB"); mix.inputs[2].default_value = (0.01, 0.12, 0.2, 1)
    comp = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(rl.outputs["Mist"], mix.inputs[0]); nt.links.new(rl.outputs["Image"], mix.inputs[1]); nt.links.new(mix.outputs[0], comp.inputs[0])
    ev = p.get("event", "none"); at = f0 + int((f1 - f0) * p.get("at", 0.35))
    murky, clear = 10.0, 160.0
    ms.depth = clear if ev in ("none", "murky") else murky
    if ev == "clear":
        ms.keyframe_insert("depth", frame=at); ms.depth = clear; ms.keyframe_insert("depth", frame=min(f1, at + int(FPS * 1.6)))
    elif ev == "murky":
        ms.keyframe_insert("depth", frame=at); ms.depth = murky; ms.keyframe_insert("depth", frame=min(f1, at + int(FPS * 1.6)))
    cam, tgt = camera(sc, (0, -6, 3.2), target=(0, 12, 2.5), lens=24)
    cam_move(cam, f0, f1, (0.5, -6.5, 3.3), (-0.5, -2.5, 3.0))


SHOTS = {"earth": shot_earth, "space": shot_space, "ocean": shot_ocean, "night": shot_night,
         "city": shot_city, "impact": shot_impact, "title": shot_title,
         "crowd": shot_crowd, "insects": shot_insects, "pets": shot_pets, "chat": shot_chat,
         "fire": shot_fire, "underwater": shot_underwater}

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
