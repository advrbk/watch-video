#!/usr/bin/env python3
"""Watch and listen to a video. See SKILL.md for how to use it.

  watch.py SOURCE [options]          full report: pictures to look at + one timeline of what is said, shown and heard
  watch.py find SOURCE "words"       the moments where something is said, shown or heard, with a picture of each
  watch.py search "words"            the same across every video watched before
  watch.py list                      videos watched before
  watch.py forget SOURCE             delete what is kept about one video
  watch.py doctor                    check the setup
"""
import argparse, difflib, os, re, shutil, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import base
from base import CACHE, SR, get, home_of, is_url, load, log, probe, save, secs, ts


def options(argv):
    p = argparse.ArgumentParser(prog="watch.py", formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    a = p.add_argument
    a("source", help="file path or link")
    a("--start"); a("--end")
    a("--quick", action="store_true", help="fewer pictures, the site's own captions when there are any, no speakers")
    a("--deep", action="store_true", help="more pictures, a better (slower) speech model")
    a("--frames", type=int, help="how many pictures"); a("--at", help="exact moments, e.g. 1:05,1:07.5,2:10"); a("--every", type=float, help="a picture every N seconds")
    a("--crop", help="only a part of the picture: x,y,w,h as fractions 0-1"); a("--grid", type=int, help="pictures per side of a sheet"); a("--height", type=int, help="download quality (default 720)")
    a("--model", help="speech model: tiny, base, small, medium, large-v3-turbo"); a("--lang"); a("--captions", choices=["auto", "yes", "no"], default="auto"); a("--speakers", help="number of people, or no")
    for x in ("speech", "sounds", "frames", "text"):
        a(f"--no-{x}", dest=f"no_{x}", action="store_true")
    a("--out"); a("--refresh", action="store_true", help="forget the stored results for this video"); a("--cookies-from-browser")
    return p.parse_args(argv)


def fresh_dir(want):
    out = Path(want).expanduser() if want else CACHE / "runs" / f"{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}"
    out.mkdir(parents=True, exist_ok=True)
    return out.resolve()


def safe(name, fn, *a):
    """One part failing must not lose the others."""
    try:
        return fn(*a)
    except Exception as e:
        log(f"{name} failed: {type(e).__name__}: {str(e)[:300]}")
        return {"failed": f"{type(e).__name__}: {str(e)[:160]}"}


def bad(x):
    return isinstance(x, dict) and "failed" in x


def stored(d, name, t0, t1, whole, make, items=None):
    """A stored result for the whole video serves any part of it; a part is stored on its own."""
    v = load(d, name)
    if v is None:
        part = name if whole else f"{name}_{t0:.1f}_{t1:.1f}"
        v = load(d, part)
        if v is None:
            v = make()
            if v is not None:
                save(d, part, v)
    return v


# ------------------------------------------------------------------ the sound
def listen(f, d, o, t0, t1, whole):
    import hear
    span = t1 - t0
    r = {}
    caps = load(d, "captions")
    if caps and o.captions != "no" and (o.captions == "yes" or o.quick or (not o.model and not o.deep and span > (1200 if caps["by_person"] else 2700))):
        r["words"] = {"lang": caps["lang"], "by": "the site's captions" + ("" if caps["by_person"] else " (automatic)"), "rows": [{"a": a, "b": b, "t": t} for a, b, t in caps["rows"] if b > t0 and a < t1]}
    model = o.model or ("small" if o.deep and span < 5400 else "tiny" if span > 7200 else "base")
    x = None
    def audio():
        nonlocal x
        if x is None:
            x = hear.load_audio(f, t0, t1)
        return x
    audio()
    if len(x) < SR // 4:
        return {"none": True}
    r["loud"] = stored(d, "loud", t0, t1, whole, lambda: hear.loudness(x, t0))
    if r["loud"] and r["loud"]["typical"] <= -89:
        return {"silent": True}
    with ThreadPoolExecutor(3) as ex:
        jobs = {}
        if not o.no_speech and "words" not in r:
            jobs["words"] = ex.submit(safe, "speech", stored, d, f"words_{model}_{o.lang or 'auto'}", t0, t1, whole, lambda: (log(f"listening to the words ({model})"), hear.transcribe(x, t0, model, o.lang, 3))[1])
        if not o.no_sounds:
            jobs["sounds"] = ex.submit(safe, "sounds", stored, d, "sounds", t0, t1, whole, lambda: hear.sounds(x, t0))
        if not o.no_speech and o.speakers != "no" and not o.quick and (span <= 1800 or o.speakers or o.deep):
            n = int(o.speakers or 0)
            jobs["turns"] = ex.submit(safe, "speakers", stored, d, f"turns_{n}", t0, t1, whole, lambda: hear.speakers(x, t0, n))
        for k, j in jobs.items():
            r[k] = j.result()
    s, w = r.get("sounds"), r.get("words")
    if s and w and not bad(s) and not bad(w) and s["speech_share"] < 0.1:    # words "heard" in music or noise where no voice was recognised
        w["rows"] = [q for q in w["rows"] if not q.get("unsure")]
    if s and not bad(s) and s["music"]:
        r["music"] = safe("music", stored, d, "music", t0, t1, whole, lambda: hear.music(x, t0, s["music"]))
    if not whole:                                                   # results stored for the whole video: only this part of them
        inside = lambda v: [i for i in v if (i[1] if len(i) > 2 or i[1] >= i[0] else i[0]) > t0 and i[0] < t1]
        if s and not bad(s):
            r["sounds"] = {**s, "events": inside(s["events"]), "music": inside(s["music"])}
        if r.get("loud"):
            r["loud"] = {**r["loud"], "quiet": inside(r["loud"]["quiet"]), "peaks": [p for p in r["loud"]["peaks"] if t0 <= p[0] < t1]}
        if isinstance(r.get("music"), list):
            r["music"] = [m for m in r["music"] if m["b"] > t0 and m["a"] < t1]
    return r


# ------------------------------------------------------------------ the picture
def look(f, d, o, t0, t1, whole, out, crop):
    import see
    span = t1 - t0
    fixed = [t for t in (secs(x) for x in (o.at or "").split(",") if x.strip()) if t0 <= t <= t1] if o.at else None
    if o.every:
        fixed = [t0 + i * o.every + 0.05 for i in range(min(200, int(span / o.every) + 1)) if t0 + i * o.every < t1 - 0.05]
    n = o.frames or (12 if o.quick else round(min(45, max(9, 9 + span / 25))) if not o.deep else round(min(90, max(18, 18 + span / 12))))
    n = max(1, min(n, 200))
    if fixed is not None:
        times, cuts, more, scan = fixed, [], [], None
    else:
        times, a, step = see.scan(f, t0, t1)
        if not len(times):
            return {"failed": "no pictures could be read"}
        got, cuts = see.choose(times, a, step, n, span)
        more = [] if o.no_text or o.quick or o.frames else [t for t in see.choose(times, a, step, min(60, round(n * 1.6)), span)[0] if all(abs(t - g) > 0.05 for g in got)]
        scan, times = (times, a), got
    grid = o.grid or (1 if len(times) <= 1 else 2 if len(times) <= 4 else 3)
    r = {"cuts": cuts, "n": 0, "sheets": [], "text": None, "read": []}
    shots = see.stills(f, times, crop)
    r["n"] = len(shots)
    if not o.no_frames:
        r["sheets"] = see.sheets(shots, out, max(1, min(6, grid)))
    if not o.no_text:
        def read():
            log("reading the text on the screen")
            eng = see.reader(3, o.quick)
            seen = see.read_text(shots, eng)
            for i in range(0, len(more), 12):                      # a dozen at a time, so memory stays small
                seen += see.read_text(see.stills(f, more[i:i + 12], crop), eng)
            return sorted(seen)
        got = safe("text", read)
        if bad(got):
            r["text_failed"] = got["failed"]
        else:
            if not crop:                                            # remembered for `find`, whatever part was looked at
                old = {round(t, 2): l for t, l in load(d, "screen") or []}
                old.update({round(t, 2): l for t, l in got})
                save(d, "screen", sorted([t, l] for t, l in old.items()))
            r["text"], r["read"] = see.new_lines(got, scan), got
    return r


# ------------------------------------------------------------------ the report
def timeline(snd, pic, meta, t0, t1, people):
    """Everything in the order it happens."""
    ev = []
    w = snd.get("words")
    if w and not bad(w):
        cur = None
        for r in w["rows"]:                                         # sentences of one speaker without a pause are one paragraph
            if cur and r.get("s") == cur["s"] and r["a"] - cur["b"] < 1.5 and r["b"] - cur["a"] < 28 and not r.get("unsure") and not cur["u"]:
                cur["t"] += " " + r["t"]; cur["b"] = r["b"]
            else:
                cur = {"a": r["a"], "b": r["b"], "t": r["t"], "s": r.get("s"), "u": r.get("unsure")}
                ev.append((cur["a"], 1, "said", cur))
    for t, ls in (pic.get("text") or []):
        ev.append((t, 0, "shown", ls))
    s = snd.get("sounds")
    if s and not bad(s):
        for a, b, k, p in s["events"]:
            ev.append((a, 2, "heard", (a, b, k, p)))
    for t, name in meta.get("chapters") or []:
        if t0 <= t < t1 and name:
            ev.append((t, -1, "chapter", name))
    out = []
    for t, _, k, v in sorted(ev, key=lambda e: (e[0], e[1])):
        if k == "said":
            who = f" (speaker {v['s']})" if people > 1 and v["s"] else ""
            out.append(f"{ts(t, True)}  SAID{who}{' [unsure]' if v['u'] else ''}: {v['t']}")
        elif k == "shown":
            out.append(f"{ts(t, True)}  SHOWN: " + " / ".join(v))
        elif k == "heard":
            out.append(f"{ts(t, True)}-{ts(v[1], True)}  HEARD: {v[2]} ({v[3]:.0%})")
        else:
            out.append(f"{ts(t)}  == CHAPTER: {v}")
    return out


def report(o):
    began = time.time()
    d = home_of(o.source)
    if o.refresh:
        for p in d.glob("*.json"):
            p.unlink()
    meta = get(o.source, d, o.height or 720, o.refresh, o.cookies_from_browser)
    f = Path(meta["file"])
    info = probe(f)
    if not info["video"] and not info["audio"]:
        sys.exit("There is no picture and no sound in that file.")
    if info["dur"] <= 0:
        sys.exit("The length of that file cannot be read (it may be damaged or unfinished).")
    t0, t1 = max(0.0, secs(o.start) or 0.0), min(info["dur"], secs(o.end) or info["dur"])
    if t1 - t0 < 0.05:
        sys.exit(f"Nothing between {ts(t0)} and {ts(t1)}: the video is {ts(info['dur'])} long.")
    whole = t0 <= 0.05 and t1 >= info["dur"] - 0.05
    crop = None
    if o.crop:
        crop = [float(v) for v in o.crop.split(",")]
        if len(crop) != 4 or min(crop) < 0 or min(crop[2:]) <= 0 or crop[0] + crop[2] > 1.001 or crop[1] + crop[3] > 1.001:
            sys.exit("--crop needs x,y,w,h as fractions of the picture, e.g. 0.5,0,0.5,0.5 for the top right quarter.")
    out = fresh_dir(o.out)
    closer = bool(o.at or crop or o.every)                          # a closer look at the picture: the sound is already known
    with ThreadPoolExecutor(2) as ex:
        a = ex.submit(safe, "sound", listen, f, d, o, t0, t1, whole) if info["audio"] and not closer else None
        v = ex.submit(safe, "picture", look, f, d, o, t0, t1, whole, out, crop) if info["video"] and not (o.no_frames and o.no_text) else None
        snd, pic = a.result() if a else {}, v.result() if v else {}
    people = 0
    if snd.get("turns") and not bad(snd["turns"]) and snd.get("words") and not bad(snd["words"]):
        import hear
        snd["words"]["rows"], people = hear.assign(snd["words"]["rows"], snd["turns"])
    if snd.get("words") and not bad(snd["words"]):
        snd["words"]["rows"] = [r for r in snd["words"]["rows"] if r["b"] > t0 and r["a"] < t1]
        if whole and not (load(d, "said") and "caption" in snd["words"]["by"]):
            save(d, "said", [[r["a"], r["b"], r["t"], r.get("s")] for r in snd["words"]["rows"]])
    P = []
    P.append(f"# {meta['title']}")
    P.append(" | ".join(str(x) for x in (meta.get("by"), meta.get("date"), f"length {ts(info['dur'])}", f"{info['w']}x{info['h']}" if info["video"] else "sound only", None if whole else f"looked at {ts(t0, True)}-{ts(t1, True)}") if x))
    if meta.get("description") and whole and not closer:
        P.append("Description (written by the uploader): " + re.sub(r"\s+", " ", meta["description"])[:500])
    if pic.get("sheets"):
        P.append(f"\n## Pictures: {pic['n']} moments on {len(pic['sheets'])} sheet(s). OPEN EACH ONE with the Read tool; the time is on every picture")
        P += [f"{p}   ({ts(a, True)} to {ts(b, True)})" for p, a, b in pic["sheets"]]
        if pic["cuts"]:
            c = pic["cuts"]
            P.append(f"{len(c)} cuts" + (": " + ", ".join(ts(t, True) for t in c) if len(c) <= 25 else f", one every {(t1 - t0) / len(c):.1f} s on average"))
    elif bad(pic):
        P.append(f"\nThe picture could not be read: {pic['failed']}")
    elif not info["video"]:
        P.append("\nThere is no picture, only sound.")
    if pic.get("text_failed"):
        P.append("The text on the screen could not be read: " + pic["text_failed"])
    notes = []
    if not info["audio"]:
        notes.append("The site handed over no sound for this video. It may well have sound when played there: do not call it silent." if is_url(o.source) else "There is no sound track.")
    elif snd.get("silent") or snd.get("none"):
        notes.append("The sound track is silent.")
    elif bad(snd):
        notes.append("The sound could not be read: " + snd["failed"])
    elif not closer:
        w, s, l = snd.get("words"), snd.get("sounds"), snd.get("loud")
        if bad(w):
            notes.append("Speech could not be transcribed: " + w["failed"])
        elif w and w["rows"]:
            n = sum(len(r["t"].split()) for r in w["rows"]); talk = sum(max(0.3, r["b"] - r["a"]) for r in w["rows"])
            notes.append(f"Speech: {n} words, language {w['lang']}, written down by {w['by'] if 'caption' in w['by'] else 'speech model ' + w['by']}, {60 * n / talk:.0f} words a minute" + (f", {people} speakers told apart by voice" if people > 1 else ", one speaker" if people == 1 else "") + ".")
            weak = sorted({x for r in w["rows"] for x in r.get("weak", [])})
            if weak:
                notes.append("Words it was unsure of (check names and numbers against the screen): " + ", ".join(weak[:15]))
        elif w:
            notes.append("No speech was found.")
        if bad(s):
            notes.append("Other sounds could not be recognised: " + s["failed"])
        elif s and s["music"]:
            notes.append("Music: " + ", ".join(f"{ts(a, True)}-{ts(b, True)}" for a, b in s["music"][:12]))
        for m in snd.get("music") if isinstance(snd.get("music"), list) else []:
            x = ([f"about {m['bpm']} beats a minute"] if m["bpm"] else []) + ([f"key {m['key']}" + (f" or {m['or']}" if m["or"] else "")] if m["key"] else [])
            if x:
                notes.append(f"  {ts(m['a'], True)}-{ts(m['b'], True)}: " + ", ".join(x) + " (estimates)")
        if l:
            if l["quiet"]:
                notes.append("Silence: " + ", ".join(f"{ts(a, True)}-{ts(b, True)}" for a, b in l["quiet"][:12]) + (f" and {len(l['quiet']) - 12} more" if len(l["quiet"]) > 12 else ""))
            if l["peaks"]:
                notes.append("Suddenly loud: " + ", ".join(f"{ts(t, True)} (+{q} dB)" for t, q in l["peaks"]))
        if s and not bad(s) and s["sparse"]:
            notes.append("Long recording: other sounds were sampled, a short one can be missed.")
        if o.speakers is None and not o.quick and (t1 - t0) > 1800 and not o.deep:
            notes.append("Speakers were not told apart (over 30 minutes; add --deep or --speakers N to do it).")
    if notes:
        P.append("\n## Sound")
        P += notes
    lines = timeline(snd, pic, {} if closer else meta, t0, t1, people)
    full = "\n".join(lines)
    if lines:
        P.append("\n## Timeline (SAID = speech, SHOWN = text that appears on the screen, HEARD = other sounds; machine-read, can contain mistakes)")
        if len(full) > 24000:
            (out / "timeline.txt").write_text(full, encoding="utf-8")
            P.append(f"The whole timeline is long ({len(lines)} lines, {len(full) // 4} tokens or so): READ {out / 'timeline.txt'} in parts, or use `find`. It begins:")
            P.append(full[:6000].rsplit("\n", 1)[0])
        else:
            P.append(full)
    P.append(f"\n(took {time.time() - began:.0f} s; kept in {out})")
    txt = "\n".join(P)
    (out / "report.md").write_text(txt, encoding="utf-8")
    if whole and not closer and not (o.no_speech or o.no_text or o.no_sounds):
        save(d, "full", True)
    save(d, "last", {"title": meta["title"], "source": meta["source"], "dur": info["dur"], "at": time.time()})
    print(txt)


# ------------------------------------------------------------------ finding a moment
def score(q, text):
    """1 = the phrase is there; lower for the words of it, spelled a little differently or apart."""
    a, b = q.lower().strip(), text.lower()
    if a in b or re.sub(r"[\W_]+", "", a) and re.sub(r"[\W_]+", "", a) in re.sub(r"[\W_]+", "", b):
        return 1.0
    qs, ws = re.findall(r"\w+", a), re.findall(r"\w+", b)
    if not qs or not ws:
        return 0.0
    hit = 0.0
    for x in qs:
        m = max(1.0 if x == y else 0.9 if len(x) > 3 and (y.startswith(x) or x.startswith(y) and len(y) > 3) else difflib.SequenceMatcher(None, x, y).ratio() * 0.95 if len(x) > 3 and abs(len(x) - len(y)) < 3 else 0 for y in ws)
        hit += m if m >= 0.76 else 0
    return 0.95 * hit / len(qs)


def moments(d, q, floor):
    r = [(score(q, t), a, f"SAID{f' (speaker {s})' if s else ''}", t) for a, b, t, s in load(d, "said") or []]
    last = set()
    for t, ls in load(d, "screen") or []:
        now = {l for l in ls if score(q, l) >= floor}
        r += [(score(q, l), t, "SHOWN", l) for l in now - last]
        last = now
    s = load(d, "sounds")
    r += [(score(q, k), a, "HEARD", f"{k} until {ts(b, True)}") for a, b, k, p in (s or {}).get("events", [])] if s and not bad(s) else []
    best = {}
    for x in r:
        if x[0] >= floor and x[0] > best.get((x[1], x[2]), (0,))[0]:
            best[x[1], x[2]] = x
    return sorted(best.values(), key=lambda x: (-round(x[0], 1), x[1]))


def find(argv):
    p = argparse.ArgumentParser(prog="watch.py find")
    p.add_argument("source"); p.add_argument("words"); p.add_argument("--max", type=int, default=9); p.add_argument("--no-frames", action="store_true"); p.add_argument("--out")
    o = p.parse_args(argv)
    d = home_of(o.source)
    if not load(d, "full"):
        import contextlib, io
        log("not watched in full yet: doing that first")
        with contextlib.redirect_stdout(io.StringIO()):
            report(options([o.source]))
    m = moments(d, o.words, 0.62)
    if not m:
        print(f'"{o.words}" was not found in what is said, shown or heard. It can still be in the picture itself: look at the sheets, or read text more densely with --deep.')
        return
    print(f'{len(m)} moment(s) for "{o.words}" in {load(d, "meta")["title"]}' + (f", the best {o.max}" if len(m) > o.max else "") + ":")
    m = sorted(m[:o.max], key=lambda x: x[1])
    for s, t, k, x in m:
        print(f"{ts(t, True)}  {k}: {x[:300]}" + ("" if s >= 0.99 else f"   [close match, {s:.0%}]"))
    f = Path(load(d, "meta")["file"])
    if not o.no_frames and f.exists() and probe(f)["video"]:
        import see
        shots = see.stills(f, sorted({round(t + 0.1, 2) for _, t, _, _ in m}))
        for s, _, _ in see.sheets(shots, fresh_dir(o.out), 1 if len(shots) < 2 else 2 if len(shots) < 5 else 3, "found"):
            print("picture:", s)


def library():
    r = []
    for d in (CACHE / "library").glob("*"):
        l = load(d, "last")
        if l:
            r.append((l["at"], d, l))
    return sorted(r, key=lambda x: -x[0])


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return
    inside = Path(sys.prefix).resolve() == base.VENV.resolve()
    if a[0] == "doctor" and not inside:
        for x in ("ffmpeg", "ffprobe", "node"):
            print(f"{x:9}", shutil.which(x) or ("MISSING" + (" (only YouTube needs it)" if x == "node" else ": install ffmpeg")))
    missing = [x for x in ("ffmpeg", "ffprobe") if not shutil.which(x)]
    if missing and a[0] != "doctor":
        sys.exit("ffmpeg is needed and was not found. Windows: winget install Gyan.FFmpeg   Mac: brew install ffmpeg   Linux: apt install ffmpeg")
    base.bootstrap(__file__)
    if a[0] == "doctor":
        from importlib.metadata import version
        for x in ("yt-dlp", "faster-whisper", "sherpa-onnx", "rapidocr"):
            print(f"{x:15}", version(x))
        size = sum(p.stat().st_size for p in CACHE.rglob("*") if p.is_file() and "venv" not in p.parts)
        print(f"{len(library())} videos kept, {size / 1e9:.1f} GB in {CACHE} (delete its 'library' and 'runs' folders to free it)")
    elif a[0] == "find":
        find(a[1:])
    elif a[0] == "search":
        q = " ".join(a[1:]); n = 0
        for _, d, l in library():
            m = moments(d, q, 0.8)[:4]
            if m:
                n += 1
                print(f"\n{l['title']}  [{l['source']}]")
                for s, t, k, x in sorted(m, key=lambda x: x[1]):
                    print(f"  {ts(t, True)}  {k}: {x[:220]}")
        if not n:
            print(f'"{q}" was not found in the {len(library())} videos watched so far.')
    elif a[0] == "list":
        for at, d, l in library():
            print(time.strftime("%Y-%m-%d %H:%M", time.localtime(at)), ts(l["dur"]), l["title"], f"[{l['source']}]")
    elif a[0] == "forget":
        d = home_of(a[1])
        shutil.rmtree(d)
        print("Forgotten. (A file of your own is not touched.)")
    else:
        report(options(a))


if __name__ == "__main__":
    main()
