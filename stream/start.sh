#!/usr/bin/env bash
# Start video-only HLS stream from Pi Camera V2
set -euo pipefail

HLS_DIR="/run/shm/babycall"
mkdir -p "$HLS_DIR"

# Clean any stale segments
rm -f "$HLS_DIR"/*.ts "$HLS_DIR"/*.m3u8

# rpicam-vid outputs h264, ffmpeg segments it into HLS (no re-encoding)
rpicam-vid -t 0 \
  --nopreview \
  --inline \
  --codec h264 \
  --width 1280 --height 720 \
  --framerate 24 \
  --bitrate 2000000 \
  --intra 24 \
  -o - | \
ffmpeg -hide_banner -loglevel warning \
  -use_wallclock_as_timestamps 1 \
  -i - \
  -c:v copy \
  -f hls \
  -hls_time 1 \
  -hls_list_size 2 \
  -hls_flags delete_segments+append_list \
  -hls_allow_cache 0 \
  "$HLS_DIR/stream.m3u8"
