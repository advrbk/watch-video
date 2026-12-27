"""The picture: which moments to look at, the sheets, and the text on the screen."""
import difflib, io, math, re, subprocess
from concurrent.futures import ThreadPoolExecutor

W, H = 96, 54


def scan(f, t0, t1):
    """Tiny grey frames through the whole range: (times, frames, how much each differs from the next)."""
    import numpy as np
    span = t1 - t0
    fps = max(0.25, min(5.0, 1500 / max(span, 1)))
    key = ["-skip_frame", "nokey"] if span > 1500 else []
    r = subprocess.run(["ffmpeg", "-v", "error", *key, "-ss", f"{t0}", "-t", f"{span}", "-i", str(f), "-an", "-sn", "-vf", f"fps={fps}:round=down,scale={W}:{H}:flags=area",
                        "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True)
    n = len(r.stdout) // (W * H)
    a = np.frombuffer(r.stdout[:n * W * H], np.uint8).reshape(n, H, W).astype(np.float32)
    t = t0 + (np.arange(n) + 0.5) / fps
    return np.minimum(t, max(t0, t1 - 0.06)), a, (np.abs(np.diff(a, axis=0)).mean((1, 2)) if n > 1 else np.zeros(0))


def local_diff(a, b):
    """How different two frames are: the most changed 12 x 9 patch counts, so a new line of text is not lost in a still picture."""
    import numpy as np
    d = np.abs(a - b)[:54, :96].reshape(6, 9, 8, 12).mean((1, 3))
    return float(d.mean() * 0.5 + np.sort(d.ravel())[-3:].mean() * 0.5)


def choose(times, a, step, n, span):
    """The moments that show the most different things. Blank and half-changed frames are avoided, a finished slide beats a half-built
    one, near copies are dropped, and no long stretch is left out. Returns (times, cuts)."""
    import numpy as np
    k = len(times)
    if k <= 2:
        return [float(t) for t in times], []
    med = float(np.median(step))
    cut_at = [i + 1 for i in range(len(step)) if step[i] > max(9.0, 5 * med) and step[i] >= max(step[max(0, i - 2):i + 3])]
    cuts = [float(times[i] - (times[1] - times[0]) / 2) for i in cut_at]
    detail = a.std((1, 2))
    busy = np.zeros(k); busy[1:] = np.maximum(busy[1:], step); busy[:-1] = np.maximum(busy[:-1], step)
    ok = detail > max(2.0, 0.25 * float(np.median(detail)))
    if ok.sum() < 3:
        ok[:] = True
    # the last quiet frame before each change: there a slide is complete
    ends = [e for e in ([c - 1 for c in cut_at] + [k - 1]) if e >= 0]
    bonus = np.zeros(k)
    for e in ends:
        while e > 0 and (not ok[e] or busy[e] > max(6.0, 4 * med)) and e > ends[0] - 3:
            e -= 1
            if e in cut_at:
                break
        bonus[max(0, e - 1):e + 1] = 1.25
    pool = [i for i in range(k) if ok[i]]
    if len(pool) > 500:
        keep = set(int(x) for x in np.linspace(0, len(pool) - 1, 380)); pool = [p for j, p in enumerate(pool) if j in keep or bonus[p] > 0]
    pen = np.where(busy > max(8.0, 4 * med), 0.45, 1.0) * np.where(bonus > 0, bonus, 1.0)
    first = max(pool, key=lambda i: (bonus[i] > 0) * 1.0 + detail[i] / 400 - abs(i - k * 0.1) / k * 0.2)
    chosen, far = [first], {i: 1e9 for i in pool}
    gap = span / max(4, n)                                        # nobody further than ~2 gaps from a chosen frame
    while len(chosen) < n:
        c = chosen[-1]
        best, bv = None, -1
        for i in pool:
            dt = abs(times[i] - times[c])
            far[i] = min(far[i], local_diff(a[i], a[c]) + 5.0 * min(1.0, dt / (2.5 * gap)))
            v = far[i] * pen[i]
            if v > bv:
                best, bv = i, v
        if best is None or best in chosen or (bv < 5.6 and len(chosen) >= min(n, max(2, math.ceil(span / 60)))):
            break
        chosen.append(best)
    return sorted(float(times[i]) for i in chosen), cuts


def grab(f, t, width=None, crop=None):
    from PIL import Image
    vf = []
    if crop:
        x, y, w, h = crop
        vf.append(f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}")
    if width:
        vf.append(f"scale={width}:-2:flags=lanczos")
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", str(f), "-frames:v", "1", "-an", *(["-vf", ",".join(vf)] if vf else []),
                        "-c:v", "bmp", "-f", "image2pipe", "-"], capture_output=True)
    return Image.open(io.BytesIO(r.stdout)).convert("RGB") if r.stdout else None


def stills(f, times, crop=None):
    with ThreadPoolExecutor(4) as ex:
        return [(t, im) for t, im in zip(times, ex.map(lambda t: grab(f, t, None, crop), times)) if im]


def sheets(shots, out, per_side, name="sheet"):
    """Frames on numbered sheets, 1560 px wide, the time on every one."""
    from PIL import Image, ImageDraw, ImageFont
    from base import ts
    if not shots:
        return []
    tall = shots[0][1].height > shots[0][1].width
    cols = per_side * 2 if tall and per_side > 1 else per_side
    rows = 2 if tall and per_side > 1 else per_side
    if len(shots) < cols:
        cols = len(shots)
    cell = min(1560 // cols, 1560 if cols == 1 and not tall else 900)
    font = ImageFont.load_default(size=max(15, min(30, cell // 24)))
    made = []
    for i in range(0, len(shots), cols * rows):
        part = [(t, im.resize((cell, max(1, round(im.height * cell / im.width))), Image.LANCZOS)) for t, im in shots[i:i + cols * rows]]
        bar = max(24, cell // 18)                                 # the time goes above the picture, never over it
        ch = max(im.height for _, im in part) + bar
        sheet = Image.new("RGB", (cols * cell + (cols - 1) * 4, -(-len(part) // cols) * (ch + 4) - 4), (70, 70, 70))
        dr = ImageDraw.Draw(sheet)
        for j, (t, im) in enumerate(part):
            x, y = j % cols * (cell + 4), j // cols * (ch + 4)
            dr.rectangle((x, y, x + cell - 1, y + bar - 1), fill=(0, 0, 0))
            dr.text((x + 6, y + bar // 2), ts(t, True), font=font, fill=(255, 225, 90), anchor="lm")
            sheet.paste(im, (x, y + bar))
        p = out / f"{name}_{len(made) + 1:02d}.jpg"
        sheet.save(p, quality=88)
        made.append((str(p), part[0][0], part[-1][0]))
    return made


# ------------------------------------------------------------------ text on the screen
def reader(threads=2, quick=False):
    import logging
    from rapidocr import ModelType, RapidOCR
    for n in list(logging.root.manager.loggerDict):
        if "rapid" in n.lower():
            logging.getLogger(n).setLevel(logging.ERROR)
    return RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False, **({"Det.model_type": ModelType.TINY} if quick else {}), "EngineConfig.onnxruntime.intra_op_num_threads": threads})


def read_text(shots, engine=None):
    """[(time, [line, ...])] for every frame, top to bottom."""
    import numpy as np
    e = engine or reader()
    out = []
    for t, im in shots:
        if im.width > 1400:
            im = im.resize((1400, round(im.height * 1400 / im.width)))
        elif im.width < 700:
            im = im.resize((im.width * 2, im.height * 2))
        r = e(np.asarray(im)[:, :, ::-1])
        rows = []
        for box, txt, p in zip(r.boxes if r.boxes is not None else [], r.txts or [], r.scores or []):
            if p >= 0.75 and len(txt.strip()) >= 2 and re.search(r"\w", txt):
                rows.append((float(min(q[1] for q in box)), float(min(q[0] for q in box)), float(max(q[1] for q in box) - min(q[1] for q in box)), txt.strip()))
        short = [q for q in rows if len(norm(q[3])) <= 3]
        if len(short) >= 6:                                       # the letters and ticks of a chart, not words to read
            rows = [q for q in rows if q not in short]
        rows.sort()
        lines, cur = [], []
        for y, x, h, s in rows:                                   # pieces on one height are one line
            if cur and abs(y - cur[0][0]) < 0.6 * max(h, cur[0][2]):
                cur.append((y, x, h, s))
            else:
                if cur:
                    lines.append(" | ".join(c[3] for c in sorted(cur, key=lambda c: c[1])))
                cur = [(y, x, h, s)]
        if cur:
            lines.append(" | ".join(c[3] for c in sorted(cur, key=lambda c: c[1])))
        out.append((t, lines))
    return out


def since(t, floor, times, a):
    """When the picture shown at t came to look like that, not before `floor`: text is told at the time it appears."""
    import numpy as np
    i = int(np.abs(times - t).argmin())
    j = i
    while j > 0 and times[j - 1] > floor and local_diff(a[j - 1], a[i]) < 0.4:
        j -= 1
    return float(min(t, times[j]))


def norm(s):
    return re.sub(r"[\W_]+", "", s.lower())


def new_lines(frames, scan=None):
    """Only what was not on the screen a moment ago: [(time, [new line, ...])]. Text in most frames (a logo, a handle) is told once."""
    from collections import Counter
    cnt = Counter(k for _, ls in frames for k in {norm(p) for l in ls for p in l.split(" | ")})
    out, recent, always, before = [], [], set(), -1.0
    for t, ls in frames:
        fresh = []
        for l in ls:
            keep = []
            for p in l.split(" | "):
                k = norm(p)
                if not k:
                    continue
                if len(frames) >= 5 and cnt[k] > 0.7 * len(frames):
                    if k in always:
                        continue
                    always.add(k)
                if any(k == o or (len(k) > 5 and difflib.SequenceMatcher(None, k, o).ratio() > 0.86) for old in recent[-2:] for o in old):
                    continue
                keep.append(p)
            if keep:
                fresh.append(" | ".join(keep))
        recent.append([norm(p) for l in ls for p in l.split(" | ")])
        if fresh:
            out.append((since(t, before, *scan) if scan else t, fresh))
        before = t
    return out
