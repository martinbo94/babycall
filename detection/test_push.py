#!/usr/bin/env python3
"""Send a test push notification to all subscribers."""

import json
from pathlib import Path
from pywebpush import webpush

SUBS_FILE = "/run/shm/babycall/push_subscriptions.json"
VAPID_FILE = Path(__file__).parent / "vapid_keys.env"

# Load VAPID keys
priv_key = ""
email = ""
with open(VAPID_FILE) as f:
    for line in f:
        if line.startswith("VAPID_PRIVATE_KEY="):
            priv_key = line.strip().split("=", 1)[1]
        if line.startswith("VAPID_EMAIL="):
            email = line.strip().split("=", 1)[1]

# Load subscriptions
with open(SUBS_FILE) as f:
    subs = json.load(f)

print(f"Sending test push to {len(subs)} subscriber(s)...")

payload = json.dumps({"title": "Babycall", "body": "Test-varsling!"})
for i, sub in enumerate(subs):
    try:
        webpush(sub, payload, vapid_private_key=priv_key, vapid_claims={"sub": email})
        print(f"  [{i+1}] Sent OK")
    except Exception as e:
        print(f"  [{i+1}] Error: {e}")
