#!/usr/bin/env python3
"""
Baby cry detection service.

Reads audio, runs detection, writes events to a JSON-lines file.
The event file is the interface between detection and notification backends.

Modes:
  --simulate    Generate fake events for testing without a microphone
  --threshold   Simple loudness threshold (no ML)
  --yamnet      YAMNet TFLite model (default when mic is available)
"""

import argparse
import json
import os
import random
import time
from pathlib import Path

EVENTS_FILE = "/run/shm/babycall/events.jsonl"


def write_event(event_type, confidence=0.0, details=None):
    """Append an event to the JSON-lines file."""
    event = {
        "ts": time.time(),
        "type": event_type,  # "cry", "quiet", "babble"
        "confidence": round(confidence, 3),
    }
    if details:
        event["details"] = details

    with open(EVENTS_FILE, "a") as f:
        f.write(json.dumps(event) + "\n")

    # Keep file from growing forever — truncate when over 1000 lines
    try:
        with open(EVENTS_FILE, "r") as f:
            lines = f.readlines()
        if len(lines) > 1000:
            with open(EVENTS_FILE, "w") as f:
                f.writelines(lines[-100:])
    except Exception:
        pass


def run_simulate(interval):
    """Generate fake detection events for testing."""
    print(f"[simulate] Writing events to {EVENTS_FILE} every {interval}s")
    states = ["quiet"] * 8 + ["cry"] * 2  # 20% chance of cry
    while True:
        state = random.choice(states)
        confidence = random.uniform(0.7, 0.99) if state == "cry" else random.uniform(0.1, 0.4)
        write_event(state, confidence)
        print(f"  {state} ({confidence:.2f})")
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description="Babycall cry detection")
    parser.add_argument("--simulate", action="store_true", help="Simulate events (no mic needed)")
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between detections")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(EVENTS_FILE), exist_ok=True)

    if args.simulate:
        run_simulate(args.interval)
    else:
        print("No mic mode selected. Use --simulate for testing, or --threshold / --yamnet when mic is available.")


if __name__ == "__main__":
    main()
