"""The sound: words, who says them, other sounds, music, loudness."""
import os, subprocess
from base import SR, model_file

TAG = "sherpa-onnx-ced-mini-audio-tagging-2024-04-19"
SPEECHY = {"Speech", "Speech synthesizer", "Narration, monologue", "Male speech, man speaking", "Female speech, woman speaking", "Conversation", "Inside, small room", "Silence", "Outside, urban or manmade", "Child speech, kid speaking"}
MUSICY = {"Music", "Musical instrument", "Drum machine", "Drum", "Drum kit", "Synthesizer", "Techno", "Electronic music", "Background music", "Theme music", "Soundtrack music", "Ambient music", "Song", "Singing"}


def load_audio(f, t0, t1):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t0}", "-t", f"{t1 - t0}", "-i", str(f), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.float32).copy()


def transcribe(x, t0, model, lang, threads):
    """Sentences with word times (the plain segment times can be seconds off after a pause)."""
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    import logging, re, warnings
    warnings.filterwarnings("ignore")
    logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
    from faster_whisper import WhisperModel
    m = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=threads)
    seg, info = m.transcribe(x, language=lang, vad_filter=True, beam_size=1 if len(x) > 600 * SR else 5, condition_on_previous_text=False, word_timestamps=True)
    rows, cur = [], []
    for s in seg:
        bad = s.avg_logprob < -1.0 or s.compression_ratio > 2.6
        for w in s.words or []:
            if cur and w.start - cur[-1][1] > 1.2:
                rows.append(cur); cur = []
            cur.append((w.start + t0, w.end + t0, w.word, w.probability, bad))
            if re.search(r"[.!?…。？！][\"')\]]?$", w.word) or (len(cur) > 24 and re.search(r"[,;:]$", w.word)) or len(cur) > 45:
                rows.append(cur); cur = []
    if cur:
        rows.append(cur)
    out = []
    for r in rows:
        weak = [w[2].strip() for w in r if w[3] < 0.35 and len(w[2].strip()) > 3]
        out.append({"a": round(r[0][0], 2), "b": round(r[-1][1], 2), "t": "".join(w[2] for w in r).strip(), "w": [[round(w[0], 2), round(w[1], 2), w[2]] for w in r],
                    **({"unsure": True} if r[0][4] or len(weak) > len(r) / 3 else {}), **({"weak": weak[:4]} if weak else {})})
    return {"lang": info.language, "p": round(info.language_probability, 2), "by": model, "rows": [r for r in out if r["t"]]}


def speakers(x, t0, count=0):
    """[(start, end, number)]: who speaks when, by voice only."""
    import numpy as np, sherpa_onnx as so
    seg = model_file("speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2", "model.onnx")
    emb = model_file("speaker-recongition-models/wespeaker_en_voxceleb_CAM++.onnx", None)
    q = seg / "model.int8.onnx"
    c = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(q if q.exists() else seg / "model.onnx")), num_threads=2),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=2),
        clustering=so.FastClusteringConfig(num_clusters=count or -1, threshold=0.75), min_duration_on=0.3, min_duration_off=0.5)
    run = lambda y: [(round(s.start + t0, 2), round(s.end + t0, 2), int(s.speaker)) for s in so.OfflineSpeakerDiarization(c).process(y).sort_by_start_time()]
    if not count and len(x) > 300 * SR:                           # five samples first: one voice in all of them needs no full pass
        n = 25 * SR
        got = run(np.concatenate([x[int(k):int(k) + n] for k in np.linspace(0, len(x) - n, 5)]))
        talk = {s: sum(b - a for a, b, q in got if q == s) for _, _, s in got}
        if sum(v >= 3 for v in talk.values()) < 2:
            return [(t0, t0 + len(x) / SR, 0)]
    return run(x)


def assign(rows, turns):
    """Give every sentence its speaker; a sentence spoken by two people is split at the change. Returns the number of speakers."""
    talk = {}
    for a, b, s in turns:
        talk[s] = talk.get(s, 0) + b - a
    total = sum(talk.values()) or 1
    real = {s for s, v in talk.items() if v >= max(1.5, 0.02 * total)}        # a cough is not a person
    if len(real) < 2:
        return rows, len(real)
    def who(a, b):
        best, bv = None, 0
        for c, d, s in turns:
            if s in real and min(b, d) - max(a, c) > bv:
                best, bv = s, min(b, d) - max(a, c)
        return best
    names, out = {}, []
    for r in rows:
        last, parts = None, []
        for w in r.get("w") or [[r["a"], r["b"], r["t"]]]:
            s = who(w[0], w[1])
            s = last if s is None else s
            if parts and (s == parts[-1][0] or s is None or parts[-1][0] is None):
                parts[-1][1].append(w)
                parts[-1][0] = parts[-1][0] if parts[-1][0] is not None else s
            else:
                parts.append([s, [w]])
            last = s
        big = [p for p in parts if len(p[1]) >= 3]
        if len(parts) > 1 and len(big) < 2:                           # stray words: the whole sentence goes to who said most of it
            parts = [[max(parts, key=lambda p: len(p[1]))[0], [w for p in parts for w in p[1]]]]
        for s, ws in parts:
            n = names.setdefault(s, len(names) + 1) if s is not None else None
            out.append({**r, "a": ws[0][0], "b": ws[-1][1], "t": "".join(w[2] for w in ws).strip(), "w": ws, "s": n})
    return out, len(names)


def sounds(x, t0):
    """What is heard besides words, in 2 s steps, neighbours joined: [[start, end, name, confidence]], and how much is speech / music."""
    import numpy as np, sherpa_onnx as so
    d = model_file(f"audio-tagging-models/{TAG}.tar.bz2", "class_labels_indices.csv")
    q = d / "model.int8.onnx"
    at = so.AudioTagging(so.AudioTaggingConfig(model=so.AudioTaggingModelConfig(ced=str(q if q.exists() else d / "model.onnx"), num_threads=2), labels=str(d / "class_labels_indices.csv"), top_k=6))
    win = 3 * SR
    step = max(2 * SR, len(x) // 500)
    open_, done, music, speech, n = {}, [], [], 0, 0
    for i in range(0, max(1, len(x) - SR // 2), step):
        w = x[i:i + win]
        a, b = t0 + i / SR, t0 + min(len(x), i + step) / SR
        if len(w) < SR // 2 or float(np.sqrt(np.mean(w ** 2))) < 0.0008:
            continue
        n += 1
        st = at.create_stream(); st.accept_waveform(SR, w)
        ev = {e.name: e.prob for e in at.compute(st)}
        speech += max((ev.get(k, 0) for k in SPEECHY), default=0) > 0.4
        if max((ev.get(k, 0) for k in MUSICY), default=0) > 0.35:
            music.append([a, b])
        for k, p in ev.items():
            if p < 0.3 or k in SPEECHY:
                continue
            o = open_.get(k)
            if o and a - o[1] <= step / SR + 0.1:
                o[1], o[2], o[3] = b, max(o[2], p), o[3] + 1
            else:
                if o:
                    done.append((o[0], o[1], k, o[2], o[3]))
                open_[k] = [a, b, p, 1]
    done += [(o[0], o[1], k, o[2], o[3]) for k, o in open_.items()]
    ev = [[round(a, 1), round(b, 1), k, round(float(p), 2)] for a, b, k, p, c in sorted(done) if p >= 0.45 or c >= 2]
    j = []
    for a, b in music:
        if j and a - j[-1][1] < 2.5:
            j[-1][1] = b
        else:
            j.append([a, b])
    return {"events": ev, "music": [[round(a, 1), round(b, 1)] for a, b in j if b - a >= 4], "speech_share": round(speech / max(1, n), 2), "sparse": step > win}


def music(x, t0, parts):
    """Tempo and key of the longest musical stretches: measured from the signal, not guessed from the title."""
    import numpy as np
    out = []
    for a, b in sorted(parts, key=lambda p: p[0] - p[1])[:3]:
        y = x[int((a - t0) * SR):int((min(b, a + 60) - t0) * SR)]
        if len(y) < 5 * SR:
            continue
        n, h = 1024, 128
        f = np.lib.stride_tricks.sliding_window_view(y, n)[::h] * np.hanning(n)
        m = np.log1p(20 * np.abs(np.fft.rfft(f, axis=1)))
        on = np.maximum(0, np.diff(m, axis=0)).mean(1)
        on = np.maximum(0, on - np.convolve(on, np.ones(63) / 63, "same"))
        ac = np.fft.irfft(np.abs(np.fft.rfft(on, 2 * len(on))) ** 2)[:len(on)]
        fr = SR / h
        bpms = np.arange(60, 190, 0.5)
        def sc(b_):                                                  # a beat repeats after 1, 2, 4 periods
            v = 0
            for k in (1, 2, 4):
                q = 60 * fr / b_ * k
                i = int(q)
                if i + 2 < len(ac):
                    v += max(ac[max(0, i - 1):i + 3]) / k ** 0.3
            return v * np.exp(-0.5 * (np.log2(b_ / 118) / 0.75) ** 2)
        s = np.array([sc(b_) for b_ in bpms]); bi = int(s.argmax())
        strong = float(ac[max(1, int(60 * fr / bpms[bi]) - 2):int(60 * fr / bpms[bi]) + 3].max() / (ac[0] + 1e-9))
        N = 8192
        g = np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(y, N)[::4096] * np.hanning(N), axis=1))
        hz = np.fft.rfftfreq(N, 1 / SR); ok = (hz > 100) & (hz < 2000)
        ch = np.bincount((np.round(69 + 12 * np.log2(hz[ok] / 440)).astype(int) % 12), weights=np.sqrt(g[:, ok]).sum(0) * 0 + (g[:, ok] ** 1.0).mean(0), minlength=12)
        maj = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]); mi = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
        r = sorted(((float(np.corrcoef(np.roll(p, k), ch)[0, 1]), "C C# D D# E F F# G G# A A# B".split()[k] + nm) for k in range(12) for p, nm in ((maj, " major"), (mi, " minor"))), reverse=True)
        out.append({"a": a, "b": b, "bpm": round(float(bpms[bi])) if strong > 0.12 else None, "key": r[0][1] if r[0][0] > 0.6 else None, "or": r[1][1] if r[0][0] - r[1][0] < 0.05 else None})
    return out


def loudness(x, t0):
    import numpy as np
    k = SR // 10
    n = len(x) // k
    if n < 10:
        return None
    db = 20 * np.log10(np.maximum(np.sqrt((x[:n * k].reshape(n, -1) ** 2).mean(1)), 1e-5))
    loud = db[db > -50]
    typ = float(np.median(loud)) if len(loud) else -90.0
    quiet, s = [], None
    for i, q in enumerate(list(db < max(-52, typ - 32)) + [False]):
        if q and s is None:
            s = i
        elif not q and s is not None:
            if i - s >= 15:
                quiet.append([round(t0 + s / 10, 1), round(t0 + i / 10, 1)])
            s = None
    peaks = []
    for i in np.argsort(-db):
        if db[i] < typ + 9 or len(peaks) >= 8:
            break
        t = t0 + i / 10
        if all(abs(t - p[0]) > 3 for p in peaks):
            peaks.append([round(float(t), 1), round(float(db[i] - typ))])
    return {"typical": round(typ), "quiet": quiet, "peaks": sorted(peaks)}
