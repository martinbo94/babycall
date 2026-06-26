# Stream latency measurements

End-to-end latency from camera/mic capture on the Pi to playback in the browser. Measured via the live latency badge in the UI, which compares `Date.now()` to the HLS EXT-X-PROGRAM-DATE-TIME of the currently-playing frame. Requires Pi and client to be NTP-synced (they are on a typical LAN, to within a few ms).

Test methodology: open `babycall.local` in a browser, let the stream stabilize for ~30 seconds, read the latency badge several times, take the median.

| Iteration | Change | Median latency | Δ from previous |
|-----------|--------|----------------|-----------------|
| 0 — Baseline | `hls_time=1`, `hls_list_size=2`, `intra=24`, default ffmpeg flags, hls.js `liveSyncDurationCount=1` | ~13s (climbs to 20s, catches up) | — |
| 1 — Shorter segments + keyframes | `hls_time=0.5`, `hls_list_size=3`, `intra=12` (combined: shorter segments only work if keyframes match) | median=4.97s, p95=9.44s, range=-2.16s..9.44s, n=220 *(pre-filter, includes negative outliers)* | **−8s** ✅ |
| 1b — Same change, remeasured | (no code change, just re-measure after adding negative-sample filter to stats) | median=8.58s, p95=8.58s, range=4.76s–8.58s, n=119 | Confirms iter 1 was ~8s, not 5s — the filter was already off |
| 1c — Real keyframe-aligned segments | Replaced `-use_wallclock_as_timestamps 1` with `-f h264 -framerate 24` so ffmpeg derives PTS from frame counts. With wallclock-of-arrival, burst pipe reads collapsed frame timestamps and HLS muxer refused to cut sub-4s segments. Diagnosed by inspecting `#EXTINF` durations in the playlist | median=9.42s, p95=9.42s, range=9.38s–9.42s, n=190 | ~0s on median but variance dropped from ~hundreds-of-ms to **40ms** — no more catch-up jumps, stream is now smooth |
| 2 — ffmpeg low-latency flags | `-fflags nobuffer+flush_packets`, `-flags low_delay`, `-flush_packets 1` | median=10.19s, p95=10.21s, range=6.91s–10.22s, n=216 | TBD (compare to 1c) |
| 3 — hls.js tuning | `liveSyncDuration=0.6`, `maxBufferLength=2`, `backBufferLength=0`, `liveDurationInfinity=true` (combined: target live-edge, clamp forward buffer) | median=9.42s, p95=9.43s, range=9.41s–9.44s, n=241 | 0s on raw measurement; **manual hand-over-camera test later showed real latency was actually ~12s**, NOT 1.4s as initially calibrated. The 8s gap between Pi clock and playlist PDT was REAL pipeline delay, not measurement bias. |
| 4 — Restore wallclock timestamps + framerate hint | Re-added `-use_wallclock_as_timestamps 1` alongside `-f h264 -framerate 24`. | median=4.15s, p95=5.56s, range=0.08s–6.16s, n=196 (45 negatives dropped) — **but segments went back to 4s**. Better number on the badge but worse real latency. Reverted. |
| 5 — Iter 1c restored + bad PDT calibration | Reverted to iter 1c ffmpeg config + added JS calibration that subtracted PDT-vs-realtime gap from measurements. | median=1.39s (displayed) but **manual test showed real latency was still ~12s**. Calibration was wrong: I assumed the gap was measurement bias when it was real publish delay. Calibration removed. |
| 6 — Investigate the actual ~12s pipeline delay | Added Pi-side latency probe (`tools/latency_probe.py`) that samples the playlist directly, no browser needed. Diagnosed: ffmpeg muxer was logging "Timestamps are unset in a packet" — raw h264 input had no PTS, ffmpeg was guessing. | Pre-fix Pi-side p50 confirmed ~8s. Fix below. |
| 7 — Switch rpicam-vid → ffmpeg from raw h264 to MPEG-TS | `apt install rpicam-apps` (was `-lite`, lacked libav). Then `rpicam-vid --codec libav --libav-format mpegts -o -`. MPEG-TS carries per-frame PTS from libcamera capture timestamps. ffmpeg gets real timing, no `-fflags +genpts` hacks. | **Pi-side p50 = 0.34s, p95 = 4.97s (settling), segment_duration = 0.500s** | **−7.7s** ✅✅✅ Real Pi-side latency now sub-second. Total end-to-end (incl. browser) likely 2-4s. |

## Iteration 8 — the audio-mux segment-ballooning investigation

Adding the ALSA `babymic` audio to the HLS mux (video stays `-c:v copy`) makes
~30–40% of segments balloon to ~5–7s, after a clean ~5–6s startup window. The
balloons cause hls.js stalls and pushed end-to-end latency back to ~18s.
Video-only HLS is flawless: rock-solid 0.5s segments, sub-second Pi-side.

Diagnosed with `tools/seg_experiment.sh` (long sampled runs) + an ffmpeg
`-loglevel debug` capture. **Root cause: two independent free-running hardware
capture clocks** (the camera/libcamera clock via `rpicam-vid`, and the USB-mic
ALSA clock) are muxed by one ffmpeg. They drift; ffmpeg's output **sync queue
(`sq`)** continuously tries to reconcile them and periodically dumps a batched
~5s segment when it can't. The debug log shows both inputs entering the `sq`
sync queue, clean cuts every 0.512s for ~5s, then degradation. (Aside: the ALSA
input's start time is the epoch wallclock under `-use_wallclock_as_timestamps`,
but that offset is normalized away before the sync queue, so it's not the direct
trigger — the drift is.)

**No ffmpeg muxer/timestamp flag fixes it** while keeping `-c:v copy` + a
separate live ALSA input. Tested head-to-head over 40–60s sampled windows each:

| Variant | Change | Balloon rate | Verdict |
|---------|--------|-------------|---------|
| control | production config | ~27–39% (5–7s) | baseline |
| `-max_interleave_delta 0` | (this is *backwards* — 0 = buffer forever) | ~35% | worse-direction |
| `-max_interleave_delta 100000` | 100ms finite release | ~30% | no effect |
| `+split_by_time` | cut on any frame | median collapses to 0.04s (1 frame) + still 5s balloons | pathological |
| `aresample=async=1` vs `async=1000` | drift compensation | byte-identical | inert |
| audio native ts vs wallclock | timestamp source | identical | inert |
| both inputs wallclock | co-reference clocks | n=11, one 15.9s segment | worse (bursty-pipe PTS collapse) |
| no `-af` filtergraph | drop resample filter | ~33% | inert (sq not from filter) |
| `-muxdelay 0 -muxpreload 0` | cut muxer preload | ~27% | no effect |
| `-fflags +nobuffer+flush_packets` | low-latency buffering | ~35% | no effect |
| stop `babycall-detect` (mic contention) | remove 2nd dsnoop reader | unchanged | not the cause |

**Conclusion:** the ballooning is intrinsic to muxing two free-running live
clocks. The fix is architectural — a single capture clock — not a flag. This
matches the "audio sharing options" in CLAUDE.md; "audio in HLS" was always
future scope, not v1. The video-only path (iter 7) remains the stable baseline.

`tools/seg_experiment.sh` is the reusable harness for this (run on the Pi with
`babycall-stream` stopped; it samples EXTINF durations per candidate variant).

## Iteration 9 — switch to WebRTC (go2rtc): problem dissolved

Acted on the iter-8 conclusion. Replaced the entire `rpicam-vid | ffmpeg → HLS`
pipeline with **go2rtc serving WebRTC**. go2rtc owns the A/V merge and does its
own RTP timestamping (single authoritative clock, the way OBS/pro encoders work),
so the dual-clock sync-queue ballooning simply doesn't exist. And WebRTC is
per-frame RTP — no segments to balloon, and far lower latency than HLS.

- Video: `rpicam-vid` H.264 is **passed through untouched** (no transcode → low
  Pi CPU). Audio: ffmpeg captures the shared `babymic` dsnoop device and encodes
  **Opus** (mandatory for Safari WebRTC; it won't take AAC).
- **Measured end-to-end latency: sub-0.5s, "almost instant"** (hand test in the
  browser), down from ~18s. A/V stays in sync indefinitely — no balloons.
- iPhone Safari and desktop browsers both supported (WebRTC). Cry detection
  unaffected: go2rtc reads the mic via dsnoop, so detect.py still shares it.

Config: `stream/go2rtc.yaml`, service `pi/babycall-go2rtc.service`. The page
reaches go2rtc's signaling WebSocket via nginx reverse-proxy (`/go2rtc/` → wss),
so the HTTPS UI has no mixed-content issue; WebRTC media is DTLS-SRTP straight to
the Pi on UDP 8555. The old HLS path (`stream/start.sh`, `babycall-stream`) is
retired/disabled but kept in the tree for reference.

**This is the resolution. HLS latency tuning (iters 0–7) and the audio-mux
investigation (iter 8) are history now that delivery is WebRTC.**

## Iteration 10 — second camera (C270 as a 2nd angle)

Added `babycam2`: the C270 USB webcam as a video-only second angle (audio stays
on `babycam`). Findings, with `tools/load_probe.py`:

- **The Pi 4 handles 2 cameras easily.** System CPU went 9% (1 cam) → ~17%
  (2 cams), SoC 56°C → 60°C, **no throttling**, ~83% CPU idle. Room for more.
- **HW encoder (`h264_v4l2m2m`) does run two contexts** (rpicam cam1 + a 2nd
  encode) — that wasn't the blocker.
- **But `h264_v4l2m2m` broke WebRTC playback**: it emits High profile with
  SPS/PPS only once at start (→ "non-existing PPS" / frozen first frame in the
  browser). `-bsf:v dump_extra=freq=keyframe` made it decode but it still froze.
- **The C270's MJPEG output delivers corrupt frames** ("unable to decode APP
  fields") — raw **YUYV** capture is clean (steady 15fps).
- **Fix that works:** YUYV input + **software libx264 baseline** (constrained
  baseline, `-tune zerolatency`, `-g 15`). Universally WebRTC-decodable, and
  cheap at 640×480/15 (~24% of one core; system load unchanged vs HW). Both
  cams confirmed live + advancing in the browser. See `stream/go2rtc.yaml`.

Lesson: for go2rtc WebRTC, encoder *profile + inline parameter sets* matter more
than HW-vs-SW. libx264 baseline is the safe default; the Pi has CPU to spare.

## Notes on the measurement

- The badge updates 4× per second
- Green if <2s, yellow 2-4s, red >4s
- Safari uses `video.getStartDate()` + `video.currentTime`
- Other browsers (hls.js path) track each fragment's `programDateTime` from FRAG_CHANGED events
- Clock skew between Pi and browser shows up as constant offset — if you see a baseline of -500ms, that's clock skew, real latency is ~500ms higher

## What's NOT measured here

- Input-side latency (mic → ALSA → ffmpeg) is small (~10-50 ms) and not separately captured
- The latency we read is "ffmpeg input timestamp → browser playback wallclock"
- For practical baby-monitor purposes this is what matters
