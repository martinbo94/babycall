#!/usr/bin/env bash
# Install dependencies for babycall on Raspberry Pi
set -euo pipefail

echo "=== Babycall Pi Setup ==="

sudo apt update
sudo apt install -y \
  rpicam-apps \
  ffmpeg \
  nginx

echo "=== Done. Test camera with: rpicam-hello ==="
