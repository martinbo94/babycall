# Babycall

A self-hosted baby monitor running on a Raspberry Pi: **low-latency WebRTC video + audio** to any browser on the home network, plus **on-device cry detection** that pushes real-time alerts to the page.

- 📹 **Two camera angles** — CSI camera (with audio) + a USB webcam as a second angle
- ⚡ **~0.4s end-to-end latency** over WebRTC (vs ~18s the old HLS approach hit)
- 👂 **Cry detection** — YAMNet (TFLite) listening continuously, alerting the browser via SSE
- 📱 Works in **iPhone Safari** and desktop browsers; dark, night-friendly UI (Norwegian)
- 🔁 **Auto-start** — everything runs under systemd, restarts on failure and on boot

> Local/LAN use. The stream is served over the home network only.

## How it works

```
 CSI camera ──rpicam-vid (H.264)──┐
                                  ├─► go2rtc ──WebRTC──► browser
 C270 mic ───ffmpeg (Opus)────────┤            (~0.4s)
 C270 cam ───ffmpeg (libx264)─────┘

 C270 mic ──► detect.py (YAMNet) ──► SSE /events ──► browser alert (banner + sound)
              (shares the mic via an ALSA dsnoop device)

 nginx: serves web/ (HTTPS) + the SSE endpoint, and reverse-proxies go2rtc signaling at /go2rtc/
```

**go2rtc** owns the audio/video merge and does its own RTP timestamping, which is why WebRTC stays in sync where muxing two free-running capture clocks into HLS did not. The full latency/streaming investigation is in [`LATENCY.md`](LATENCY.md).

## Hardware

- Raspberry Pi 4 Model B (2GB), Raspberry Pi OS Lite (Trixie / Debian 13, 64-bit)
- Raspberry Pi Camera Module V2 **NoIR** (CSI) — primary angle, "Kamera 1"
- Logitech C270 USB webcam — doubles as the **microphone** (cry detection + stream audio) and a **second video angle**, "Kamera 2"

## Software

`go2rtc` (WebRTC) · `rpicam-apps` · `ffmpeg` (Opus audio + the 2nd-camera encode) · `nginx` · Python + `ai-edge-litert` (TFLite/YAMNet) · vanilla HTML/JS frontend.

## Deploy

From a machine on the same network as the Pi (with SSH access to `martinbo94@babycall.local`):

```bash
./deploy.sh              # rsync to the Pi, install configs + systemd services, restart
./deploy.sh --measure    # also runs a post-deploy WebRTC health check
```

`deploy.sh` fetches the `go2rtc` binary if it's missing, installs `pi/asound.conf`, `pi/nginx.conf`, and the `babycall-go2rtc` / `babycall-detect` / `babycall-sse` services, and sets up the self-signed HTTPS cert.

## Use

Open in a browser on the same network:

- **Web UI:** `https://babycall.local` — both camera angles, cry-detection status, 24h timeline, and event log
- **go2rtc panel (debug):** `http://babycall.local:1984`

The page keeps a live WebRTC connection open; cry detection fires an in-page banner + alert sound while the page is open. (Browser push notifications additionally require the self-signed cert to be *trusted* on the device — a clicked-through cert is not enough.)

## Project layout

| Path | What |
|------|------|
| `stream/go2rtc.yaml` | WebRTC config: 2 cameras + Opus audio (the live pipeline) |
| `stream/start.sh` | Retired ffmpeg→HLS script, kept for reference |
| `detection/` | Cry-detection ML (`detect.py`, YAMNet via `ai-edge-litert`) |
| `web/` | Frontend (`index.html` + go2rtc's `video-rtc.js` / `video-stream.js`, PWA `sw.js`/`manifest.json`) |
| `pi/` | systemd units, `nginx.conf`, `asound.conf` (the `babymic` dsnoop shared-mic config) |
| `tools/` | `load_probe.py` (CPU/temp), plus HLS-era diagnostics |
| `deploy.sh` | Sync + provision the Pi |

## Docs

- [`CLAUDE.md`](CLAUDE.md) — architecture, hardware notes, design decisions, future ideas
- [`LATENCY.md`](LATENCY.md) — the streaming/latency iteration log (why it's WebRTC + 2 cameras now)
