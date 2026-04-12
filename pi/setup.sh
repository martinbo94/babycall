#!/usr/bin/env bash
# Install dependencies for babycall on Raspberry Pi
set -euo pipefail

echo "=== Babycall Pi Setup ==="

sudo apt update
sudo apt install -y \
  rpicam-apps \
  ffmpeg \
  nginx

# Create tmpfs directory for HLS segments
sudo mkdir -p /run/shm/babycall
sudo chown "$USER:$USER" /run/shm/babycall

# Ensure tmpfs mount survives reboot
if ! grep -q '/run/shm/babycall' /etc/fstab; then
  echo "tmpfs /run/shm/babycall tmpfs nodev,nosuid,size=64M,uid=$(id -u),gid=$(id -g) 0 0" \
    | sudo tee -a /etc/fstab
fi

echo "=== Done. Test camera with: rpicam-hello ==="
