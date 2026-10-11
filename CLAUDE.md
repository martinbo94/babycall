# Babycall

## Hardware

- Raspberry Pi 4 Model B, 2GB RAM (hostname: `babycall.local`, user: `martinbo94`, SSH enabled)
- Pi OS: Raspberry Pi OS Lite (Trixie/Debian 13, 64-bit)
- Camera: Raspberry Pi Camera Module V2 **NoIR** (connected via CSI) — IR-sensitive, needs IR LED illuminator for pitch-black night vision
- Logitech C270 webcam (USB) — vendor:product `046d:0825`, ALSA card `U0x46d0x825`, video at `/dev/video1`. Serves **two roles**: the shared microphone (cry detection + stream audio, via the `babymic` dsnoop device) **and** a second video angle ("Kamera 2"). Note: the mic and the 2nd angle physically move together — it's one device.
  - Earlier attempts: Delock 66279 lavalier (TRS/TRRS compatibility issues) + LogiLink UA0053 USB adapter — abandoned, kept as spares

## v1 Scope

1. **WebRTC stream** (go2rtc) — low-latency (~0.4s) video + audio from Pi, viewable in Safari on iPhone and desktop browsers. **Two angles**: CSI camera (`babycam` = Kamera 1, carries audio) + C270 (`babycam2` = Kamera 2, video-only). *(Originally HLS via ffmpeg; switched to WebRTC because ffmpeg can't mux the two free-running capture clocks without segment ballooning — see LATENCY.md iters 8–10.)*
2. **Cry detection** — TFLite model running continuously on Pi
3. **Web UI** — shows stream + detection status, plays alert sound on cry event
4. **Auto-start** — systemd services, restart on failure

Notification model: page stays open, stream audio acts as passive monitor,
cry detection triggers a loud distinct alert via SSE push to browser.

## Architecture

> **v1.1 streaming:** the HLS boxes in the diagram below are historical.
> Streaming is now **WebRTC via go2rtc** (`stream/go2rtc.yaml`,
> `pi/babycall-go2rtc.service`): `rpicam-vid` H.264 is passed through untouched
> + the mic is encoded to Opus, go2rtc merges them (owning the clock) and
> delivers WebRTC at ~0.4s. nginx still serves `web/` static + the SSE `/events`
> and reverse-proxies go2rtc signaling at `/go2rtc/` (so the HTTPS page reaches
> it over `wss://`). The detection → event-bus → SSE half below is unchanged.

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│ libcamera +  │     │  detection   │     │    nginx        │
│ ffmpeg       │────>│  (Python)    │────>│  (HLS + SSE)    │
│ (HLS to      │     │  reads ALSA  │     │                 │
│  tmpfs)      │     │  emits events│     │  web/ static    │
└─────────────┘     └──────┬───────┘     └────────┬────────┘
                           │                      │
                    ┌──────▼───────┐              │
                    │ event bus    │              │
                    │ (file/pipe)  │    SSE ◄─────┘
                    ├──────────────┤
                    │ → SSE handler│ ← v1
                    │ → ntfy       │ ← v2
                    │ → ...        │ ← future
                    └──────────────┘
```

Detection writes events to a simple JSON-lines file or Unix pipe.
Notification backends read from it independently. SSE handler is the
first backend; ntfy/push backends plug in later without changing detection.

## Future (not v1)

- ~~**Audio in HLS stream**~~ — **DONE in v1.1**: WebRTC carries synced audio. go2rtc and detect.py share the C270 mic via the `babymic` dsnoop device. The dual-clock muxing problem that blocked this under HLS is gone because go2rtc owns the A/V merge (LATENCY.md iters 8–9). The "audio sharing options" below are now historical.
- Night vision (IR LED board) — NoIR camera already in place, just needs an IR LED illuminator (940nm preferred for invisibility, 850nm gives sharper image on the IMX219)
- Tailscale for remote access — **decided 2026-09-13, not yet implemented**; research, options and implementation sketch in `REMOTE_ACCESS.md`
- HTTPS (self-signed) — needed if we ever want PWA, nice-to-have otherwise
- Cry reason classification (hungry/tired/pain) via Donate-a-Cry fine-tuned model — experimental

## Audio sharing options (for "audio in HLS stream")

Three ways to let both the HLS stream and the cry detector use the same mic:

1. **ALSA dsnoop via `/etc/asound.conf`** — both processes open ALSA independently, dsnoop multiplexes the hardware capture. No code change to detect.py or start.sh, just one config file. Standard Linux solution.
2. **ffmpeg as single source, FIFO out** — ffmpeg captures the mic once, outputs HLS *and* writes raw 16kHz mono PCM to a named pipe (`tee` muxer or multiple outputs). detect.py reads from the FIFO instead of ALSA. One audio source, fan out in userspace.
3. **detect.py as single source, FIFO out** — detect.py captures the mic, writes raw PCM to a FIFO, ffmpeg reads it as its audio input. Inverse of option 2.

Option 1 is the least code; option 2 is the most flexible (lets detect.py work on the *same* audio that goes to the browser, even slightly post-encode if we want).

## Tech Stack

rpicam-apps, go2rtc (WebRTC), ffmpeg (mic → Opus), nginx (static + SSE + reverse-proxy), Python + TFLite, HTML/JS frontend (Safari-compatible)

## Project Structure

- `stream/` — `go2rtc.yaml` (WebRTC: 2 cameras + Opus audio; the live pipeline) and `start.sh` (the retired ffmpeg→HLS script, kept for reference)
- `detection/` — cry detection ML (training on Mac, TFLite inference on Pi via `ai-edge-litert`)
- `web/` — frontend served by nginx: `index.html` + go2rtc's `video-rtc.js` / `video-stream.js` WebRTC player, plus `sw.js`/`manifest.json` (PWA)
- `pi/` — systemd units (`babycall-go2rtc`, `babycall-detect`, `babycall-sse`), `nginx.conf`, `asound.conf` (the `babymic` dsnoop shared-mic config)
- `tools/` — `load_probe.py` (CPU/temp), `seg_experiment.sh` + `latency_probe.py` (HLS-era diagnostics, kept)
- `LATENCY.md` — the full latency/streaming iteration log (read iters 7–10 for why it's WebRTC + 2 cameras now)

## Key Design Decisions (from OpenBabyMonitor research)

- Use `rpicam-vid | ffmpeg` for video (not the unmaintained `picam`)
- HLS: 1s segments, playlist size 3, delete_segments, no cache (low latency)
- AAC audio codec (not MP3)
- Write HLS segments to tmpfs (`/run/shm/babycall/`) to avoid SD card wear
- Cry detection audio captured separately from stream (decoupled)
- TFLite + XNNPACK for inference (not ONNX/OpenCV like OpenBabyMonitor)
- Log mel spectrograms: 64 bands, 8kHz, 125-3600Hz, ~2s windows
- 3 classes: cry, babble/laugh, ambient
- Temporal smoothing: N-of-M consecutive positives before alert
- Simple loudness threshold as no-ML fallback
- Safari plays HLS natively — use hls.js with native fallback
- SSE for real-time detection alerts to browser
- NoSleep.js to prevent iPhone screen dimming
- systemd for service lifecycle management

## Reference

[OpenBabyMonitor](https://github.com/lars-frogner/OpenBabyMonitor) by lars-frogner — Norwegian dev, Pi-based babycall with cry detection, HLS streaming, web UI. Streaming code in `/control`, detection in `/detection`, frontend in `/site`.
