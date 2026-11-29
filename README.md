# Babycall

A self-hosted baby monitor on a Raspberry Pi 4: live video and sound to the phone with under half a second of delay, and a cry detector on the Pi that alerts the phone. Built for our own use at home.

<p align="center">
  <img src="docs/screenshot.png" width="300" alt="Babycall web UI on a phone: two camera tiles, a cry alert banner, cries per hour over the last 24 hours, and the event log with the kind of cry">
  <br>
  <sub>The web UI on a phone during a cry alert. Demo data; the video is left out on purpose.</sub>
</p>

## Highlights

- ⚡ **From ~18 s to ~0.4 s latency.** The first version streamed HLS and lagged ~18 s. Ten measured iterations later the stream is WebRTC through go2rtc, at ~0.4 s end-to-end with sound in sync. The full log, including what didn't work, is in [`LATENCY.md`](LATENCY.md).
- 👂 **Cry detection on the device.** YAMNet (TFLite) runs continuously on the Pi's CPU and scores the four AudioSet cry classes. N-of-M smoothing and a cooldown keep alerts from firing on a single cough. No audio leaves the house.
- 🔔 **Alerts that reach a locked phone.** Web push to every subscribed phone, plus optional Pushover critical alerts that sound through silent mode. Remote access goes through Tailscale with a trusted Let's Encrypt cert, so no ports are open to the internet.
- 🩺 **Watches itself.** Everything runs under systemd and restarts on failure. A health watchdog checks every 30 s that the detector runs, the mic isn't silent and both cameras are present. If something fails, it pushes «Babycall virker ikke».
- 📹 **Two camera angles** (a NoIR CSI camera + a USB webcam that also serves as the shared microphone), in a dark, night-friendly web UI for iPhone Safari and desktop (Norwegian).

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

From a machine on the same network as the Pi, with SSH access to it. First copy `deploy.env.example` to `deploy.env` and set at least `BABYCALL_USER` (the SSH user on the Pi). The Tailscale name and IP are read from the Pi when it is on a tailnet.

```bash
./deploy.sh              # rsync to the Pi, install configs + systemd services, restart
./deploy.sh --measure    # also runs a post-deploy WebRTC health check
```

`deploy.sh` fills in the user, IPs and Tailscale name in the Pi-side configs (the `@BABYCALL_*@` placeholders), fetches the `go2rtc` binary if it's missing, installs `pi/asound.conf`, `pi/nginx.conf`, and the `babycall-go2rtc` / `babycall-detect` / `babycall-sse` services, and sets up the self-signed HTTPS cert.

## Use

- **At home:** `https://babycall.local` (self-signed cert; push notifications won't register on it)
- **Anywhere, incl. at home:** `https://babycall.<tailnet>.ts.net` — needs the Tailscale app connected on the device. Trusted Let's Encrypt cert, so this is the address to add to the Home Screen and enable push from. See [REMOTE_ACCESS.md](REMOTE_ACCESS.md).
- **go2rtc panel (debug):** localhost-only on the Pi. `ssh -L 1984:localhost:1984 <user>@babycall.local`, then open `http://localhost:1984`.

The page keeps a live WebRTC connection open; cry detection fires an in-page banner + alert sound while the page is open, plus a push notification to every subscribed phone (delivered via Apple even when Tailscale is off).

Test a push without a crying baby: `ssh <user>@babycall.local python3 babycall/detection/test_push.py`

## Alerts

Every cry is sent two ways, plus a third that is optional:

- **In the open app:** red banner + a 3.5 s siren (when the sound button says «Lyd på»).
- **Web push** to every phone that turned on «Varsling» from the Tailscale address. Uses the standard iPhone notification sound; silenced by the ring/silent switch and by Focus modes unless Babycall is allowed in that Focus.
- **Pushover (optional):** a critical alert that sounds through silent mode and Do Not Disturb, repeating every 30 s until someone taps it (max 5 min).

The Pi also watches itself every 30 s (detector running, mic not silent, video service up, both cameras present) and pushes «Babycall virker ikke» when a problem lasts two checks in a row, then «Babycall virker igjen» when it clears. The page shows the same problems as an orange banner, plus «Mistet kontakt» when it stops hearing from the Pi.

### Turning on Pushover

1. Install **Pushover** on both phones and create an account on each (30-day trial, then a one-time purchase per platform).
2. On pushover.net, **Create an Application/API Token** named Babycall, and note the token.
3. Under **Groups**, create a delivery group containing both of you, and note the group key. One key then reaches both phones.
4. In the Pushover app on each phone: Settings → enable **Critical Alerts**.
5. Create `detection/pushover.env` (gitignored, never commit it):

   ```
   PUSHOVER_TOKEN=<application token>
   PUSHOVER_USER=<group key>
   ```

6. Run `./deploy.sh`. The push server log should then say `[pushover] enabled`:
   `ssh <user>@babycall.local journalctl -u babycall-sse -n 5`

### Tuning cry detection

Frames with any cry signal are logged per day under `/var/lib/babycall/scores/` (kept 30 days). After a few nights with real crying:

```bash
ssh <user>@babycall.local python3 babycall/tools/cry_scores.py
```

shows how many frames reached each score level, how many alerts fired, and which sound classes won near misses. Thresholds live at the top of `detection/detect.py`.

## Project layout

| Path | What |
|------|------|
| `stream/go2rtc.yaml` | WebRTC config: 2 cameras + Opus audio (the live pipeline) |
| `stream/start.sh` | Retired ffmpeg→HLS script, kept for reference |
| `detection/` | Cry-detection ML (`detect.py`, YAMNet via `ai-edge-litert`) |
| `web/` | Frontend (`index.html` + go2rtc's `video-rtc.js` / `video-stream.js`, PWA `sw.js`/`manifest.json`) |
| `pi/` | systemd units, `nginx.conf`, `asound.conf` (the `babymic` dsnoop shared-mic config) |
| `tools/` | `load_probe.py` (CPU/temp), plus HLS-era diagnostics |
| `deploy.sh` | Sync + provision the Pi (configured by `deploy.env`) |

## Docs

- [`CLAUDE.md`](CLAUDE.md) — architecture, hardware notes, design decisions, future ideas
- [`LATENCY.md`](LATENCY.md) — the streaming/latency iteration log (why it's WebRTC + 2 cameras now)

## License

MIT, see [`LICENSE`](LICENSE).
