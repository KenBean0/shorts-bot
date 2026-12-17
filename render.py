#!/usr/bin/env python3
"""Render a 3D "what if" YouTube Short from a script JSON.

Usage: python3 render.py scripts/<id>.json  ->  out/<id>/short.mp4

Pipeline: Kokoro voice per scene -> Blender renders one 3D shot per scene (scene3d.py)
-> ffmpeg joins frames, upscales to 1080x1920, burns word-by-word captions, mixes
voice + generated music + sound effects.

Script format (see scripts/example.json):
{
  "id": "moon-vanished", "title": "...", "description": "...", "tags": [...],
  "accent": "#ffcc00",
  "scenes": [{"say": "Narration.", "visual": {"shot": "earth", "moon": true, "event": "moon_vanish", "at": 0.5}}, ...]
}
Shot types and params: see the docstring at the top of scene3d.py.
"""
import json, math, os, re, shutil, subprocess, sys, zlib
import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.abspath(__file__))
SR, FPS = 24000, 24
RW, RH = int(os.environ.get("SHORTS_RW", 640)), int(os.environ.get("SHORTS_RH", 1136))
VOICE = os.environ.get("SHORTS_VOICE", "am_michael")
SPEED = float(os.environ.get("SHORTS_SPEED", "1.08"))
GAP, TAIL = 0.25, 0.8
BLENDER = os.environ.get("BLENDER", shutil.which("blender") or "blender")
BOOM_EVENTS = {"moon_vanish", "sun_vanish", "wave_huge", "blackout"}

def hex2rgb(h):
    h = h.lstrip("#"); return [int(h[i:i + 2], 16) for i in (0, 2, 4)]

# ---------------------------------------------------------------- audio
def synth_voice(scenes):
    from kokoro_onnx import Kokoro
    k = Kokoro(os.path.join(ROOT, "models/kokoro-v1.0.onnx"), os.path.join(ROOT, "models/voices-v1.0.bin"))
    out = []
    for sc in scenes:
        audio, sr = k.create(sc["say"], voice=VOICE, speed=SPEED, lang="en-us")
        assert sr == SR
        a = audio.astype(np.float32)
        nz = np.where(np.abs(a) > 0.01)[0]  # trim leading/trailing silence
        if len(nz): a = a[max(0, nz[0] - 600): nz[-1] + 1200]
        out.append(a)
    return out

def word_times(text, start, end):
    words = text.split()
    weights = [len(re.sub(r"\W", "", w)) + 2 + (4 if re.search(r"[.,!?;:]$", w) else 0) for w in words]
    total, t, out = sum(weights), start, []
    for w, wt in zip(words, weights):
        d = (end - start) * wt / total; out.append((w, t, t + d)); t += d
    return out

def synth_music(dur, seed=0):
    """Dark cinematic pad + pulse, generated so there is no copyright risk."""
    rng = np.random.default_rng(seed)
    root = 110.0 * 2 ** (int(rng.integers(-2, 3)) / 12)
    prog = [[0, 3, 7], [-4, 0, 3], [-2, 2, 5], [-5, -1, 2]]
    n = int(dur * SR); t = np.arange(n) / SR; out = np.zeros(n, np.float32); seg = 4.0
    for i in range(int(math.ceil(dur / seg))):
        a, b = int(i * seg * SR), min(n, int((i + 1) * seg * SR + 0.6 * SR))
        if a >= n: break
        tt = t[a:b] - t[a]
        env = np.minimum(1, tt / 1.5) * np.clip((seg + 0.6 - tt) / 1.2, 0, 1)
        for st in prog[i % 4]:
            f = root * 2 ** (st / 12)
            for det in (-0.4, 0.4):
                out[a:b] += (np.sin(2 * np.pi * (f + det) * tt) + 0.3 * np.sin(4 * np.pi * (f + det) * tt)) * env * 0.4
        f0 = root / 2 * 2 ** (prog[i % 4][0] / 12)
        out[a:b] += np.sin(2 * np.pi * f0 * tt) * env * 0.5
    beat = 60 / 80  # soft heartbeat pulse
    for i in range(int(dur / beat)):
        a = int(i * beat * SR); b = min(n, a + int(0.3 * SR)); tt = t[a:b] - t[a]
        out[a:b] += np.sin(2 * np.pi * 55 * tt) * np.exp(-tt * 14) * 0.9
    out /= np.max(np.abs(out)) + 1e-9
    fade = np.minimum(1, np.minimum(t / 1.0, (dur - t) / 1.5)).astype(np.float32)
    return out * fade * 0.09

def sfx_boom(seed=0):
    rng = np.random.default_rng(seed); n = int(1.8 * SR); t = np.arange(n) / SR
    noise = rng.standard_normal(n).astype(np.float32)
    k = 60; lp = np.convolve(noise, np.ones(k) / k, mode="same")  # crude low-pass rumble
    sub = np.sin(2 * np.pi * (70 * np.exp(-t * 2.5) + 30) * t)
    s = (lp * 3 + sub) * np.exp(-t * 2.2) * np.minimum(1, t / 0.01)
    return (s / np.max(np.abs(s)) * 0.5).astype(np.float32)

def sfx_whoosh(seed=1):
    rng = np.random.default_rng(seed); n = int(0.9 * SR); t = np.arange(n) / SR
    noise = rng.standard_normal(n).astype(np.float32)
    k = 12; bp = noise - np.convolve(noise, np.ones(k) / k, mode="same")
    env = np.sin(np.pi * t / t[-1]) ** 2
    return (bp * env / (np.max(np.abs(bp * env)) + 1e-9) * 0.18).astype(np.float32)

# ---------------------------------------------------------------- captions (ASS)
def caption_chunks(words, maxchars=16):
    chunks, cur = [], []
    for i, (w, _, _) in enumerate(words):
        txt = " ".join(words[j][0] for j in cur + [i])
        if cur and (len(cur) >= 3 or len(txt) > maxchars):
            chunks.append(cur); cur = []
        cur.append(i)
        if re.search(r"[.,!?;:]$", w): chunks.append(cur); cur = []
    if cur: chunks.append(cur)
    return chunks

def ass_time(t):
    t = max(0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def write_ass(words, path, accent):
    r, g, b = accent; hi = f"&H00{b:02X}{g:02X}{r:02X}&"
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             "Style: Cap,Inter Black,88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,9,3,2,60,60,560,1",
             "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for chunk in caption_chunks(words):
        for k, j in enumerate(chunk):
            start = words[j][1]
            end = words[chunk[k + 1]][1] if k + 1 < len(chunk) else words[j][2]
            parts = []
            for jj in chunk:
                w = re.sub(r"[.,;:]+$", "", words[jj][0]).upper()
                parts.append(f"{{\\c{hi}\\fscx112\\fscy112}}{w}{{\\r}}" if jj == j else w)
            pop = "{\\fscx80\\fscy80\\t(0,90,\\fscx100\\fscy100)}" if k == 0 else ""
            lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Cap,,0,0,0,,{pop}{' '.join(parts)}")
    open(path, "w").write("\n".join(lines) + "\n")

# ---------------------------------------------------------------- main
def visual_of(scene):
    v = dict(scene.get("visual") or {})
    if "shot" not in v:  # older 2D-style visuals -> 3D title card
        v = {"shot": "title", "text": v.get("text") or v.get("title") or scene["say"][:30]}
    return v

def render(script_path):
    sc = json.load(open(script_path)); vid = sc["id"]
    outdir = os.path.join(ROOT, "out", vid); os.makedirs(outdir, exist_ok=True)
    accent = hex2rgb(sc.get("accent", "#ffcc00")); scenes = sc["scenes"]

    clips = synth_voice(scenes)
    shots, words, t, voice_track, events = [], [], 0.0, [], []
    for i, (scene, a) in enumerate(zip(scenes, clips)):
        dur = len(a) / SR + GAP + (TAIL if i == len(scenes) - 1 else 0)
        frames = max(12, int(round(dur * FPS)))
        dur = frames / FPS
        v = visual_of(scene); v["frames"] = frames; shots.append(v)
        words += word_times(scene["say"], t, t + len(a) / SR)
        voice_track.append((t, a))
        ev = v.get("event", "none")
        if v.get("shot") == "impact" or ev in BOOM_EVENTS:
            events.append(("boom", t + dur * v.get("at", 0.55 if v.get("shot") == "impact" else 0.45)))
        elif i > 0:
            events.append(("whoosh", max(0, t - 0.25)))
        t += dur
    total = t

    # audio mix
    mix = synth_music(total, zlib.crc32(vid.encode()) % 1000)
    for st, a in voice_track:
        i0 = int(st * SR); mix[i0:i0 + len(a)] += a[: len(mix) - i0] * 1.0
    boom, whoosh = sfx_boom(), sfx_whoosh()
    for kind, et in events:
        s = boom if kind == "boom" else whoosh; i0 = int(et * SR)
        if i0 < len(mix): mix[i0:i0 + len(s)] += s[: len(mix) - i0]
    mix = np.clip(mix / max(1.0, np.max(np.abs(mix)) / 0.97), -1, 1)
    wav = os.path.join(outdir, "audio.wav"); sf.write(wav, mix, SR)

    # 3D frames
    frames_dir = os.path.join(outdir, "frames"); shutil.rmtree(frames_dir, ignore_errors=True)
    spec = os.path.join(outdir, "shots.json")
    json.dump({"fps": FPS, "width": RW, "height": RH, "accent": accent,
               "font": os.path.join(ROOT, "fonts/Inter-Black.otf"), "shots": shots}, open(spec, "w"), indent=1)
    r = subprocess.run([BLENDER, "-b", "--python", os.path.join(ROOT, "scene3d.py"), "--", spec, frames_dir],
                       capture_output=True, text=True)
    if r.returncode or "Traceback" in r.stdout + r.stderr:
        sys.exit("Blender failed:\n" + (r.stdout + r.stderr)[-3000:])

    # captions + assemble
    ass = os.path.join(outdir, "captions.ass"); write_ass(words, ass, accent)
    out = os.path.join(outdir, "short.mp4")
    vf = (f"scale=1080:1920:flags=lanczos,"
          f"subtitles={ass}:fontsdir={os.path.join(ROOT, 'fonts')}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-start_number", "1",
                    "-i", os.path.join(frames_dir, "%06d.jpg"), "-i", wav, "-vf", vf,
                    "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out], check=True)
    shutil.rmtree(frames_dir); os.remove(wav)
    print(json.dumps({"video": out, "duration": round(total, 1)}))
    return out

if __name__ == "__main__":
    render(sys.argv[1])
