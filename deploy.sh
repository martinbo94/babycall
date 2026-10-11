#!/usr/bin/env bash
# Sync babycall to Pi and configure services
#
# Usage:
#   ./deploy.sh             # normal deploy
#   ./deploy.sh --measure   # deploy, then run latency_probe.py and print result
#   ./deploy.sh --measure 60  # ditto with 60-second sample window
set -euo pipefail

PI="martinbo94@babycall.local"
REMOTE_DIR="/home/martinbo94/babycall"

MEASURE=0
MEASURE_DURATION=30
if [ "${1:-}" = "--measure" ]; then
    MEASURE=1
    if [ -n "${2:-}" ]; then
        MEASURE_DURATION="$2"
    fi
fi

echo "=== Syncing to Pi ==="
rsync -av --exclude '.git' --exclude 'data/' ./ "$PI:$REMOTE_DIR/"

echo "=== Setting up HTTPS (if needed) ==="
ssh "$PI" "bash $REMOTE_DIR/pi/setup-https.sh"

echo "=== Installing ALSA config (shared mic capture) ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/asound.conf /etc/asound.conf"

echo "=== Tailscale HTTPS cert (trusted; enables remote access + push) ==="
# Needs the Pi on the tailnet with HTTPS enabled in the admin console (REMOTE_ACCESS.md).
# Must run before the nginx step: nginx.conf references this cert.
ssh "$PI" "sudo cp $REMOTE_DIR/pi/babycall-cert.service $REMOTE_DIR/pi/babycall-cert.timer /etc/systemd/system/ \
  && sudo systemctl daemon-reload \
  && sudo systemctl enable --now babycall-cert.timer \
  && sudo systemctl start babycall-cert.service \
  && sudo ls -l /etc/ssl/babycall-ts/"

echo "=== Installing nginx config ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/nginx-locations.conf /etc/nginx/snippets/babycall-locations.conf \
  && sudo cp $REMOTE_DIR/pi/nginx.conf /etc/nginx/sites-available/babycall \
  && sudo ln -sf /etc/nginx/sites-available/babycall /etc/nginx/sites-enabled/babycall \
  && sudo rm -f /etc/nginx/sites-enabled/default \
  && sudo nginx -t \
  && sudo systemctl reload nginx"

echo "=== Ensuring go2rtc binary present ==="
ssh "$PI" "test -x /home/martinbo94/go2rtc || { \
    echo 'downloading go2rtc...'; \
    curl -sL --max-time 120 -o /home/martinbo94/go2rtc \
      https://github.com/AlexxIT/go2rtc/releases/latest/download/go2rtc_linux_arm64 \
    && chmod +x /home/martinbo94/go2rtc; }; \
  /home/martinbo94/go2rtc -version 2>&1 | head -1"

echo "=== Installing and restarting services ==="
# go2rtc (WebRTC) replaces the old ffmpeg->HLS babycall-stream. Disable the old
# one so it doesn't fight go2rtc for the single camera.
ssh "$PI" "sudo cp $REMOTE_DIR/pi/babycall-*.service /etc/systemd/system/ \
  && sudo systemctl daemon-reload \
  && (sudo systemctl disable --now babycall-stream 2>/dev/null || true) \
  && sudo systemctl enable babycall-go2rtc babycall-detect babycall-sse \
  && sudo systemctl restart babycall-go2rtc babycall-detect babycall-sse"

echo "=== Done ==="
echo "Open:  https://babycall.local  (LAN)"
echo "       https://babycall.<tailnet>.ts.net  (anywhere, Tailscale on)"

if [ "$MEASURE" -eq 1 ]; then
    echo
    echo "=== WebRTC stream health check (forces producers up, lists tracks) ==="
    # WebRTC has no HLS-playlist to probe; instead consume go2rtc's own RTSP
    # mirror of the stream and confirm both a video (h264) and audio (opus)
    # track are present and decodable end-to-end on the Pi.
    ssh "$PI" "timeout 15 ffprobe -hide_banner -loglevel error -rtsp_transport tcp \
        -show_entries stream=codec_name,codec_type,width,height,sample_rate \
        -of default=noprint_wrappers=1 rtsp://127.0.0.1:8554/babycam \
      || { echo 'WebRTC stream not healthy — check: sudo systemctl status babycall-go2rtc'; exit 1; }"
fi
