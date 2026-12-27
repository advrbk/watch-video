"""Shared bits: places, times, the skill's own environment, getting and probing a video."""
import hashlib, json, os, re, subprocess, sys, tarfile, time, urllib.request
from pathlib import Path

CACHE = Path(os.environ.get("WATCH_VIDEO_HOME") or Path.home() / ".cache" / "watch-video")
VENV = CACHE / "venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PKGS = ["yt-dlp[default]", "faster-whisper", "sherpa-onnx", "rapidocr", "onnxruntime", "numpy", "pillow"]
REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
SR = 16000


def log(*a):
    print("[watch]", *a, file=sys.stderr, flush=True)


def bootstrap(script):
    """Re-run inside the skill's own environment; build or complete it when something is missing."""
    mark = VENV / "packages.txt"
    want = "\n".join(PKGS)
    if not VENV_PY.exists() or not mark.exists() or mark.read_text() != want:
        log("setting up the skill's own environment (first run: a few minutes)")
        CACHE.mkdir(parents=True, exist_ok=True)
        if not VENV_PY.exists():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        subprocess.run([str(VENV_PY), "-m", "pip", "install", "-q", "--disable-pip-version-check", *PKGS], check=True)
        mark.write_text(want)
    if Path(sys.prefix).resolve() != VENV.resolve():
        sys.exit(subprocess.run([str(VENV_PY), os.path.abspath(script), *sys.argv[1:]]).returncode)


def update_downloader():
    """yt-dlp ages fast. At most once a day; true when a newer one was installed."""
    mark = VENV / "updated.txt"
    if mark.exists() and time.time() - mark.stat().st_mtime < 86400:
        return False
    log("the download failed: checking for a newer downloader")
    v = lambda: subprocess.run([str(VENV_PY), "-c", "import yt_dlp.version as v;print(v.__version__)"], capture_output=True, text=True).stdout
    old = v()
    subprocess.run([str(VENV_PY), "-m", "pip", "install", "-q", "-U", "--disable-pip-version-check", "yt-dlp[default]"])
    mark.write_text("x")
    return v() != old


def secs(t):
    if t is None or t == "":
        return None
    v = 0.0
    for p in str(t).strip().split(":"):
        v = v * 60 + float(p)
    return v


def ts(t, frac=False):
    t = max(0.0, float(t))
    if frac:
        t = round(t, 1)
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    sec = f"{s:04.1f}" if frac else f"{int(s):02d}"
    return f"{h}:{m:02d}:{sec}" if h else f"{m}:{sec}"


def model_file(path, sub):
    """A model from the sherpa-onnx releases, downloaded once. Archives are unpacked; returns the folder or file."""
    d = CACHE / "models"
    d.mkdir(parents=True, exist_ok=True)
    name = path.rsplit("/", 1)[1]
    out = d / (name[:-8] if name.endswith(".tar.bz2") else name)
    if (out / sub if sub else out).exists():
        return out
    log("downloading", name.split(".tar")[0], "(once)")
    tmp = d / (name + ".part")
    urllib.request.urlretrieve(REL + path, tmp)
    if name.endswith(".tar.bz2"):
        with tarfile.open(tmp) as t:
            t.extractall(d, filter="data")
        tmp.unlink()
    else:
        tmp.replace(out)
    return out


# ------------------------------------------------------------------ one folder per video
def is_url(s):
    return bool(re.match(r"https?://", s, re.I))


def local_path(s):
    s = re.sub(r"^/([a-zA-Z])/", r"\1:/", s) if os.name == "nt" else s
    return Path(s).expanduser().resolve()


def home_of(source):
    if is_url(source):
        u = re.sub(r"[?&](si|feature|utm_[a-z]+|t|start|pp|ab_channel)=[^&#]*", "", source.strip()).rstrip("?&")
        m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/))([\w-]{11})", u)
        k = "yt:" + m.group(1) if m else u
    else:
        f = local_path(source)
        if not f.is_file():
            sys.exit(f"No such file: {f}")
        st = f.stat()
        k = f"{f}|{st.st_size}|{int(st.st_mtime)}"
    d = CACHE / "library" / hashlib.sha256(k.encode()).hexdigest()[:16]
    d.mkdir(parents=True, exist_ok=True)
    return d


def load(d, name):
    try:
        return json.loads((d / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(d, name, v):
    tmp = d / f"{name}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / f"{name}.json")
    return v


# ------------------------------------------------------------------ getting it
def get(source, d, height=720, refresh=False, browser=None):
    meta = load(d, "meta")
    if meta and not refresh and Path(meta["file"]).exists() and meta.get("height", 0) >= (height if is_url(source) else 0):
        return meta
    if not is_url(source):
        f = local_path(source)
        return save(d, "meta", {"file": str(f), "title": f.name, "source": str(f), "added": time.time()})
    try:
        return fetch(source, d, height, browser)
    except SystemExit:
        raise
    except Exception as e:
        text = re.sub(r"\x1b\[[0-9;]*m", "", str(e))
        if not re.search(r"Unsupported URL|Private video|members|Sign in|login|DRM|not available in your|copyright|removed", text, re.I) and update_downloader():
            sys.exit(subprocess.run([str(VENV_PY), *sys.argv]).returncode)
        sys.exit("Could not download it: " + re.sub(r"^(ERROR:\s*)+", "", text)[:600])


class Quiet:
    def debug(self, m): pass
    info = warning = error = debug


def fetch(url, d, height, browser):
    import yt_dlp
    o = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "playlist_items": "1", "logtostderr": True,
         "outtmpl": str(d / f"video{height}.%(ext)s"), "merge_output_format": "mkv", "retries": 5, "fragment_retries": 5, "concurrent_fragment_downloads": 4, "logger": Quiet(),
         "format": f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b", "js_runtimes": {"node": {}, "deno": {}}}
    if browser:
        o["cookiesfrombrowser"] = (browser,)
    log("downloading")
    with yt_dlp.YoutubeDL(o) as y:
        info = y.extract_info(url, download=False)
        if info.get("entries") is not None:
            info = next((e for e in info["entries"] if e), None)
        if not info:
            sys.exit("No video found at that link.")
        if info.get("is_live"):
            sys.exit("That is a live stream. Try again when it has ended.")
        if (info.get("duration") or 0) > 6 * 3600:
            sys.exit("That video is over 6 hours long; download a part of it first.")
        info = y.process_ie_result(info, download=True)
        caps = captions(y, info)
    files = [p for p in d.glob(f"video{height}.*") if p.suffix not in (".part", ".ytdl", ".json")]
    if not files:
        sys.exit("The download produced no file.")
    if caps:
        save(d, "captions", caps)
    return save(d, "meta", {"file": str(max(files, key=lambda p: p.stat().st_size)), "height": height, "source": url, "title": info.get("title") or url,
                            "by": info.get("uploader") or info.get("channel"), "date": info.get("upload_date"), "description": (info.get("description") or "")[:3000],
                            "chapters": [[c.get("start_time") or 0, c.get("title")] for c in info.get("chapters") or []], "added": time.time()})


def captions(y, info):
    """The site's own captions: written by a person first, else the automatic ones in the spoken language."""
    lang = (info.get("language") or "en").split("-")[0]
    for kind in ("subtitles", "automatic_captions"):
        for k, fmts in sorted((info.get(kind) or {}).items(), key=lambda kv: (kv[0].split("-")[0] != lang, len(kv[0]))):
            if k == "live_chat" or (k.split("-")[0] != lang):
                continue
            f = next((x for x in fmts if x.get("ext") == "json3"), None)
            if not f:
                continue
            try:
                j = json.loads(y.urlopen(f["url"]).read().decode("utf-8"))
            except Exception:
                return None
            rows = []
            for e in j.get("events", []):
                t = "".join(s.get("utf8", "") for s in e.get("segs") or []).replace("\n", " ").strip()
                if t:
                    a = e["tStartMs"] / 1000
                    rows.append([a, a + e.get("dDurationMs", 2000) / 1000, t])
            for i in range(len(rows) - 1):
                rows[i][1] = min(rows[i][1], rows[i + 1][0])
            return {"by_person": kind == "subtitles", "lang": k, "rows": rows} if rows else None
    return None


def probe(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(f)], capture_output=True)
    if r.returncode:
        sys.exit("ffmpeg cannot read that file: " + r.stderr.decode("utf-8", "replace")[:300])
    j = json.loads(r.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    dur = float(j["format"].get("duration") or (v or a or {}).get("duration") or 0)
    w = h = 0
    if v:
        w, h = int(v["width"]), int(v["height"])
        if any(abs(int(s.get("rotation", 0))) in (90, 270) for s in v.get("side_data_list", [])):
            w, h = h, w
    return {"video": bool(v), "audio": bool(a), "dur": dur, "w": w, "h": h}
