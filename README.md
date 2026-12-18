# framewatch

A Claude Code skill that watches videos the way a person would, for a fraction of the tokens.

Give Claude a TikTok, Instagram reel, YouTube, Vimeo or X link, or a local video file. framewatch:

1. Takes the video's own captions first, and falls back to Whisper large-v3 (in the background) only when there are none.
2. Finds the real cuts with one cheap ffmpeg pass, then picks frames: always the first 3 seconds (the hook) and the final frame (the CTA), one per shot, near-duplicates dropped.
3. Tiles 16 frames into one timestamped contact sheet sized in Claude's 28 px image patches, so a reel costs about 1,500 image tokens instead of 25 separate screenshots.
4. Measures pacing and sound: cuts per minute, first cut, shot lengths, words per minute, loudness, pauses, plus views, likes and the sound name when the platform gives them.
5. Caches everything per video. Claude writes a short brief after looking, and any later question about that video costs only the brief.

There is also a zoom pass (a small sheet of one moment, or a single frame) for when a detail matters, an ad-analysis mode (hook type, offer, proof, CTA, format, what to copy) and a compare mode.

## What it costs

Measured with Claude's published image formula (ceil(w/28) x ceil(h/28) tokens):

- 30 to 60 s vertical reel: about 2,000 to 2,500 tokens for the first pass (one 784x1456 sheet = 1,456 tokens, plus transcript and numbers).
- 10 minute landscape video: about 8,000 to 9,000 tokens (three 1456x896 sheets plus transcript).
- Asking again about a video you have already watched: just the saved brief.

For comparison, skills that read 25 to 40 separate frames spend roughly 8,000 to 20,000 tokens on a single reel.

## Install

Needs Python 3.10+, ffmpeg and ffprobe on PATH, and:

```
pip install pillow yt-dlp curl_cffi
pip install faster-whisper   # optional: only for videos without captions
```

Then copy the skill folder into Claude Code:

```
git clone https://github.com/ayoolasf/framewatch
cp -r framewatch/framewatch ~/.claude/skills/framewatch
```

Ask Claude about any video link and it will use the skill. You can also run the script yourself:

```
python framewatch/scripts/framewatch.py "https://www.tiktok.com/@user/video/123" --ad
python framewatch/scripts/framewatch.py zoom tt-123 --from 0:00 --to 0:03
python framewatch/scripts/framewatch.py frame tt-123 --at 0:12
python framewatch/scripts/framewatch.py compare tt-123 yt-abc
```

## Tests

```
python tests/test_framewatch.py
```

The end-to-end test builds a 12 second clip with ffmpeg, so it needs no internet.

## Limits

- Cut counts come from ffmpeg's scene score and are approximate. Cuts between two shots of the same brightness can be missed.
- It does not tell music from speech beyond the sound name the platform reports.
- Instagram sometimes needs `--cookies-browser firefox`. Respect each platform's terms when downloading.

## Licence

MIT. Built by SilentFrame.
