#!/usr/bin/env bash
# Sync babycall to Pi and configure services
set -euo pipefail

PI="martinbo94@babycall.local"
REMOTE_DIR="/home/martinbo94/babycall"

echo "=== Syncing to Pi ==="
rsync -av --exclude '.git' ./ "$PI:$REMOTE_DIR/"

echo "=== Installing nginx config ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/nginx.conf /etc/nginx/sites-available/babycall \
  && sudo ln -sf /etc/nginx/sites-available/babycall /etc/nginx/sites-enabled/babycall \
  && sudo rm -f /etc/nginx/sites-enabled/default \
  && sudo nginx -t \
  && sudo systemctl reload nginx"

echo "=== Installing and restarting stream service ==="
ssh "$PI" "sudo cp $REMOTE_DIR/pi/babycall-stream.service /etc/systemd/system/ \
  && sudo systemctl daemon-reload \
  && sudo systemctl enable babycall-stream \
  && sudo systemctl restart babycall-stream"

echo "=== Done ==="
echo "Open:  http://babycall.local"
