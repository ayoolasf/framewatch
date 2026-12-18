---
name: framewatch
description: Watch a video the token-cheap way and understand it like a person would. Use when the user gives a TikTok, Instagram reel, YouTube, Vimeo or X link, or a local video file, and wants to know what is in it, why it works, or how to copy it (ads, hooks, pacing, on-screen text, CTA). Captions first, frames at real cuts tiled into one timestamped sheet (~1,500 tokens), cached per video so follow-up questions are nearly free.
---

# framewatch

Script: `scripts/framewatch.py` (Python 3.10+, needs ffmpeg/ffprobe and Pillow; yt-dlp for links; faster-whisper only for videos without captions).
Call it with the Python that has those packages, e.g. `python -X utf8 <skill-dir>/scripts/framewatch.py <url-or-file>`.

## First pass (always)

1. Run `framewatch.py <url-or-file>` (add `--ad` for an ad or marketing analysis).
   - If it prints `CACHED brief`, answer from that brief. Do not re-run or re-read the sheets unless the question needs something the brief lacks.
2. Read every sheet image it lists (one 4x4 sheet per video up to 2 min; up to 4 for long videos). Each tile is labelled `#n m:ss`, `cut` marks a frame next to a scene change. The first tiles are always 0 to 3 s (the hook); the last tile is always the final frame (the CTA/end card).
3. Use the printed numbers as facts: cuts per minute, first cut, average and longest shot, words per minute, loudness, pauses, views/likes/comments, sound name. They are approximate (say "about").
4. Write the brief to the `brief.md` path it prints, in the format below, then answer the user from it. Writing the brief is what makes the next question cheap.

Do not read the frames folder one by one, and do not read a long transcript file unless the question needs the words.

## Zoom only when needed (second pass)

- `framewatch.py zoom <id> --from 0:00 --to 0:03 --n 8` : a 4x2 sheet of one moment (~730 tokens vertical). Use for "what exactly happens in the hook", small text, fast sequences.
- `framewatch.py frame <id> --at 0:12` : one frame at up to 1024 px (~300 to 800 tokens) for reading fine print or a product shot.
- `framewatch.py compare <id> <id> ...` : one line of numbers per cached video plus its sheet path. Read only the sheets you need.
- `framewatch.py list` : cached videos.

If the transcript says whisper is running in the background, carry on with the visuals and read `transcript.txt` later; do not wait or poll. Use `--wait-transcript` only when the words are the whole question.

## Brief format (brief.md)

```
# <creator>: "<title or first line>" (<platform>, <length>, <views> views, <likes> likes, <sound>)
Hook 0-3 s: what is seen, first words, on-screen text. Hook type.
Beats: 4 to 8 lines "m:ss-m:ss: what happens (shot, text, line said)".
Pacing: cuts/min, avg shot, first cut, words/min, one-word verdict.
On-screen text: main caption lines and their style.
CTA: words, time, form (said, text, both).
Audio: voiceover / talking head / music, loudness, pauses.
Ask me: 3 cheap follow-ups (zoom the hook, read the end card, compare with <id>).
```

## Ad mode (`--ad`), add these lines

- Hook type: question, bold claim, pattern break, pain point, demo first, social proof, call-out.
- Angle and offer: who it is for and what they get.
- Proof: numbers, testimonial, demo, authority, none.
- CTA and friction: what the viewer must do and how hard it is.
- Format: talking head, faceless captions, screen recording, UGC, motion graphics, mixed.
- Pacing verdict for its length; platform fit (captions on, safe zones).
- Engagement: likes and comments per view when views are known.
- Copy: 3 bullets. Avoid: 3 bullets.

## Notes

- Costs (measured): reel first pass about 2,000 to 2,500 tokens; 10 min video about 8,000 to 9,000; a cached repeat costs only the brief.
- Instagram usually downloads without login; if it fails, add `--cookies-browser firefox` (Chrome cookies are often locked on Windows).
- TikTok may need `pip install curl_cffi` for yt-dlp's browser impersonation.
- Cache: `~/.cache/framewatch/<id>/` (set `FRAMEWATCH_CACHE` to move it). `--fresh` redoes a video.
