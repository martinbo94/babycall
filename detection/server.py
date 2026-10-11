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
import time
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
PORT = 8080

# Shared state
latest_event = {"ts": 0, "type": "quiet", "confidence": 0.0}
latest_lock = Lock()
subscriptions = []
subscriptions_lock = Lock()

# VAPID config
vapid_private_key = ""
vapid_email = ""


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


def send_push_notification(title, body):
    """Send Web Push notification to all subscribers."""
    if not vapid_private_key:
        return

    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        print("[push] pywebpush not installed, skipping push")
        return

    payload = json.dumps({"title": title, "body": body})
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

        # Remove expired subscriptions
        for i in reversed(failed):
            subscriptions.pop(i)
        if failed:
            save_subscriptions()
            print(f"[push] Removed {len(failed)} expired subscriptions")


def watch_events():
    """Tail the events file, update latest_event, and trigger push on cry."""
    global latest_event
    last_pos = 0
    last_inode = None
    last_push_time = 0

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
                            with latest_lock:
                                latest_event = event

                            # Send push on cry (with cooldown)
                            now = time.time()
                            if event.get("type") == "cry" and (now - last_push_time) > 30:
                                last_push_time = now
                                conf = round(event.get("confidence", 0) * 100)
                                Thread(
                                    target=send_push_notification,
                                    args=("Babycall", f"Gråt oppdaget ({conf}%)"),
                                    daemon=True,
                                ).start()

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
            try:
                while True:
                    with latest_lock:
                        event = latest_event.copy()

                    if event["ts"] > last_ts:
                        last_ts = event["ts"]
                        data = json.dumps(event)
                        self.wfile.write(f"data: {data}\n\n".encode())
                        self.wfile.flush()

                    time.sleep(0.5)
            except (BrokenPipeError, ConnectionResetError):
                pass

        elif self.path.startswith("/api/cry-log"):
            self.serve_cry_log()

        elif self.path == "/api/vapid-public-key":
            self.serve_vapid_key()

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

        with subscriptions_lock:
            # Avoid duplicates
            endpoints = [s.get("endpoint") for s in subscriptions]
            if sub.get("endpoint") not in endpoints:
                subscriptions.append(sub)
                save_subscriptions()
                print(f"[push] New subscription, total: {len(subscriptions)}")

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

    watcher = Thread(target=watch_events, daemon=True)
    watcher.start()

    print(f"[sse] Serving on port {PORT}")
    # localhost only: nginx is the single front door (/api/, /events).
    server = ThreadedHTTPServer(("127.0.0.1", PORT), SSEHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
