#!/usr/bin/env python3
"""
SSE server for babycall detection events.

Watches the events JSON-lines file and streams new events to connected
browsers via Server-Sent Events.

Runs on port 8080, proxied by nginx at /events.
"""

import json
import os
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from threading import Thread, Lock

EVENTS_FILE = "/run/shm/babycall/events.jsonl"
PORT = 8080

# Shared state: latest event
latest_event = {"ts": 0, "type": "quiet", "confidence": 0.0}
latest_lock = Lock()


def watch_events():
    """Tail the events file and update latest_event."""
    global latest_event
    last_pos = 0
    last_inode = None

    while True:
        try:
            stat = os.stat(EVENTS_FILE)
            # Detect file truncation or rotation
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

    def log_message(self, format, *args):
        # Suppress default request logging
        pass


def main():
    # Start file watcher in background
    watcher = Thread(target=watch_events, daemon=True)
    watcher.start()

    print(f"[sse] Serving on port {PORT}")
    server = HTTPServer(("0.0.0.0", PORT), SSEHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
