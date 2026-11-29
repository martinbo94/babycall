#!/usr/bin/env bash
# Sync babycall to Pi and configure services
#
# Usage:
#   ./deploy.sh             # normal deploy
#   ./deploy.sh --measure   # deploy, then run latency_probe.py and print result
#   ./deploy.sh --measure 60  # ditto with 60-second sample window
#
# Configuration: deploy.env (copy deploy.env.example) or environment variables.
#   BABYCALL_USER     SSH user on the Pi (required)
#   BABYCALL_HOST     SSH host (default babycall.local)
#   BABYCALL_TS_HOST  Tailscale name, babycall.<tailnet>.ts.net (default: asked from the Pi)
#   BABYCALL_TS_IP    Tailscale IP (default: asked from the Pi)
set -euo pipefail
cd "$(dirname "$0")"

# deploy.env fills in only what the environment does not already set.
if [ -f deploy.env ]; then
    while IFS='=' read -r key value; do
        case "$key" in
            BABYCALL_*) [ -z "${!key:-}" ] && export "$key=$value" ;;
        esac
    done < deploy.env
fi

: "${BABYCALL_USER:?set BABYCALL_USER (SSH user on the Pi) in deploy.env or the environment}"
BABYCALL_HOST="${BABYCALL_HOST:-babycall.local}"
PI="$BABYCALL_USER@$BABYCALL_HOST"
PI_HOME="/home/$BABYCALL_USER"
REMOTE_DIR="$PI_HOME/babycall"

echo "=== Reading network details from the Pi ==="
BABYCALL_LAN_IP="$(ssh "$PI" "hostname -I | awk '{print \$1}'")"
if [ -z "${BABYCALL_TS_HOST:-}" ]; then
    BABYCALL_TS_HOST="$(ssh "$PI" "tailscale status --json 2>/dev/null \
      | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"Self\"][\"DNSName\"].rstrip(\".\"))' 2>/dev/null" || true)"
fi
if [ -n "$BABYCALL_TS_HOST" ] && [ -z "${BABYCALL_TS_IP:-}" ]; then
    BABYCALL_TS_IP="$(ssh "$PI" "tailscale ip -4 2>/dev/null" || true)"
fi
export BABYCALL_USER BABYCALL_LAN_IP BABYCALL_TS_HOST BABYCALL_TS_IP="${BABYCALL_TS_IP:-}"
echo "LAN IP: $BABYCALL_LAN_IP   Tailscale: ${BABYCALL_TS_HOST:-(none)} ${BABYCALL_TS_IP}"

# Copy the repo to a build dir and fill in the @BABYCALL_*@ placeholders in
# the Pi-side files (systemd units, nginx, go2rtc.yaml, the web page).
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
rsync -a --exclude '.git' --exclude 'data/' --exclude 'deploy.env' ./ "$BUILD/"
grep -rlI '@BABYCALL_' "$BUILD/pi" "$BUILD/stream" "$BUILD/web" | while read -r f; do
    # Without Tailscale, drop the go2rtc candidate line instead of leaving ":8555".
    perl -ni -e 'print unless /\@BABYCALL_TS_IP\@/ && !$ENV{BABYCALL_TS_IP}' "$f"
    perl -pi -e 's/\@(BABYCALL_[A-Z_]+)\@/$ENV{$1}/g' "$f"
done

MEASURE=0
MEASURE_DURATION=30
if [ "${1:-}" = "--measure" ]; then
    MEASURE=1
    if [ -n "${2:-}" ]; then
        MEASURE_DURATION="$2"
    fi
fi

echo "=== Syncing to Pi ==="
rsync -av "$BUILD/" "$PI:$REMOTE_DIR/"

echo "=== Setting up HTTPS (if needed) ==="
ssh "$PI" "bash $REMOTE_DIR/pi/setup-https.sh"

echo "=== Installing ALSA config (shared mic capture) ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/asound.conf /etc/asound.conf"

if [ -n "$BABYCALL_TS_HOST" ]; then
    echo "=== Tailscale HTTPS cert (trusted; enables remote access + push) ==="
    # Needs the Pi on the tailnet with HTTPS enabled in the admin console (REMOTE_ACCESS.md).
    # Must run before the nginx step: nginx-tailscale.conf references this cert.
    ssh "$PI" "sudo cp $REMOTE_DIR/pi/babycall-cert.service $REMOTE_DIR/pi/babycall-cert.timer /etc/systemd/system/ \
      && sudo systemctl daemon-reload \
      && sudo systemctl enable --now babycall-cert.timer \
      && sudo systemctl start babycall-cert.service \
      && sudo ls -l /etc/ssl/babycall-ts/"
    NGINX_TS="sudo cp $REMOTE_DIR/pi/nginx-tailscale.conf /etc/nginx/sites-available/babycall-tailscale \
      && sudo ln -sf /etc/nginx/sites-available/babycall-tailscale /etc/nginx/sites-enabled/babycall-tailscale"
else
    echo "=== No Tailscale on the Pi: skipping the trusted cert (push needs it, see REMOTE_ACCESS.md) ==="
    NGINX_TS="sudo rm -f /etc/nginx/sites-enabled/babycall-tailscale"
fi

echo "=== Installing nginx config ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/nginx-locations.conf /etc/nginx/snippets/babycall-locations.conf \
  && sudo cp $REMOTE_DIR/pi/nginx.conf /etc/nginx/sites-available/babycall \
  && sudo ln -sf /etc/nginx/sites-available/babycall /etc/nginx/sites-enabled/babycall \
  && sudo rm -f /etc/nginx/sites-enabled/default \
  && $NGINX_TS \
  && sudo nginx -t \
  && sudo systemctl reload nginx"

echo "=== Ensuring go2rtc binary present ==="
ssh "$PI" "test -x $PI_HOME/go2rtc || { \
    echo 'downloading go2rtc...'; \
    curl -sL --max-time 120 -o $PI_HOME/go2rtc \
      https://github.com/AlexxIT/go2rtc/releases/latest/download/go2rtc_linux_arm64 \
    && chmod +x $PI_HOME/go2rtc; }; \
  $PI_HOME/go2rtc -version 2>&1 | head -1"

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
[ -z "$BABYCALL_TS_HOST" ] || echo "       https://$BABYCALL_TS_HOST  (anywhere, Tailscale on)"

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
