#!/usr/bin/env python3
"""
Latency probe for the babycall HLS stream.

Runs ON THE PI. Samples the m3u8 playlist periodically and computes the
freshness of the newest segment by its own EXT-X-PROGRAM-DATE-TIME tag
versus wallclock. This measures Pi-side pipeline latency: from frame
capture (camera) to segment-appearing-in-playlist (nginx serves it).

It does NOT include browser-side latency (hls.js buffer, MediaSource queue,
media element internal buffer). For that we need a real client.

Use this to iterate quickly on ffmpeg / rpicam-vid / asound.conf changes:
  - change config
  - sudo systemctl restart babycall-stream
  - python3 latency_probe.py
  - read the median, decide whether to keep or revert

Args:
  --duration N : sampling window in seconds (default 30)
  --interval N : sample interval in seconds (default 0.25)
  --json       : output as JSON
"""

import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

PLAYLIST = Path("/run/shm/babycall/stream.m3u8")


def parse_newest_segment(text: str):
    """Return (newest_pdt_epoch_s, newest_segment_duration_s).

    Walks the playlist looking for the last #EXT-X-PROGRAM-DATE-TIME tag
    and the last #EXTINF tag before EOF. Returns (None, None) if no PDT.
    """
    newest_pdt = None
    newest_duration = None
    for line in text.splitlines():
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            ts_str = line.split(":", 1)[1].strip()
            try:
                newest_pdt = datetime.fromisoformat(ts_str).timestamp()
            except ValueError:
                pass
        elif line.startswith("#EXTINF:"):
            try:
                newest_duration = float(line.split(":")[1].split(",")[0])
            except (ValueError, IndexError):
                pass
    return newest_pdt, newest_duration


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--duration", type=float, default=30.0, help="Sampling window (s)")
    parser.add_argument("--interval", type=float, default=0.25, help="Sample interval (s)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--playlist", type=Path, default=PLAYLIST, help="Path to .m3u8")
    args = parser.parse_args()

    if not args.playlist.exists():
        print(f"error: playlist not found at {args.playlist}", file=sys.stderr)
        print("is babycall-stream.service running?", file=sys.stderr)
        sys.exit(1)

    samples = []
    end = time.time() + args.duration
    seen_pdts = set()  # so we count one sample per newest segment, not duplicates

    while time.time() < end:
        try:
            text = args.playlist.read_text()
        except OSError:
            time.sleep(args.interval)
            continue

        newest_pdt, newest_duration = parse_newest_segment(text)
        if newest_pdt is None:
            time.sleep(args.interval)
            continue

        now = time.time()
        freshness_s = now - newest_pdt

        # Track each new segment only once — at its freshest appearance.
        # That gives us "best-case Pi-side latency": time from segment's PDT
        # to it being first observed in the playlist.
        if newest_pdt not in seen_pdts:
            seen_pdts.add(newest_pdt)
            samples.append({
                "t": now,
                "freshness_s": freshness_s,
                "duration_s": newest_duration or 0.0,
            })

        time.sleep(args.interval)

    if not samples:
        print("error: no samples collected — playlist had no PDT?", file=sys.stderr)
        sys.exit(1)

    freshnesses = sorted(s["freshness_s"] for s in samples)
    durations = [s["duration_s"] for s in samples if s["duration_s"]]
    median_duration = statistics.median(durations) if durations else 0.0

    p50 = statistics.median(freshnesses)
    p95 = freshnesses[int(0.95 * (len(freshnesses) - 1))]
    p99 = freshnesses[int(0.99 * (len(freshnesses) - 1))]
    minimum = freshnesses[0]
    maximum = freshnesses[-1]

    result = {
        "samples": len(samples),
        "segment_duration_s": round(median_duration, 3),
        "freshness_min_s": round(minimum, 3),
        "freshness_max_s": round(maximum, 3),
        "freshness_p50_s": round(p50, 3),
        "freshness_p95_s": round(p95, 3),
        "freshness_p99_s": round(p99, 3),
        # Pi-side pipeline delay = freshness − segment_duration.
        # (Newest segment's first frame was captured one-duration-ago when freshly published.)
        "pi_pipeline_delay_p50_s": round(max(0, p50 - median_duration), 3),
        "pi_pipeline_delay_p95_s": round(max(0, p95 - median_duration), 3),
    }

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("Pi-side latency probe")
        print(f"  Samples:                       {result['samples']} unique segments")
        print(f"  Segment duration (median):     {result['segment_duration_s']:.3f}s")
        print()
        print("Newest-segment freshness (wallclock − PDT):")
        print(f"  min / p50 / p95 / max:         {result['freshness_min_s']:.2f}s / {result['freshness_p50_s']:.2f}s / {result['freshness_p95_s']:.2f}s / {result['freshness_max_s']:.2f}s")
        print()
        print("Pi-side pipeline delay (freshness − segment duration):")
        print(f"  p50:                           {result['pi_pipeline_delay_p50_s']:.2f}s")
        print(f"  p95:                           {result['pi_pipeline_delay_p95_s']:.2f}s")
        print()
        print("Interpretation:")
        print("  pipeline_delay ≈ 0     → Pi side is fast, latency is in the browser/hls.js")
        print("  pipeline_delay > 1s    → ffmpeg or rpicam-vid is buffering significantly")
        print("  Manual hand-test latency = pipeline_delay + browser latency (~3-5s typical)")


if __name__ == "__main__":
    main()
