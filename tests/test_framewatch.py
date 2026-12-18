"""Run: python -m pytest tests  (or: python tests/test_framewatch.py). The end-to-end test needs ffmpeg."""
import json, os, pathlib, shutil, subprocess, sys, tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "framewatch" / "scripts"))
import framewatch as fw  # noqa: E402


def test_parse_vtt_drops_rolling_repeats():
    vtt = "WEBVTT\nKind: captions\n\n00:00:00.000 --> 00:00:02.000\nhello there\n\n00:00:01.500 --> 00:00:03.000\nhello there\nhow are you\n\n01:05.000 --> 01:06.000\n<c>bye</c>\n"
    assert fw.parse_vtt(vtt) == ["[0:00] hello there", "[0:01] how are you", "[1:05] bye"]


def test_video_key():
    assert fw.video_key("https://www.tiktok.com/@a/video/7715081530145688835?x=1") == "tt-7715081530145688835"
    assert fw.video_key("https://youtu.be/dQw4w9WgXcQ") == "yt-dQw4w9WgXcQ"
    assert fw.video_key("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "yt-dQw4w9WgXcQ"
    assert fw.video_key("https://www.instagram.com/reel/DeeTqveA1Ao/") == "ig-DeeTqveA1Ao"


def test_detect_cuts_peaks_and_merge():
    pts = [i * 0.1 for i in range(100)]
    sc = [0.01] * 100
    sc[40], sc[41], sc[80] = 0.9, 0.5, 0.2  # one hard cut (with a tail) and one soft fade
    assert fw.detect_cuts(pts, sc) == [4.0, 8.0]


def test_pick_times_keeps_hook_and_ending():
    t = fw.pick_times(0, 34, [1.9, 5, 9, 14, 20, 26, 30], 16, hook=True, ending=True, dur=34)
    assert t[0] == 0.0 and 3.0 in t and t[-1] >= 33.5 and len(t) == 16 and t == sorted(t)


def test_plan_sheets_and_tokens():
    assert len(fw.plan_sheets(45)) == 1 and len(fw.plan_sheets(600)) == 3 and len(fw.plan_sheets(3600)) == 4
    for w, h in fw.TILES.values():
        assert w % 28 == 0 and h % 28 == 0
    assert fw.tokens(784, 1456) == 1456


def test_end_to_end_synthetic_video():
    if not shutil.which("ffmpeg"):
        print("skip: no ffmpeg")
        return
    tmp = pathlib.Path(tempfile.mkdtemp())
    os.environ["FRAMEWATCH_CACHE"] = str(tmp / "cache")
    fw.CACHE = tmp / "cache"
    vid = tmp / "clip.mp4"
    src = [x for c in ("black", "white", "red") for x in ("-f", "lavfi", "-i", f"color=c={c}:s=360x640:d=4:r=25")]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *src, "-f", "lavfi", "-i", "sine=f=440:d=12",
                    "-filter_complex", "[0][1][2]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", str(vid)], check=True)
    fw.main([str(vid), "--no-transcribe"])
    d = fw.CACHE / fw.video_key(str(vid))
    s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    assert [round(c) for c in s["cuts"]] == [4, 8], s["cuts"]
    assert s["orientation"] == "vertical" and s["sheets"][0]["px"] == "784x1456"
    assert s["sheets"][0]["times"][-1] >= 11.5  # the ending is always on the sheet
    fw.main(["zoom", s["id"], "--from", "0", "--to", "3", "--n", "8"])
    fw.main(["frame", s["id"], "--at", "0:05"])
    (d / "brief.md").write_text("cached brief", encoding="utf-8")
    fw.main([str(vid)])  # second ask prints the brief only
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f(); print("ok", name)
