#!/usr/bin/env bash
# Start HLS stream (video + audio) from Pi Camera V2 NoIR + USB mic.
# Audio comes from the "babymic" ALSA device defined in /etc/asound.conf —
# that's a dsnoop wrapper around the C270 mic so the cry detector can
# read the same audio simultaneously.
set -euo pipefail

HLS_DIR="/run/shm/babycall"
mkdir -p "$HLS_DIR"

# Clean any stale segments
rm -f "$HLS_DIR"/*.ts "$HLS_DIR"/*.m3u8

# Video input: rpicam-vid → MPEG-TS over stdin via libav backend.
# Audio input: ALSA "babymic" (dsnoop, shared with detect.py).
# Output: HLS with copied video + AAC-encoded audio
rpicam-vid -t 0 \
  --nopreview \
  --inline \
  --codec libav \
  --libav-format mpegts \
  --libav-video-codec h264_v4l2m2m \
  --libav-video-codec-opts "g=12" \
  --width 1280 --height 720 \
  --framerate 24 \
  --bitrate 2000000 \
  --intra 12 \
  -o - | \
ffmpeg -hide_banner -loglevel warning \
  -i - \
  -thread_queue_size 8192 -use_wallclock_as_timestamps 1 \
  -f alsa -ac 1 -ar 16000 -i babymic \
  -map 0:v:0 -map 1:a:0 \
  -c:v copy \
  -c:a aac -b:a 64k -af aresample=async=1 \
  -f hls \
  -hls_time 0.5 \
  -hls_list_size 3 \
  -hls_flags delete_segments+append_list+program_date_time \
  -hls_allow_cache 0 \
  "$HLS_DIR/stream.m3u8"
