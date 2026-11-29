#!/usr/bin/env bash
# Generate self-signed SSL cert for babycall.local
set -euo pipefail

CERT_DIR="/etc/ssl/babycall"
LAN_IP="$(hostname -I | awk '{print $1}')"
sudo mkdir -p "$CERT_DIR"

if [ -f "$CERT_DIR/cert.pem" ]; then
  echo "Certificate already exists at $CERT_DIR/cert.pem"
  exit 0
fi

echo "=== Generating self-signed certificate for babycall.local ==="
sudo openssl req -x509 -nodes -days 3650 \
  -newkey rsa:2048 \
  -keyout "$CERT_DIR/key.pem" \
  -out "$CERT_DIR/cert.pem" \
  -subj "/CN=babycall.local" \
  -addext "subjectAltName=DNS:babycall.local,IP:$LAN_IP"

echo "=== Done. Certificate valid for 10 years ==="
