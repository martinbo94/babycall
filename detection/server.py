#!/usr/bin/env python3
"""
SSE server for babycall detection events.

Watches the events JSON-lines file and streams new events to connected
browsers via Server-Sent Events. Also handles push notification subscriptions
and sends Web Push alerts on cry detection.

Runs on port 8080, proxied by nginx at /events and /api/.
"""

import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from pathlib import Path
from threading import Thread, Lock

# NOT /dev/shm (/run/shm): systemd-logind's default RemoveIPC=yes wipes a
# user's /dev/shm files when their last login session ends, so every SSH
# logout deleted this folder and broke detection. /run/babycall is the
# services' own RuntimeDirectory (tmpfs, no SD wear, untouched by logouts).
EVENTS_FILE = "/run/babycall/events.jsonl"
CRY_LOG_FILE = "/var/lib/babycall/cry_log.jsonl"  # on disk: the 24h timeline survives reboots (cry events only, tiny)
# Persistent (not tmpfs) so phones stay subscribed across reboots. systemd's
# StateDirectory=babycall creates /var/lib/babycall owned by the service user.
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/babycall"))
SUBSCRIPTIONS_FILE = STATE_DIR / "push_subscriptions.json"
VAPID_FILE = Path(__file__).parent / "vapid_keys.env"
# Optional Pushover (critical alerts that sound through silent mode and Do Not
# Disturb). Absent file = Pushover off. Format:
#   PUSHOVER_TOKEN=<application token>
#   PUSHOVER_USER=<user key, or a delivery-group key to reach both phones>
PUSHOVER_FILE = Path(__file__).parent / "pushover.env"

# Health watchdog (see watch_health). A problem must persist for two checks in
# a row before anyone is woken up; services get STARTUP_GRACE to come up.
HEALTH_INTERVAL = 30          # seconds between checks
STARTUP_GRACE = 120
DETECTOR_STALE = 90           # detector writes an event every ~2 s
MIC_SILENT_MINUTES = 10       # no frame above MIC_FLOOR for this long = dead mic
MIC_FLOOR = 1e-4              # ~ -80 dBFS; a real room never gets this quiet
C270_DEVICE = "/dev/video1"   # must match babycam2 in stream/go2rtc.yaml
PORT = 8080

# Shared state
latest_event = {"ts": 0, "type": "quiet", "confidence": 0.0}
latest_lock = Lock()
subscriptions = []
subscriptions_lock = Lock()

# VAPID config
vapid_private_key = ""
vapid_email = ""

pushover = {}

# Health state: check name -> problem text (None = OK), plus what was alerted.
health = {}
health_lock = Lock()
last_loud_ts = time.time()    # last frame above MIC_FLOOR


def load_vapid():
    global vapid_private_key, vapid_email
    try:
        with open(VAPID_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith("VAPID_PRIVATE_KEY="):
                    vapid_private_key = line.split("=", 1)[1]
                elif line.startswith("VAPID_EMAIL="):
                    vapid_email = line.split("=", 1)[1]
        print(f"[push] VAPID keys loaded")
    except FileNotFoundError:
        print(f"[push] Warning: {VAPID_FILE} not found, push disabled")


def load_subscriptions():
    global subscriptions
    try:
        with open(SUBSCRIPTIONS_FILE) as f:
            subscriptions = json.load(f)
        print(f"[push] Loaded {len(subscriptions)} subscriptions")
    except (FileNotFoundError, json.JSONDecodeError):
        subscriptions = []


def save_subscriptions():
    with open(SUBSCRIPTIONS_FILE, "w") as f:
        json.dump(subscriptions, f)


def send_push_notification(title, body, tag="cry-alert"):
    """Send Web Push notification to all subscribers."""
    if not vapid_private_key:
        return

    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        print("[push] pywebpush not installed, skipping push")
        return

    payload = json.dumps({"title": title, "body": body, "tag": tag})
    failed = []

    with subscriptions_lock:
        for i, sub in enumerate(subscriptions):
            try:
                webpush(
                    subscription_info=sub,
                    data=payload,
                    vapid_private_key=vapid_private_key,
                    vapid_claims={"sub": vapid_email},
                )
            except WebPushException as e:
                if e.response and e.response.status_code in (404, 410):
                    failed.append(i)
                else:
                    print(f"[push] Error sending to subscriber {i}: {e}")
            except Exception as e:
                print(f"[push] Error: {e}")

        print(f"[push] web push: {len(subscriptions) - len(failed)} sent, {len(failed)} expired")

        # Remove expired subscriptions
        for i in reversed(failed):
            subscriptions.pop(i)
        if failed:
            save_subscriptions()
            print(f"[push] Removed {len(failed)} expired subscriptions")


def load_pushover():
    try:
        with open(PUSHOVER_FILE) as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                if key in ("PUSHOVER_TOKEN", "PUSHOVER_USER") and value:
                    pushover[key] = value
    except FileNotFoundError:
        pass
    if len(pushover) == 2:
        print("[pushover] enabled")
    else:
        pushover.clear()
        print("[pushover] not configured (detection/pushover.env), web push only")


def send_pushover(title, body, priority):
    """priority 2 = emergency: repeats every 30 s until acknowledged (max 5 min)
    and is delivered as an iOS critical alert if enabled in the Pushover app."""
    if not pushover:
        return
    fields = {
        "token": pushover["PUSHOVER_TOKEN"],
        "user": pushover["PUSHOVER_USER"],
        "title": title,
        "message": body,
        "priority": str(priority),
    }
    if priority == 2:
        fields.update(retry="30", expire="300", sound="siren")
    try:
        req = urllib.request.Request(
            "https://api.pushover.net/1/messages.json",
            data=urllib.parse.urlencode(fields).encode(),
        )
        urllib.request.urlopen(req, timeout=10).read()
        print(f"[pushover] sent: {body}")
    except Exception as e:
        print(f"[pushover] error: {e}")


def notify(title, body, pushover_priority, tag="cry-alert"):
    """Send to every channel, off the calling thread. Notifications with the
    same tag replace each other on the phone, so health uses its own."""
    def run():
        send_push_notification(title, body, tag)
        send_pushover(title, body, pushover_priority)
    Thread(target=run, daemon=True).start()


HEALTH_LABELS = {
    "detector": "Gråtdeteksjonen",
    "mic": "Mikrofonen",
    "stream": "Videostrømmen",
    "camera1": "Kamera 1",
    "camera2": "Kamera 2 / mikrofonen (USB)",
}


def check_health():
    """Return {check: problem text or None}."""
    now = time.time()
    with latest_lock:
        latest_ts = latest_event.get("ts", 0)
    results = {}

    age = now - latest_ts
    results["detector"] = (
        f"Gråtdeteksjonen har stoppet (ingen data på {int(age // 60)} min)"
        if age > DETECTOR_STALE else None
    )
    silent_min = (now - last_loud_ts) / 60
    results["mic"] = (
        f"Mikrofonen gir ingen lyd ({int(silent_min)} min)"
        if latest_ts and silent_min > MIC_SILENT_MINUTES else None
    )
    try:
        active = subprocess.run(
            ["systemctl", "is-active", "babycall-go2rtc"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except Exception:
        active = "unknown"
    results["stream"] = None if active == "active" else f"Videostrømmen er nede ({active})"
    results["camera2"] = None if os.path.exists(C270_DEVICE) else "Kamera 2 / mikrofonen (USB) er frakoblet"
    try:
        listing = subprocess.run(
            ["rpicam-hello", "--list-cameras"], capture_output=True, text=True, timeout=10
        ).stdout
    except Exception:
        listing = ""
    results["camera1"] = None if "imx219" in listing else "Kamera 1 blir ikke funnet"
    return results


def watch_health():
    """Push a warning when something stays broken, and an all-clear after."""
    started = time.time()
    pending = set()     # failed once, waiting for confirmation
    alerted = set()     # warning already sent
    while True:
        time.sleep(HEALTH_INTERVAL)
        try:
            results = check_health()
        except Exception as e:
            print(f"[health] check error: {e}")
            continue
        with health_lock:
            health.clear()
            health.update(results)
        if time.time() - started < STARTUP_GRACE:
            continue
        for name, problem in results.items():
            if problem:
                if name in alerted:
                    continue
                if name in pending:
                    pending.discard(name)
                    alerted.add(name)
                    print(f"[health] PROBLEM {name}: {problem}")
                    notify("Babycall virker ikke", problem, 1, tag=f"health-{name}")
                else:
                    pending.add(name)
            else:
                pending.discard(name)
                if name in alerted:
                    alerted.discard(name)
                    print(f"[health] recovered {name}")
                    notify("Babycall virker igjen", f"{HEALTH_LABELS.get(name, name)} virker igjen", 0, tag=f"health-{name}")


def watch_events():
    """Tail the events file, update latest_event, and trigger push on cry."""
    global latest_event
    last_pos = 0
    last_inode = None
    last_push_time = 0
    # Only act on events newer than this. Starts at "now" so a server restart
    # doesn't replay the file and re-send old cry alerts; it also guards
    # against detect.py's trim, which rewrites the file with its last lines.
    last_event_ts = time.time()
    global last_loud_ts

    while True:
        try:
            stat = os.stat(EVENTS_FILE)
            if stat.st_ino != last_inode or stat.st_size < last_pos:
                last_pos = 0
                last_inode = stat.st_ino

            with open(EVENTS_FILE, "r") as f:
                f.seek(last_pos)
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            event = json.loads(line)
                            if event.get("ts", 0) <= last_event_ts:
                                continue
                            last_event_ts = event["ts"]
                            with latest_lock:
                                latest_event = event
                            if event.get("rms", 1.0) >= MIC_FLOOR:
                                last_loud_ts = time.time()

                            # Send push on cry (with cooldown)
                            now = time.time()
                            if event.get("type") == "cry" and (now - last_push_time) > 30:
                                last_push_time = now
                                conf = min(100, round(event.get("confidence", 0) * 100))
                                kind = event.get("kind", "Gråt")
                                print(f"[push] {kind} ({conf}%), notifying")
                                notify("Babycall", f"{kind} oppdaget ({conf}%)", 2)

                        except json.JSONDecodeError:
                            pass
                last_pos = f.tell()
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[watch] error: {e}")

        time.sleep(0.5)


class SSEHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            last_ts = 0
            last_ping = 0
            try:
                while True:
                    with latest_lock:
                        event = latest_event.copy()

                    if event["ts"] > last_ts:
                        last_ts = event["ts"]
                        data = json.dumps(event)
                        self.wfile.write(f"data: {data}\n\n".encode())
                        self.wfile.flush()

                    # Heartbeat: lets the page tell "Pi unreachable" apart
                    # from "detector stopped", and keeps proxies from timing out.
                    if time.time() - last_ping >= 10:
                        last_ping = time.time()
                        self.wfile.write(b"event: ping\ndata: {}\n\n")
                        self.wfile.flush()

                    time.sleep(0.5)
            except (BrokenPipeError, ConnectionResetError):
                pass

        elif self.path.startswith("/api/cry-log"):
            self.serve_cry_log()

        elif self.path == "/api/vapid-public-key":
            self.serve_vapid_key()

        elif self.path == "/api/health":
            with health_lock:
                problems = {k: v for k, v in health.items() if v}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": not problems, "problems": problems,
                                         "checked": bool(health)}).encode())

        elif self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            with latest_lock:
                event = latest_event.copy()
            self.wfile.write(json.dumps({"ok": True, "latest": event}).encode())

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/api/push-subscribe":
            self.handle_subscribe()
        else:
            self.send_response(404)
            self.end_headers()

    def serve_vapid_key(self):
        """Return the VAPID public key for push subscription."""
        try:
            with open(VAPID_FILE) as f:
                for line in f:
                    if line.startswith("VAPID_PUBLIC_KEY="):
                        key = line.strip().split("=", 1)[1]
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"key": key}).encode())
                        return
        except FileNotFoundError:
            pass
        self.send_response(500)
        self.end_headers()

    def handle_subscribe(self):
        """Store a push subscription."""
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        try:
            sub = json.loads(body)
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return

        # New page sends {"subscription": {...}, "deviceId": "..."}; one
        # subscription per device, so re-enabling notifications on a phone
        # replaces its old subscription instead of piling up duplicates.
        device_id = None
        if "subscription" in sub:
            device_id = sub.get("deviceId")
            sub = sub["subscription"]
        if not isinstance(sub, dict) or not sub.get("endpoint"):
            self.send_response(400)
            self.end_headers()
            return
        if device_id:
            sub["deviceId"] = device_id

        with subscriptions_lock:
            before = len(subscriptions)
            subscriptions[:] = [
                s for s in subscriptions
                if s.get("endpoint") != sub["endpoint"]
                and not (device_id and s.get("deviceId") == device_id)
            ]
            subscriptions.append(sub)
            save_subscriptions()
            print(f"[push] subscription saved ({before} -> {len(subscriptions)})")

        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True}).encode())

    def serve_cry_log(self):
        """Return cry history as JSON array. Optional ?hours=N parameter."""
        from urllib.parse import urlparse, parse_qs
        params = parse_qs(urlparse(self.path).query)
        hours = float(params.get("hours", [24])[0])
        cutoff = time.time() - (hours * 3600)

        events = []
        try:
            with open(CRY_LOG_FILE, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                        if event["ts"] >= cutoff:
                            events.append(event)
                    except json.JSONDecodeError:
                        pass
        except FileNotFoundError:
            pass

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(events).encode())

    def log_message(self, format, *args):
        pass


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def main():
    load_vapid()
    load_subscriptions()
    load_pushover()
    Thread(target=watch_health, daemon=True).start()

    watcher = Thread(target=watch_events, daemon=True)
    watcher.start()

    print(f"[sse] Serving on port {PORT}")
    # localhost only: nginx is the single front door (/api/, /events).
    server = ThreadedHTTPServer(("127.0.0.1", PORT), SSEHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
