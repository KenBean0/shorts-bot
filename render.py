#!/usr/bin/env python3
"""Render a faceless YouTube Short (1080x1920) from a script JSON.

Usage: python3 render.py scripts/<id>.json  ->  out/<id>/short.mp4

Script format (see scripts/example.json):
{
  "id": "octopus-hearts",
  "title": "...", "description": "...", "tags": ["..."],
  "accent": "#ffcc00",            # optional channel/video accent colour
  "scenes": [
    {"say": "Narration for this scene.",
     "visual": {"type": "headline", "text": "3 HEARTS", "sub": "and blue blood"}},
    {"say": "...", "visual": {"type": "number", "to": 1000000, "prefix": "", "suffix": "+", "sub": "..."}},
    {"say": "...", "visual": {"type": "list", "items": ["one", "two", "three"], "title": "..."}}
  ]
}
"""
import json, math, os, re, subprocess, sys, zlib
import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.abspath(__file__))
W, H, FPS, SR = 1080, 1920, 30, 24000
VOICE = os.environ.get("SHORTS_VOICE", "am_michael")
SPEED = float(os.environ.get("SHORTS_SPEED", "1.12"))
GAP = 0.18  # silence between scenes (s)

F_BLACK = os.path.join(ROOT, "fonts/Inter-Black.otf")
F_BOLD = os.path.join(ROOT, "fonts/Inter-Bold.otf")
F_SEMI = os.path.join(ROOT, "fonts/Inter-SemiBold.otf")
_fcache = {}
def font(path, size):
    k = (path, size)
    if k not in _fcache:
        _fcache[k] = ImageFont.truetype(path, size)
    return _fcache[k]

def hex2rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

def ease_out(t):
    t = max(0.0, min(1.0, t)); return 1 - (1 - t) ** 3

def ease_back(t):
    t = max(0.0, min(1.0, t)); c = 1.70158
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2

# ---------------------------------------------------------------- audio
def synth_voice(scenes):
    from kokoro_onnx import Kokoro
    k = Kokoro(os.path.join(ROOT, "models/kokoro-v1.0.onnx"),
               os.path.join(ROOT, "models/voices-v1.0.bin"))
    chunks, timings, t = [], [], 0.0
    gap = np.zeros(int(GAP * SR), dtype=np.float32)
    for sc in scenes:
        audio, sr = k.create(sc["say"], voice=VOICE, speed=SPEED, lang="en-us")
        assert sr == SR
        audio = audio.astype(np.float32)
        dur = len(audio) / SR
        timings.append((t, t + dur))
        chunks += [audio, gap]
        t += dur + GAP
    return np.concatenate(chunks), timings

def word_times(text, start, end):
    """Spread words across the scene's audio, weighted by length + punctuation pauses."""
    words = text.split()
    weights = [len(re.sub(r"\W", "", w)) + 2 + (4 if re.search(r"[.,!?;:]$", w) else 0) for w in words]
    total, t, out = sum(weights), start, []
    span = end - start
    for w, wt in zip(words, weights):
        d = span * wt / total
        out.append((w, t, t + d)); t += d
    return out

def synth_music(dur, seed=0):
    """Soft procedural pad so there is no copyright risk. Am-F-C-G, 4s per chord."""
    rng = np.random.default_rng(seed)
    root = 220.0 * 2 ** (rng.integers(-3, 3) / 12)
    prog = [[0, 3, 7], [-4, 0, 3], [3, 7, 10], [-2, 2, 5]]
    n = int(dur * SR); t = np.arange(n) / SR; out = np.zeros(n, np.float32)
    seg = 4.0
    for i in range(int(math.ceil(dur / seg))):
        a, b = int(i * seg * SR), min(n, int((i + 1) * seg * SR + 0.5 * SR))
        if a >= n: break
        tt = t[a:b] - t[a]
        env = np.minimum(1, tt / 1.2) * np.minimum(1, np.maximum(0, (seg + 0.5 - tt) / 1.0))
        for st in prog[i % 4]:
            f = root * 2 ** (st / 12)
            for det in (-0.6, 0.6):
                out[a:b] += (np.sin(2 * np.pi * (f + det) * tt) * 0.5 + np.sin(2 * np.pi * f * 0.5 * tt) * 0.25) * env
    # gentle pluck on the beat
    beat = 60 / 96
    for i in range(int(dur / beat)):
        a = int(i * beat * SR); b = min(n, a + int(0.4 * SR)); tt = t[a:b] - t[a]
        f = root * 2 * 2 ** (prog[int(i * beat / seg) % 4][i % 3] / 12)
        out[a:b] += np.sin(2 * np.pi * f * tt) * np.exp(-tt * 9) * 0.6
    out /= np.max(np.abs(out)) + 1e-9
    return out * 0.07

# ---------------------------------------------------------------- visuals
def make_bg(accent, seed):
    rng = np.random.default_rng(seed)
    y = np.linspace(0, 1, H)[:, None, None]
    top = np.array([12, 12, 22]); bot = np.array(accent) * 0.22 + np.array([8, 8, 16])
    grad = (top * (1 - y) + bot * y) * np.ones((1, W, 1))
    base = Image.fromarray(grad.astype(np.uint8), "RGB")
    blobs = []
    for _ in range(5):
        r = int(rng.integers(220, 420))
        spr = Image.new("L", (r * 2, r * 2), 0)
        ImageDraw.Draw(spr).ellipse((r // 2, r // 2, r * 3 // 2, r * 3 // 2), fill=int(rng.integers(40, 80)))
        spr = spr.filter(ImageFilter.GaussianBlur(r // 4))
        col = Image.new("RGB", spr.size, tuple(accent))
        blobs.append(dict(col=col, mask=spr, x=rng.uniform(0, W), y=rng.uniform(0, H),
                          vx=rng.uniform(-25, 25), vy=rng.uniform(-35, -10), r=r))
    return base, blobs

def draw_bg(base, blobs, t):
    img = base.copy()
    for b in blobs:
        x = (b["x"] + b["vx"] * t) % (W + 2 * b["r"]) - 2 * b["r"]
        y = (b["y"] + b["vy"] * t) % (H + 2 * b["r"]) - 2 * b["r"]
        img.paste(b["col"], (int(x), int(y)), b["mask"])
    return img

def wrap(draw, text, fnt, maxw):
    lines, cur = [], ""
    for w in text.split():
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=fnt) <= maxw or not cur:
            cur = trial
        else:
            lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines

def fit_text(text, path, maxw, maxh, start=230, minsize=70):
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    size = start
    while size > minsize:
        f = font(path, size); lines = wrap(d, text, f, maxw)
        lh = int(size * 1.05)
        if len(lines) * lh <= maxh and all(d.textlength(l, font=f) <= maxw for l in lines):
            return f, lines, lh
        size -= 8
    f = font(path, minsize); return f, wrap(d, text, f, maxw), int(minsize * 1.05)

def text_layer(text, path, maxw, maxh, color, start=230):
    f, lines, lh = fit_text(text, path, maxw, maxh, start)
    layer = Image.new("RGBA", (W, len(lines) * lh + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i, l in enumerate(lines):
        d.text((W // 2, 20 + i * lh), l, font=f, fill=color, anchor="ma",
               stroke_width=max(4, f.size // 22), stroke_fill=(0, 0, 0, 200))
    return layer

def paste_scaled(img, layer, cy, scale, alpha):
    if scale <= 0.01 or alpha <= 0.01: return
    w, h = layer.size
    lay = layer if abs(scale - 1) < 1e-3 else layer.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.BILINEAR)
    if alpha < 0.999:
        a = lay.getchannel("A").point(lambda v: int(v * alpha)); lay = lay.copy(); lay.putalpha(a)
    img.paste(lay, (W // 2 - lay.width // 2, int(cy - lay.height // 2)), lay)

def fmt_num(v, to):
    return f"{int(round(v)):,}" if float(to).is_integer() else f"{v:,.1f}"

class SceneVis:
    def __init__(self, vis, accent):
        self.v, self.accent = vis, accent
        typ = vis.get("type", "headline")
        self.sub = text_layer(vis["sub"], F_BOLD, 900, 300, (235, 235, 245), 78) if vis.get("sub") else None
        if typ == "headline":
            self.main = text_layer(vis["text"].upper(), F_BLACK, 960, 640, tuple(accent) + (255,))
        elif typ == "list":
            self.title = text_layer(vis.get("title", "").upper(), F_BLACK, 960, 260, tuple(accent) + (255,), 120) if vis.get("title") else None
            self.items = [text_layer(f"{i + 1}. {it}", F_BOLD, 900, 200, (255, 255, 255, 255), 84) for i, it in enumerate(vis["items"])]

    def draw(self, img, t, dur):
        v, typ = self.v, self.v.get("type", "headline")
        cy = 700
        if typ == "headline":
            s = ease_back(t / 0.4); paste_scaled(img, self.main, cy, 0.6 + 0.4 * s, min(1, t / 0.2))
            if self.sub:
                paste_scaled(img, self.sub, cy + self.main.height // 2 + 90 - 40 * (1 - ease_out((t - 0.25) / 0.4)), 1, min(1, max(0, (t - 0.25) / 0.3)))
        elif typ == "number":
            p = ease_out(t / max(0.6, min(1.6, dur * 0.6)))
            txt = v.get("prefix", "") + fmt_num(float(v["to"]) * p, v["to"]) + v.get("suffix", "")
            lay = text_layer(txt, F_BLACK, 980, 380, tuple(self.accent) + (255,), 260)
            paste_scaled(img, lay, cy, 0.85 + 0.15 * ease_back(t / 0.4), min(1, t / 0.2))
            if self.sub:
                paste_scaled(img, self.sub, cy + lay.height // 2 + 90, 1, min(1, max(0, (t - 0.3) / 0.3)))
        elif typ == "list":
            y = 380
            if self.title:
                paste_scaled(img, self.title, y, 0.7 + 0.3 * ease_back(t / 0.35), min(1, t / 0.2)); y += self.title.height // 2 + 70
            step = max(0.35, (dur - 0.4) / max(1, len(self.items)))
            for i, it in enumerate(self.items):
                lt = t - 0.2 - i * step
                if lt <= 0: break
                paste_scaled(img, it, y + it.height // 2 + 60 * (1 - ease_out(lt / 0.35)), 1, min(1, lt / 0.25))
                y += it.height + 10

def caption_chunks(words, maxw=W - 120):
    """Group words into <=3-word captions that never span a sentence/clause break or get too wide."""
    d = ImageDraw.Draw(Image.new("L", (1, 1))); f = font(F_BLACK, 92)
    chunks, cur = [], []
    for i, w in enumerate(words):
        trial = cur + [i]
        txt = " ".join(words[j][0].upper() for j in trial)
        if cur and (len(trial) > 3 or d.textlength(txt, font=f) > maxw):
            chunks.append(cur); cur = [i]
        else:
            cur = trial
        if re.search(r"[.,!?;:]$", w[0]):
            chunks.append(cur); cur = []
    if cur: chunks.append(cur)
    owner = {}
    for ci, c in enumerate(chunks):
        for j in c: owner[j] = ci
    return chunks, owner

def draw_caption(img, words, chunks, owner, t, accent):
    """Caption near the bottom, the spoken word highlighted and popped."""
    idx = next((i for i, (_, a, b) in enumerate(words) if a <= t < b), None)
    if idx is None: return
    chunk = chunks[owner[idx]]
    d = ImageDraw.Draw(img); f = font(F_BLACK, 92)
    texts = [re.sub(r"[.,;:]+$", "", words[j][0]).upper() for j in chunk]
    widths = [d.textlength(x, font=f) for x in texts]; sp = 26
    total = sum(widths) + sp * (len(texts) - 1)
    if total > W - 60:  # a single very long word
        f = font(F_BLACK, int(92 * (W - 60) / total)); widths = [d.textlength(x, font=f) for x in texts]
        total = sum(widths) + sp * (len(texts) - 1)
    x = (W - total) / 2; y = 1380
    for j, x_t, wdt in zip(chunk, texts, widths):
        cur = j == idx
        d.text((x, y - (12 if cur else 0)), x_t, font=f, fill=tuple(accent) if cur else (255, 255, 255),
               stroke_width=9, stroke_fill=(0, 0, 0))
        x += wdt + sp

# ---------------------------------------------------------------- main
def render(script_path):
    sc = json.load(open(script_path))
    vid = sc["id"]; outdir = os.path.join(ROOT, "out", vid); os.makedirs(outdir, exist_ok=True)
    accent = hex2rgb(sc.get("accent", "#ffcc00"))
    scenes = sc["scenes"]

    voice, timings = synth_voice(scenes)
    total = len(voice) / SR + 0.6
    music = synth_music(total, seed=zlib.crc32(vid.encode()) % 1000)
    mix = music.copy(); mix[:len(voice)] += voice * 0.95
    mix = np.clip(mix / max(1.0, np.max(np.abs(mix)) / 0.98), -1, 1)
    wav = os.path.join(outdir, "audio.wav"); sf.write(wav, mix, SR)

    words = []
    for s, (a, b) in zip(scenes, timings):
        words += word_times(s["say"], a, b)
    vis = [SceneVis(s.get("visual", {"type": "headline", "text": s["say"][:40]}), accent) for s in scenes]
    chunks, owner = caption_chunks(words)
    base, blobs = make_bg(accent, zlib.crc32(vid.encode()) % 1000)

    out = os.path.join(outdir, "short.mp4")
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", wav,
                           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out],
                          stdin=subprocess.PIPE)
    nframes = int(total * FPS)
    for fi in range(nframes):
        t = fi / FPS
        img = draw_bg(base, blobs, t)
        si = max(0, max((i for i, (a, _) in enumerate(timings) if a - 0.05 <= t), default=0))
        a, b = timings[si]
        vis[si].draw(img, t - a + 0.05, b - a)
        draw_caption(img, words, chunks, owner, t, accent)
        d = ImageDraw.Draw(img)  # progress bar
        d.rectangle((0, 0, int(W * t / total), 12), fill=tuple(accent))
        ff.stdin.write(img.tobytes())
    ff.stdin.close(); ff.wait()
    if ff.returncode: sys.exit("ffmpeg failed")
    os.remove(wav)
    print(json.dumps({"video": out, "duration": round(total, 1)}))
    return out

if __name__ == "__main__":
    render(sys.argv[1])
