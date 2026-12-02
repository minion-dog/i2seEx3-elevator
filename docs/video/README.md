# The video

`ex3-demo.mp4` is the hand-in video (PLAN M5): 46 seconds, 1920x1080, H.264, no sound. It is a recording of the real race page playing its tour, made by a tool, so it can be made again after any change. With `?tour=1` the page shows each caption in a bar at the bottom of the window (about 1.4 rem, 31 px in the video), below the drawing, so it covers nothing of the race.

| File | What it is |
|---|---|
| `ex3-demo.mp4` | The video |
| `captions.he.srt` | The five beats with their Hebrew captions and times, for a player that shows subtitles |
| `../../web/tour.json` | The script: what the page does at each second, and each caption in Hebrew and English |

## The five beats

| Time | Beat | On screen |
|---|---|---|
| 0 to 7 s | Who | `video_4_floors` starts at x1 |
| 7 to 20 s | What was asked | The burst at the lobby: Nearest elevator fills E1 and leaves one passenger behind |
| 20 to 28 s | The approach | Paused on R6 with "Why this elevator?" open: E1 costs 24.2, E2 costs 19.7 |
| 28 to 33 s | How to run | The rest of the race at x10 |
| 33 to 46 s | The result | The demo scenario `office_morning` (the office tower, one seed) at x100, then paused at 08:30 with R41's "Why this elevator?" open. The captions give the numbers of the comparison set (40 scenarios) and say so; the page's own comparison panel shows the same 8 rows. The line "real-board run pending" (in Hebrew) |

The line "real-board run pending" is drawn over the video by `ffmpeg`, not by the page, in the empty middle of the top bar. It stays until a clip of the real board is added (`BOARD_CLIP_DONE` in `tools/make_video.py`). That run waits for Maor.

## Make it again

```
python tools/make_video.py                 # runs the demo (with the comparison) into a temporary folder, then records
python tools/make_video.py --page out/demo.html   # records a page made already (it must hold web/tour.json)
python -m pytest tests/test_video.py       # the checks: length, captions, tour, numbers
```

It needs Node with the `playwright` package and its Chromium, `ffmpeg` and `ffprobe`, and the font DejaVu Sans for the pending line. The build machine has them. It takes about 90 seconds.
