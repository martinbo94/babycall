#!/usr/bin/env bash
# Install dependencies for babycall on Raspberry Pi
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DETECT_DIR="$SCRIPT_DIR/../detection"

echo "=== Babycall Pi Setup ==="

sudo apt update
sudo apt install -y \
  rpicam-apps \
  ffmpeg \
  nginx \
  python3-pip \
  python3-numpy

# Python packages
pip3 install --break-system-packages -r "$DETECT_DIR/requirements.txt"

# Download YAMNet model if not present
if [ ! -f "$DETECT_DIR/yamnet.tflite" ]; then
  echo "=== Downloading YAMNet TFLite model ==="
  curl -L -o "$DETECT_DIR/yamnet.tflite" \
    "https://tfhub.dev/google/lite-model/yamnet/classification/tflite/1?lite-format=tflite"
fi

echo "=== Done ==="
