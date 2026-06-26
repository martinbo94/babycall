#!/usr/bin/env bash
# Segment-duration experiment harness. Runs candidate audio+video HLS
# pipelines long enough to expose the periodic ballooning (starts ~6s in),
# SAMPLING the playlist over time, reporting the EXTINF distribution.
#
# Each variant passes its COMPLETE ffmpeg arg list (inputs → output path),
# so hls_flags and muxer options can vary per variant.
#
# Run ON THE PI with babycall-stream STOPPED (camera contention).
set -uo pipefail
set -m   # job control: each `( ) &` gets its own process group == $!

DUR="${1:-55}"
EXP=/run/shm/seg_exp
RPICAM_ARGS=(-t 0 --nopreview --inline --codec libav --libav-format mpegts
  --libav-video-codec h264_v4l2m2m --libav-video-codec-opts "g=12"
  --width 1280 --height 720 --framerate 24 --bitrate 2000000 --intra 12 -o -)

sample_playlist () {
python3 - "$1" <<'PY'
import time, sys, statistics
from pathlib import Path
pl=Path("/run/shm/seg_exp/s.m3u8")
seen=set(); durs=[]; end=time.time()+float(sys.argv[1])
while time.time()<end:
    try: t=pl.read_text()
    except OSError: time.sleep(0.2); continue
    lines=t.splitlines()
    for i,l in enumerate(lines):
        if l.startswith("#EXTINF:"):
            d=float(l.split(":")[1].split(",")[0])
            seg=lines[i+1] if i+1<len(lines) else ""
            if seg and seg not in seen:
                seen.add(seg); durs.append(d)
    time.sleep(0.2)
if not durs:
    print("  n=0 (no segments seen)"); sys.exit()
big=[d for d in durs if d>1.0]
print(f"  n={len(durs)}  median={statistics.median(durs):.2f}  mean={statistics.mean(durs):.2f}  "
      f"ballooned(>1s)={len(big)} ({100*len(big)/len(durs):.0f}%)  max={max(durs):.2f}")
PY
}

# run_variant NAME <complete ffmpeg args, inputs..output path>
run_variant () {
  local name="$1"; shift
  rm -rf "$EXP"; mkdir -p "$EXP"
  echo "================ VARIANT: $name ================"
  # With `set -m`, this subshell gets its own process group id == $!,
  # so `kill -- -$pgid` reaps rpicam-vid AND ffmpeg together.
  ( rpicam-vid "${RPICAM_ARGS[@]}" 2>/dev/null | \
    ffmpeg -hide_banner -loglevel error "$@" ) 2>/tmp/ff_err.log &
  local pgid=$!
  sleep 6
  sample_playlist "$DUR"
  kill -INT -- -"$pgid" 2>/dev/null; sleep 2
  kill -KILL -- -"$pgid" 2>/dev/null
  # Wait for the camera to be released before the next variant.
  for _ in $(seq 1 20); do pgrep -x rpicam-vid >/dev/null || break; sleep 0.5; done
  local err; err="$(tail -1 /tmp/ff_err.log 2>/dev/null)"
  [ -n "$err" ] && echo "  (ffmpeg stderr: $err)"
  echo
}

OUT="-f hls -hls_time 0.5 -hls_list_size 8 -hls_allow_cache 0 $EXP/s.m3u8"
BASEFLAGS="delete_segments+append_list+program_date_time"

# E0 control = current production
run_variant "E0 control (production)" \
  -i - -thread_queue_size 8192 -use_wallclock_as_timestamps 1 -f alsa -ac 1 -ar 16000 -i babymic \
  -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 64k -af aresample=async=1 \
  -hls_flags "$BASEFLAGS" $OUT

# E1 = BOTH inputs on ffmpeg's wallclock arrival clock (co-referenced)
run_variant "E1 both inputs wallclock" \
  -use_wallclock_as_timestamps 1 -i - \
  -thread_queue_size 8192 -use_wallclock_as_timestamps 1 -f alsa -ac 1 -ar 16000 -i babymic \
  -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 64k \
  -hls_flags "$BASEFLAGS" $OUT

# E2 = no audio filtergraph (drop -af; native audio ts)
run_variant "E2 no -af (no filtergraph)" \
  -i - -thread_queue_size 8192 -f alsa -ac 1 -ar 16000 -i babymic \
  -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 64k \
  -hls_flags "$BASEFLAGS" $OUT

# E3 = control + muxdelay/muxpreload 0 (cut muxer preload buffering)
run_variant "E3 muxdelay/muxpreload 0" \
  -i - -thread_queue_size 8192 -use_wallclock_as_timestamps 1 -f alsa -ac 1 -ar 16000 -i babymic \
  -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 64k -af aresample=async=1 \
  -muxdelay 0 -muxpreload 0 \
  -hls_flags "$BASEFLAGS" $OUT

echo "(experiment complete)"
