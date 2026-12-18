"""framewatch: let Claude watch a video cheaply.

Captions first, frames picked at real cuts (always the hook and the ending),
tiled into timestamped contact sheets sized for Claude's image tokens, plus
pacing and audio numbers. Everything is cached per video, so asking again is free.

usage:
  framewatch.py <url-or-file> [--ad] [--fresh] [--wait-transcript] [--no-transcribe] [--cookies-browser NAME]
  framewatch.py zoom <id> --from 0:00 --to 0:03 [--n 8]
  framewatch.py frame <id> --at 0:12
  framewatch.py compare <id> <id> [...]
  framewatch.py list

Needs ffmpeg/ffprobe and Pillow; yt-dlp for links; faster-whisper only when a video has no captions.
"""
import argparse, hashlib, json, math, os, pathlib, re, shutil, statistics, subprocess, sys

CACHE = pathlib.Path(os.environ.get("FRAMEWATCH_CACHE", pathlib.Path.home() / ".cache" / "framewatch"))
PATCH = 28  # Claude bills images in 28x28 px patches
LABEL_H = 16
TILES = {  # 4x4 sheet tile sizes in whole patches (width, height incl. label = multiple of 28)
    "vertical": (196, 364),   # sheet 784 x 1456  -> 1,456 tokens
    "landscape": (364, 224),  # sheet 1456 x 896  -> 1,664 tokens
    "square": (280, 280),     # sheet 1120 x 1120 -> 1,600 tokens
}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def tokens(w, h):
    return math.ceil(w / PATCH) * math.ceil(h / PATCH)


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def parse_time(s):
    parts = [float(p) for p in str(s).split(":")]
    return sum(p * 60 ** i for i, p in enumerate(reversed(parts)))


# ---------- identity and fetch ----------

def video_key(src):
    """Stable cache id: platform video id for links, content stamp for files."""
    p = pathlib.Path(src)
    if p.exists():
        st = p.stat()
        h = hashlib.sha1(f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:10]
        return f"{re.sub(r'[^A-Za-z0-9_-]+', '-', p.stem)[:40]}-{h}"
    for pat, pre in [(r"tiktok\.com/.*/video/(\d+)", "tt"), (r"(?:v=|youtu\.be/|shorts/|live/)([A-Za-z0-9_-]{11})", "yt"),
                     (r"instagram\.com/(?:[^/]+/)?(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", "ig"), (r"vimeo\.com/(\d+)", "vm"),
                     (r"(?:x|twitter)\.com/[^/]+/status/(\d+)", "x")]:
        m = re.search(pat, src)
        if m:
            return f"{pre}-{m.group(1)}"
    return "url-" + hashlib.sha1(src.encode()).hexdigest()[:12]


def fetch(src, d, cookies_browser=None):
    """Download a link into d (video.mp4, video.info.json, captions). Returns the video path."""
    cmd = [sys.executable, "-m", "yt_dlp", "-4", "--no-playlist", "--write-info-json", "--write-subs", "--write-auto-subs",
           "--sub-langs", "en.*,eng.*,en", "--convert-subs", "vtt", "-S", "res:720", "--merge-output-format", "mp4",
           "--sleep-requests", "1", "-o", str(d / "video.%(ext)s"), src]
    if cookies_browser:
        cmd[3:3] = ["--cookies-from-browser", cookies_browser]
    r = run(cmd)
    vids = [p for p in d.glob("video.*") if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")]
    if not vids:
        sys.exit("download failed:\n" + (r.stderr or r.stdout)[-1500:])
    return vids[0]


def probe(video):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(video)])
    j = json.loads(r.stdout or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        sys.exit(f"no video stream in {video}")
    has_audio = any(s.get("codec_type") == "audio" for s in j["streams"])
    return float(j["format"]["duration"]), int(v["width"]), int(v["height"]), has_audio


def orientation(w, h):
    return "vertical" if h > w * 1.2 else "landscape" if w > h * 1.2 else "square"


# ---------- transcript ----------

def parse_vtt(text):
    """VTT -> ['[m:ss] line'], dropping the rolling repeats auto-captions produce."""
    out, recent, cur = [], [], None
    for ln in text.splitlines():
        m = re.match(r"(?:(\d+):)?(\d+):(\d+)[.,]\d+\s+-->", ln)
        if m:
            h, mi, s = m.groups()
            cur = int(h or 0) * 3600 + int(mi) * 60 + int(s)
            continue
        txt = re.sub(r"<[^>]+>", "", ln).strip()
        if cur is None or not txt or txt.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) or txt in recent:
            continue
        out.append(f"[{cur // 60}:{cur % 60:02d}] {txt}")
        recent = (recent + [txt])[-3:]
    return out


def captions(d, info):
    vtts = sorted(d.glob("video*.vtt"))
    if not vtts:
        return None
    human = set((info or {}).get("subtitles") or {})
    vtts.sort(key=lambda p: 0 if p.suffixes[-2:-1] and p.suffixes[-2].strip(".") in human else 1)
    lines = parse_vtt(vtts[0].read_text(encoding="utf-8", errors="replace"))
    return "\n".join(lines) if lines else None


def transcribe(d, video):
    """faster-whisper large-v3 on CPU. Slow; meant to run in the background."""
    try:
        import numpy as np
        from faster_whisper import WhisperModel
    except ImportError:
        (d / "transcript.txt").write_text("(no captions, and faster-whisper is not installed: pip install faster-whisper)", encoding="utf-8")
        return
    # decode with ffmpeg ourselves: some PyAV versions break faster-whisper's own decoder
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    if not audio.size:
        (d / "transcript.txt").write_text("(no audio track)", encoding="utf-8")
        return
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    model = WhisperModel(os.environ.get("FRAMEWATCH_WHISPER", "large-v3"), device="cpu", compute_type="int8", cpu_threads=4)
    segs, _ = model.transcribe(audio, beam_size=5, vad_filter=True)
    lines = [f"[{int(s.start) // 60}:{int(s.start) % 60:02d}] {s.text.strip()}" for s in segs]
    (d / "transcript.txt").write_text("\n".join(lines) or "(no speech found)", encoding="utf-8")


def start_background_transcribe(d, video):
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW | 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
    log = open(d / "transcribe.log", "w", encoding="utf-8")  # a failed background run leaves its reason here
    subprocess.Popen([sys.executable, "-X", "utf8", __file__, "_transcribe", str(d), str(video)],
                     creationflags=flags, stdout=log, stderr=log, start_new_session=os.name != "nt")


# ---------- cuts and picks ----------

def scene_scores(video, d):
    # metadata=print:file needs a relative path on Windows (drive colons break filter args), so run in d
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(pathlib.Path(video).resolve()), "-an", "-vf",
         "scale=160:-2,select='gte(scene,0)',metadata=print:file=scores.txt", "-f", "null", "-"], cwd=d)
    pts, sc, t = [], [], None
    f = d / "scores.txt"
    for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            t = float(m.group(1))
        m = re.search(r"scene_score=([\d.]+)", line)
        if m and t is not None:
            pts.append(t); sc.append(float(m.group(1)))
    f.unlink(missing_ok=True)
    return pts, sc


def detect_cuts(pts, sc):
    """Cuts are local peaks above min(0.30, max(0.06, 4 x median)): hard cuts in busy footage, soft fades in calm footage."""
    if len(sc) < 3:
        return []
    thr = min(0.30, max(0.06, 4 * statistics.median(sc)))
    cuts = []
    for i in range(1, len(sc) - 1):
        if sc[i] >= thr and sc[i] >= sc[i - 1] and sc[i] >= sc[i + 1] and pts[i] > 0.2:
            if not cuts or pts[i] - cuts[-1] > 0.4:
                cuts.append(pts[i])
    return cuts


def pick_times(a, b, cuts, n, hook=False, ending=False, dur=None):
    """Up to n frame times in [a, b]: forced hook/ending frames, then mid-shot frames, then gap fill."""
    dur = dur or b
    end = min(b, dur - 0.05)
    forced = [t for t in ([0.0, 1.0, 2.0, 3.0] if hook else []) if a <= t < end]
    if ending:
        forced += [max(a, dur - 1.5), max(a, dur - 0.3)]
    bounds = [a] + [c for c in cuts if a < c < b] + [b]
    mids = sorted(((y - x, (x + y) / 2) for x, y in zip(bounds, bounds[1:])), reverse=True)  # longest shots first
    picks = sorted(set(round(t, 2) for t in forced))
    for _, m in mids:
        if len(picks) >= n:
            break
        if all(abs(m - p) > 0.4 for p in picks):
            picks.append(round(m, 2))
    while len(picks) < n:
        ps = sorted(picks + [a, end])
        gap, mid = max((y - x, (x + y) / 2) for x, y in zip(ps, ps[1:]))
        if gap < 0.3:
            break
        picks.append(round(mid, 2))
    return sorted(min(p, end) for p in picks)[:max(n, len(forced))]


def plan_sheets(dur):
    """One 4x4 sheet up to 2 min, then one per ~4 min, at most 4."""
    k = 1 if dur <= 120 else min(4, math.ceil(dur / 240))
    return [(dur * i / k, dur * (i + 1) / k) for i in range(k)]


# ---------- frames and sheets ----------

def grab(video, ts, w, d):
    f = d / "frames" / f"{ts:08.2f}_{w}.jpg"
    if not f.exists():
        f.parent.mkdir(exist_ok=True)
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{ts:.2f}", "-i", str(video), "-frames:v", "1",
             "-vf", f"scale={w}:-2", "-q:v", "3", str(f)])
    return f if f.exists() else None


def near_duplicate(a, b, limit=0.06):
    from PIL import Image, ImageChops, ImageStat
    x, y = (Image.open(p).convert("L").resize((16, 16)) for p in (a, b))
    return ImageStat.Stat(ImageChops.difference(x, y)).mean[0] / 255 < limit


def font(size):
    from PIL import ImageFont
    for name in ("arial.ttf", "DejaVuSans.ttf", "Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def make_sheet(video, times, orient, cols, rows, path, d, cuts=()):
    from PIL import Image, ImageDraw
    tw, th = TILES[orient]
    fh = th - LABEL_H
    W, H = cols * tw, rows * th
    img = Image.new("RGB", (W, H), "black")
    dr, fnt = ImageDraw.Draw(img), font(LABEL_H - 3)
    for i, ts in enumerate(times[:cols * rows]):
        f = grab(video, ts, tw, d)
        x, y = (i % cols) * tw, (i // cols) * th
        if f:
            fr = Image.open(f).convert("RGB")
            fr.thumbnail((tw, fh))
            img.paste(fr, (x + (tw - fr.width) // 2, y + (fh - fr.height) // 2))
        cut = " cut" if any(abs(ts - c) < 0.6 for c in cuts) else ""
        dr.text((x + 3, y + fh + 1), f"#{i + 1} {mmss(ts)}{cut}", fill="yellow", font=fnt)
    img.save(path, quality=82)
    return {"file": str(path), "px": f"{W}x{H}", "tokens": tokens(W, H), "times": [round(t, 2) for t in times[:cols * rows]]}


def dedupe(video, times, keep, w, d):
    out = []
    for t in times:
        f = grab(video, t, w, d)
        if not f:
            continue
        if out and t not in keep and near_duplicate(grab(video, out[-1], w, d), f):
            continue
        out.append(t)
    return out


# ---------- audio and metadata ----------

def audio_stats(video):
    a = run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-vn", "-af",
             "ebur128=framelog=quiet,silencedetect=n=-35dB:d=0.4", "-f", "null", "-"]).stderr
    lufs = re.findall(r"I:\s+(-?[\d.]+) LUFS", a)
    sil = [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", a)]
    return {"loudness_lufs": float(lufs[-1]) if lufs else None, "pauses": len(sil),
            "longest_pause_s": round(max(sil), 1) if sil else 0}


def meta(info):
    if not info:
        return {}
    keys = ["title", "uploader", "channel", "upload_date", "view_count", "like_count", "comment_count",
            "repost_count", "track", "artist", "webpage_url"]
    m = {k: info.get(k) for k in keys if info.get(k) not in (None, "")}
    desc = (info.get("description") or "").strip()
    if desc:
        m["description"] = desc[:400]
    return m


# ---------- commands ----------

def watch(args):
    src = args.source
    key = video_key(src)
    d = CACHE / key
    if args.fresh and d.exists():
        shutil.rmtree(d)
    brief = d / "brief.md"
    if brief.exists():
        print(f"CACHED brief for {key} (delete with --fresh):\n")
        print(brief.read_text(encoding="utf-8"))
        tr = d / "transcript.txt"
        if tr.exists() and "transcript" not in brief.read_text(encoding="utf-8").lower():
            print(f"\nTranscript file: {tr}")
        return
    d.mkdir(parents=True, exist_ok=True)
    summary_f = d / "summary.json"
    if summary_f.exists():
        s = json.loads(summary_f.read_text(encoding="utf-8"))
        s["mode"] = "ad" if args.ad else s.get("mode", "watch")
        return report(d, s)

    p = pathlib.Path(src)
    video = p.resolve() if p.exists() else fetch(src, d, args.cookies_browser)
    info_f = d / "video.info.json"
    info = json.loads(info_f.read_text(encoding="utf-8")) if info_f.exists() else None
    dur, w, h, has_audio = probe(video)
    orient = orientation(w, h)

    pts, sc = scene_scores(video, d)
    cuts = detect_cuts(pts, sc)
    shots = [0.0] + cuts + [dur]
    lens = [y - x for x, y in zip(shots, shots[1:])]

    sheets = []
    segs = plan_sheets(dur)
    for i, (a, b) in enumerate(segs):
        hook, ending = i == 0, i == len(segs) - 1
        cand = pick_times(a, b, cuts, 22, hook, ending, dur)
        keep = {cand[0], cand[-1]} if ending else {cand[0]}
        times = dedupe(video, cand, keep, TILES[orient][0], d)
        if len(times) > 16:  # spread down to 16, never losing the first or last frames
            idx = sorted({round(j * (len(times) - 1) / 15) for j in range(16)})
            times = [times[j] for j in idx]
        sheets.append(make_sheet(video, times, orient, 4, 4, d / f"sheet_{i + 1}.jpg", d, cuts))

    tr = captions(d, info)
    tr_source = "captions" if tr else None
    if tr:
        (d / "transcript.txt").write_text(tr, encoding="utf-8")
    elif has_audio and not args.no_transcribe:
        if args.wait_transcript:
            transcribe(d, video)
            tr = (d / "transcript.txt").read_text(encoding="utf-8")
            tr_source = "whisper large-v3"
        else:
            start_background_transcribe(d, video)
            tr_source = "whisper large-v3 running in background"

    words = len(re.sub(r"\[\d+:\d+\]", "", tr or "").split())
    s = {
        "id": key, "source": src, "video": str(video), "mode": "ad" if args.ad else "watch",
        "duration_s": round(dur, 1), "size": f"{w}x{h}", "orientation": orient,
        "cuts": [round(c, 2) for c in cuts], "cuts_per_min": round(len(cuts) / dur * 60, 1) if dur else 0,
        "avg_shot_s": round(sum(lens) / len(lens), 1), "first_cut_s": round(cuts[0], 1) if cuts else None,
        "longest_shot_s": round(max(lens), 1),
        "words_per_min": round(words / dur * 60) if tr and dur else None,
        "transcript": tr_source, "audio": audio_stats(video) if has_audio else None,
        "meta": meta(info), "sheets": sheets,
    }
    summary_f.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    report(d, s)


def report(d, s):
    tr_f = d / "transcript.txt"
    tr = tr_f.read_text(encoding="utf-8") if tr_f.exists() else ""
    m = s.get("meta", {})
    au = s.get("audio") or {}
    L = [f"# framewatch {s['id']} ({s['mode']} mode)",
         f"cache: {d}",
         f"length {s['duration_s']}s, {s['size']} {s['orientation']}"]
    if m:
        L.append("meta: " + ", ".join(f"{k}={v}" for k, v in m.items() if k != "description"))
        if m.get("description"):
            L.append(f"caption text: {m['description']}")
    L.append(f"pacing (approx): {len(s['cuts'])} cuts, {s['cuts_per_min']}/min, avg shot {s['avg_shot_s']}s, "
             f"first cut {s['first_cut_s']}s, longest shot {s['longest_shot_s']}s, words/min {s['words_per_min']}")
    if au:
        L.append(f"audio: loudness {au['loudness_lufs']} LUFS, {au['pauses']} pauses, longest {au['longest_pause_s']}s")
    L.append(f"\nSHEETS (Read each image; ~{sum(x['tokens'] for x in s['sheets'])} tokens total):")
    L += [f"- {x['file']}  ({x['px']}, ~{x['tokens']} tokens, {mmss(x['times'][0])}-{mmss(x['times'][-1])})" for x in s["sheets"]]
    tr_tok = len(tr) // 4
    if tr and tr_tok <= 3500:
        L += [f"\nTRANSCRIPT ({s['transcript']}, ~{tr_tok} tokens):", tr]
    elif tr:
        L += [f"\nTRANSCRIPT is long (~{tr_tok} tokens): {tr_f}  (Read it only if needed)"]
    else:
        L += [f"\nTRANSCRIPT: {s['transcript'] or 'none (no audio or captions)'}"
              + (f"; it will appear at {tr_f}" if s.get("transcript", "") and "background" in s["transcript"] else "")]
    L.append(f"\nNEXT: look at the sheets, then write the brief to {d / 'brief.md'} (format in SKILL.md).")
    print("\n".join(L))


def load(key):
    d = CACHE / key
    s = d / "summary.json"
    if not s.exists():
        sys.exit(f"no cached video '{key}'. Run framewatch on it first (ids: framewatch.py list)")
    return d, json.loads(s.read_text(encoding="utf-8"))


def zoom(args):
    d, s = load(args.id)
    a, b = parse_time(args.frm), parse_time(args.to)
    n = max(2, min(16, args.n))
    times = [a + (b - a) * i / (n - 1) for i in range(n)]
    cols = 4
    rows = math.ceil(n / cols)
    out = d / f"zoom_{a:.1f}-{b:.1f}_{n}.jpg"
    r = make_sheet(s["video"], times, s["orientation"], cols, rows, out, d, s["cuts"])
    print(f"{r['file']}  ({r['px']}, ~{r['tokens']} tokens)")


def frame(args):
    from PIL import Image
    d, s = load(args.id)
    t = parse_time(args.at)
    w, h = (int(x) for x in s["size"].split("x"))
    scale = min(1.0, 1024 / max(w, h))  # long edge 1024 keeps one frame under ~800 tokens
    fw = int(w * scale) // 2 * 2
    f = grab(s["video"], t, fw, d)
    if not f:
        sys.exit("could not grab that frame")
    iw, ih = Image.open(f).size
    print(f"{f}  ({iw}x{ih}, ~{tokens(iw, ih)} tokens)")


def compare(args):
    for k in args.ids:
        d, s = load(k)
        m = s.get("meta", {})
        print(f"{k}: {s['duration_s']}s {s['orientation']}, {s['cuts_per_min']} cuts/min, first cut {s['first_cut_s']}s, "
              f"wpm {s['words_per_min']}, views {m.get('view_count')}, likes {m.get('like_count')}, sound {m.get('track')}")
        print(f"   sheet: {s['sheets'][0]['file']}" + (f"   brief: {d / 'brief.md'}" if (d / 'brief.md').exists() else ""))


def list_cached(_):
    for d in sorted(CACHE.glob("*/summary.json")) if CACHE.exists() else []:
        s = json.loads(d.read_text(encoding="utf-8"))
        print(f"{s['id']}  {s['duration_s']}s  {(s.get('meta') or {}).get('title', s['source'])[:70]}"
              + ("  [brief]" if (d.parent / "brief.md").exists() else ""))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_transcribe"]:
        d = pathlib.Path(argv[1])
        try:
            return transcribe(d, argv[2])
        except BaseException as e:  # never fail silently: the report shows this instead of waiting forever
            (d / "transcript.txt").write_text(f"(transcription failed: {type(e).__name__}: {e}; see transcribe.log)", encoding="utf-8")
            raise
    cmds = {"zoom": zoom, "frame": frame, "compare": compare, "list": list_cached}
    if argv[:1] and argv[0] in cmds:
        ap = argparse.ArgumentParser(prog=f"framewatch {argv[0]}")
        if argv[0] in ("zoom", "frame"):
            ap.add_argument("id")
        if argv[0] == "zoom":
            ap.add_argument("--from", dest="frm", required=True)
            ap.add_argument("--to", required=True)
            ap.add_argument("--n", type=int, default=8)
        if argv[0] == "frame":
            ap.add_argument("--at", required=True)
        if argv[0] == "compare":
            ap.add_argument("ids", nargs="+")
        return cmds[argv[0]](ap.parse_args(argv[1:]))
    ap = argparse.ArgumentParser(prog="framewatch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="video link or local file")
    ap.add_argument("--ad", action="store_true", help="ad-analysis brief (hook, offer, proof, CTA, what to copy)")
    ap.add_argument("--fresh", action="store_true", help="ignore the cache and redo everything")
    ap.add_argument("--wait-transcript", action="store_true", help="when there are no captions, transcribe now instead of in the background")
    ap.add_argument("--no-transcribe", action="store_true", help="never run speech-to-text")
    ap.add_argument("--cookies-browser", help="pass browser cookies to yt-dlp (e.g. firefox) for logins such as Instagram")
    watch(ap.parse_args(argv))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
