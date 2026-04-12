# Babycall

## Hardware

- Raspberry Pi 4 Model B, 2GB RAM (hostname: `babycall.local`, user: `martinbo94`, SSH enabled)
- Pi OS: Raspberry Pi OS Lite (Trixie/Debian 13, 64-bit)
- Camera: Raspberry Pi Camera Module V2 (received, not yet connected)
- Mic: Delock 66279 Lavalier (omni, 3.5mm) — ordered
- USB Audio: LogiLink UA0053 (C-Media CM108) — ordered

## v1 Scope

1. **HLS stream** — video + audio from Pi, viewable in Safari on iPhone
2. **Cry detection** — TFLite model running continuously on Pi
3. **Web UI** — shows stream + detection status, plays alert sound on cry event
4. **Auto-start** — systemd services, restart on failure

Notification model: page stays open, stream audio acts as passive monitor,
cry detection triggers a loud distinct alert via SSE push to browser.

## Architecture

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

- Telegram bot for "phone in pocket" cry alerts (easiest push notification path — just HTTP POST from detect.py, both parents add the bot)
- Night vision (IR LED board)
- Two-way audio
- Recording / clip saving
- Tailscale for remote access
- HTTPS (self-signed) — needed if we ever want PWA, nice-to-have otherwise
- Cry reason classification (hungry/tired/pain) via Donate-a-Cry fine-tuned model — experimental

## Tech Stack

rpicam-apps, ffmpeg, nginx, Python + TFLite, HTML/JS frontend (Safari-compatible)

## Project Structure

- `stream/` — rpicam-vid + ffmpeg HLS pipeline
- `detection/` — cry detection ML (training on Mac, TFLite inference on Pi)
- `web/` — HTML/JS frontend served by nginx
- `pi/` — Pi setup scripts, systemd services, nginx config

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
