#!/usr/bin/env python3
"""Summarise the cry-score tuning log on the Pi (see detect.py SCORE_LOG_DIR).

    ssh martinbo94@babycall.local python3 babycall/tools/cry_scores.py [days]

Per day: how many frames carried cry signal at each score level, how many
alerts fired, and which YAMNet classes won those frames. Frames near the
threshold that never became an alert are the ones to look at when tuning.
"""
import csv
import json
import sys
import time
from collections import Counter
from pathlib import Path

SCORE_DIR = Path("/var/lib/babycall/scores")
CRY_LOG = Path("/var/lib/babycall/cry_log.jsonl")
CLASS_MAP = Path(__file__).resolve().parent.parent / "detection" / "yamnet_class_map.csv"
THRESHOLD = 0.3   # keep in sync with detect.py CRY_SCORE_THRESHOLD
LEVELS = [0.05, 0.1, 0.2, 0.3, 0.5, 0.8]


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    names = {}
    if CLASS_MAP.exists():
        with open(CLASS_MAP) as f:
            names = {int(r["index"]): r["display_name"] for r in csv.DictReader(f)}

    alerts = Counter()
    if CRY_LOG.exists():
        for line in CRY_LOG.read_text().splitlines():
            try:
                alerts[time.strftime("%Y-%m-%d", time.localtime(json.loads(line)["ts"]))] += 1
            except (ValueError, KeyError):
                pass

    files = sorted(SCORE_DIR.glob("*.jsonl"))[-days:]
    if not files:
        print(f"No score logs in {SCORE_DIR} yet.")
        return

    print(f"Frames with cry score >= level (threshold {THRESHOLD}); alerts = cry events fired\n")
    print(f"{'day':<11}" + "".join(f"{'>=' + str(l):>8}" for l in LEVELS) + f"{'alerts':>8}")
    for f in files:
        rows = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
        counts = [sum(r["cry"] >= l for r in rows) for l in LEVELS]
        print(f"{f.stem:<11}" + "".join(f"{c:>8}" for c in counts) + f"{alerts.get(f.stem, 0):>8}")

    rows = [json.loads(l) for f in files for l in f.read_text().splitlines() if l.strip()]
    near = [r for r in rows if THRESHOLD * 0.5 <= r["cry"] < THRESHOLD]
    over = [r for r in rows if r["cry"] >= THRESHOLD]
    for label, subset in (("Cry frames over threshold", over), ("Near misses (50-100% of threshold)", near)):
        top = Counter(names.get(r["top"], str(r["top"])) for r in subset).most_common(5)
        print(f"\n{label}: {len(subset)} — top class: " + ", ".join(f"{n} ({c})" for n, c in top))


if __name__ == "__main__":
    main()
