#!/usr/bin/env bash
# Sync babycall to Pi and configure services
set -euo pipefail

PI="martinbo94@babycall.local"
REMOTE_DIR="/home/martinbo94/babycall"

echo "=== Syncing to Pi ==="
rsync -av --exclude '.git' --exclude 'data/' ./ "$PI:$REMOTE_DIR/"

echo "=== Setting up HTTPS (if needed) ==="
ssh "$PI" "bash $REMOTE_DIR/pi/setup-https.sh"

echo "=== Installing nginx config ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/nginx.conf /etc/nginx/sites-available/babycall \
  && sudo ln -sf /etc/nginx/sites-available/babycall /etc/nginx/sites-enabled/babycall \
  && sudo rm -f /etc/nginx/sites-enabled/default \
  && sudo nginx -t \
  && sudo systemctl reload nginx"

echo "=== Installing and restarting services ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/babycall-*.service /etc/systemd/system/ \
  && sudo systemctl daemon-reload \
  && sudo systemctl enable babycall-stream babycall-detect babycall-sse \
  && sudo systemctl restart babycall-stream babycall-detect babycall-sse"

echo "=== Done ==="
echo "Open:  https://babycall.local"
