# web/

Browser frontend for viewing the stream and receiving alerts.

- Plain HTML/JS, no framework
- HLS playback via hls.js with native Safari fallback
- Server-Sent Events (SSE) for real-time alerts from detection
- Served by nginx on the Pi

## Key decisions (from OpenBabyMonitor research)

- Safari/iOS natively supports HLS -- set video.src directly when hls.js not supported
- NoSleep.js to prevent screen dimming on iPhone
- Web Audio API bandpass filter for baby-relevant frequencies on playback
- SSE for push notifications (detection alerts, mode changes)
- Self-signed SSL cert for HTTPS (required for some browser APIs)
