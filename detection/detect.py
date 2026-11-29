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
import subprocess
import time
from pathlib import Path

import numpy as np

# NOT /dev/shm (/run/shm): systemd-logind's default RemoveIPC=yes wipes a
# user's /dev/shm files when their last login session ends, so every SSH
# logout deleted this folder and broke detection. /run/babycall is the
# services' own RuntimeDirectory (tmpfs, no SD wear, untouched by logouts).
EVENTS_FILE = "/run/babycall/events.jsonl"
CRY_LOG_FILE = "/var/lib/babycall/cry_log.jsonl"  # on disk: the 24h timeline survives reboots (cry events only, tiny)
# Per-frame scores for tuning CRY_SCORE_THRESHOLD on real crying. Only frames
# with any cry signal are logged (a quiet room writes almost nothing); one
# file per day, files older than SCORE_LOG_DAYS are deleted.
SCORE_LOG_DIR = Path("/var/lib/babycall/scores")
SCORE_LOG_MIN = 0.05
SCORE_LOG_DAYS = 30
MODEL_DIR = Path(__file__).parent
YAMNET_MODEL = MODEL_DIR / "yamnet.tflite"

# YAMNet class indices
CLASS_BABY_CRY = 20       # "Baby cry, infant cry"
CLASS_CRYING = 19         # "Crying, sobbing"
CLASS_WHIMPER = 21        # "Whimper"
CLASS_WAIL = 22           # "Wail, moan"
CLASS_SCREAMING = 11      # "Screaming"
CRY_CLASSES = [CLASS_BABY_CRY, CLASS_CRYING, CLASS_WHIMPER, CLASS_WAIL]
# Shown in the UI and push as "what kind of cry" (the strongest cry class).
CRY_KIND_NO = {
    CLASS_BABY_CRY: "Babygråt",
    CLASS_CRYING: "Hulkegråt",
    CLASS_WHIMPER: "Sutring",
    CLASS_WAIL: "Hyling",
}

# Detection thresholds
CRY_SCORE_THRESHOLD = 0.3       # Min score to count as a cry frame
SMOOTHING_WINDOW = 5            # Number of recent frames to consider
SMOOTHING_THRESHOLD = 0.6       # Fraction of window that must be cry
COOLDOWN_SECONDS = 10           # Min seconds between cry alerts


def write_event(event_type, confidence=0.0, details=None, rms=None, kind=None):
    """Append an event to the JSON-lines file (ephemeral, for SSE)."""
    event = {
        "ts": time.time(),
        "type": event_type,  # "cry", "quiet", "babble"
        "confidence": round(float(confidence), 3),  # numpy float32 is not JSON-serializable
    }
    if kind:
        event["kind"] = kind  # Norwegian label of the strongest cry class
    if rms is not None:
        # Mic level of this frame (0..1 full scale). The SSE server's health
        # watchdog uses it to spot a dead mic: digital silence for minutes.
        event["rms"] = round(float(rms), 5)
    if details:
        event["details"] = details

    with open(EVENTS_FILE, "a") as f:
        f.write(json.dumps(event) + "\n")

    # Persist cry events to permanent log (survives reboot)
    if event_type == "cry":
        try:
            os.makedirs(os.path.dirname(CRY_LOG_FILE), exist_ok=True)
            with open(CRY_LOG_FILE, "a") as f:
                f.write(json.dumps(event) + "\n")
        except Exception as e:
            print(f"  warning: could not write to cry log: {e}")

    # Keep ephemeral file from growing forever
    try:
        with open(EVENTS_FILE, "r") as f:
            lines = f.readlines()
        if len(lines) > 1000:
            with open(EVENTS_FILE, "w") as f:
                f.writelines(lines[-100:])
    except Exception:
        pass



_score_log_day = None


def log_score(cry_score, top_class, top_score, rms, cry_fraction):
    """Append one frame's scores to today's tuning log (see SCORE_LOG_DIR)."""
    global _score_log_day
    if cry_score < SCORE_LOG_MIN:
        return
    try:
        day = time.strftime("%Y-%m-%d")
        if day != _score_log_day:
            SCORE_LOG_DIR.mkdir(parents=True, exist_ok=True)
            cutoff = time.time() - SCORE_LOG_DAYS * 86400
            for old in SCORE_LOG_DIR.glob("*.jsonl"):
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            _score_log_day = day
        row = {
            "ts": round(time.time(), 2),
            "cry": round(float(cry_score), 3),
            "top": int(top_class),
            "top_score": round(float(top_score), 3),
            "rms": round(float(rms), 5),
            "window": round(float(cry_fraction), 2),
        }
        with open(SCORE_LOG_DIR / f"{day}.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
    except Exception as e:
        print(f"  warning: could not write score log: {e}")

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


def record_audio_chunk(device="default", duration=0.975, sample_rate=16000):
    """Record a chunk of audio from ALSA using arecord."""
    cmd = [
        "arecord",
        "-D", device,
        "-f", "S16_LE",
        "-r", str(sample_rate),
        "-c", "1",
        "-t", "raw",
        "-d", str(int(duration + 0.5)),  # arecord needs integer seconds
        "-q",
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=5)
    if result.returncode != 0:
        raise RuntimeError(f"arecord failed: {result.stderr.decode()}")

    audio = np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    # Trim or pad to exact length
    target_len = int(duration * sample_rate)
    if len(audio) >= target_len:
        audio = audio[:target_len]
    else:
        audio = np.pad(audio, (0, target_len - len(audio)))
    return audio


def run_yamnet(device, interval):
    """Run YAMNet TFLite cry detection on live audio."""
    # ai-edge-litert is Google's modern replacement for tflite-runtime,
    # the only one with prebuilt wheels for Python 3.13 on aarch64.
    # Fall back to tflite_runtime on older systems.
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        from tflite_runtime.interpreter import Interpreter

    print(f"[yamnet] Loading model from {YAMNET_MODEL}")
    interpreter = Interpreter(model_path=str(YAMNET_MODEL))
    interpreter.allocate_tensors()

    input_details = interpreter.get_input_details()
    output_details = interpreter.get_output_details()

    # YAMNet expects 0.975s of 16kHz mono audio (15600 samples)
    expected_len = input_details[0]["shape"][-1]
    sample_rate = 16000
    duration = expected_len / sample_rate

    print(f"[yamnet] Input: {expected_len} samples ({duration:.3f}s at {sample_rate}Hz)")
    print(f"[yamnet] Cry classes: {CRY_CLASSES}, threshold: {CRY_SCORE_THRESHOLD}")
    print(f"[yamnet] Smoothing: {SMOOTHING_THRESHOLD:.0%} of {SMOOTHING_WINDOW} frames")
    print(f"[yamnet] Listening on device: {device}")

    history = []  # Recent frame results: True = cry, False = quiet
    last_alert_time = 0

    while True:
        try:
            audio = record_audio_chunk(device=device, duration=duration, sample_rate=sample_rate)

            # Run inference
            # This YAMNet export takes a flat waveform (shape [15600]), not a
            # batch — reshape to whatever the model declares so a batched
            # export ([1, 15600]) would work too.
            waveform = audio.astype(np.float32).reshape(input_details[0]["shape"])
            interpreter.set_tensor(input_details[0]["index"], waveform)
            interpreter.invoke()
            scores = interpreter.get_tensor(output_details[0]["index"])[0]

            # YAMNet scores each class independently (0..1, not softmax), so
            # summing the four cry classes went up to ~2.2 ("217 %"). Combine
            # them as "at least one cry class": 1 - prod(1 - s). Stays in 0..1,
            # and equals the old sum for small scores, so the 0.3 threshold
            # keeps its meaning.
            cry_score = 1.0 - float(np.prod([1.0 - scores[c] for c in CRY_CLASSES]))
            top_class = int(np.argmax(scores))
            kind = CRY_KIND_NO[max(CRY_CLASSES, key=lambda c: scores[c])]
            is_cry_frame = cry_score >= CRY_SCORE_THRESHOLD

            # Temporal smoothing
            history.append((is_cry_frame, cry_score, kind))
            if len(history) > SMOOTHING_WINDOW:
                history.pop(0)

            cry_fraction = sum(hit for hit, _, _ in history) / len(history)
            now = time.time()
            rms = float(np.sqrt(np.mean(np.square(audio))))
            log_score(cry_score, top_class, scores[top_class], rms, cry_fraction)

            if cry_fraction >= SMOOTHING_THRESHOLD and (now - last_alert_time) > COOLDOWN_SECONDS:
                # The alert is decided by the window, so report the window's
                # peak — this frame alone can be a quiet gap (alerts showed 0 %).
                _, peak, peak_kind = max(history, key=lambda h: h[1])
                write_event("cry", peak, rms=rms, kind=peak_kind)
                last_alert_time = now
                print(f"  CRY detected ({peak_kind}, peak={peak:.2f}, {cry_fraction:.0%} of window)")
            else:
                write_event("quiet", cry_score, rms=rms)
                if is_cry_frame:
                    print(f"  cry frame (score={cry_score:.2f}, {cry_fraction:.0%} of window, waiting...)")

        except Exception as e:
            print(f"  error: {e}")
            time.sleep(1)

        time.sleep(max(0, interval - duration))


def run_threshold(device, interval, db_threshold=15):
    """Simple loudness threshold detection (no ML)."""
    print(f"[threshold] Listening on device: {device}, threshold: {db_threshold}dB above ambient")

    ambient_rms = None
    alpha = 0.05  # Smoothing factor for ambient level

    while True:
        try:
            audio = record_audio_chunk(device=device, duration=1.0, sample_rate=16000)
            rms = np.sqrt(np.mean(audio ** 2))
            db = 20 * np.log10(max(rms, 1e-10))

            if ambient_rms is None:
                ambient_rms = rms
            else:
                ambient_rms = alpha * rms + (1 - alpha) * ambient_rms

            ambient_db = 20 * np.log10(max(ambient_rms, 1e-10))
            contrast = db - ambient_db

            if contrast > db_threshold:
                write_event("cry", min(contrast / 30, 1.0))
                print(f"  LOUD: {db:.1f}dB (ambient {ambient_db:.1f}dB, contrast {contrast:.1f}dB)")
            else:
                write_event("quiet", 0.0)
                ambient_rms = alpha * rms + (1 - alpha) * ambient_rms

        except Exception as e:
            print(f"  error: {e}")
            time.sleep(1)

        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description="Babycall cry detection")
    parser.add_argument("--simulate", action="store_true", help="Simulate events (no mic needed)")
    parser.add_argument("--yamnet", action="store_true", help="Use YAMNet TFLite model")
    parser.add_argument("--threshold", action="store_true", help="Use simple loudness threshold")
    parser.add_argument("--device", default="default", help="ALSA audio device")
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between detections")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(EVENTS_FILE), exist_ok=True)

    if args.simulate:
        run_simulate(args.interval)
    elif args.yamnet:
        run_yamnet(args.device, args.interval)
    elif args.threshold:
        run_threshold(args.device, args.interval)
    else:
        print("Select a mode: --simulate, --yamnet, or --threshold")


if __name__ == "__main__":
    main()
