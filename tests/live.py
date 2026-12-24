"""Checks the running server after a deploy.

    python tests/live.py https://nazel-api.onrender.com <commit>
"""

import json
import sys
import time
import urllib.error
import urllib.request

base, commit = sys.argv[1].rstrip("/"), sys.argv[2][:7]


def call(path: str, body: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(
        base + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "nazel-live-check"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, {"text": text[:200]}
    except (OSError, ValueError) as e:
        return 0, {"error": str(e)}


# Building and starting takes a few minutes; the old version answers until then.
health: dict = {}
deadline = time.time() + 16 * 60
while time.time() < deadline:
    status, health = call("/health")
    print(time.strftime("%H:%M:%S"), status, health, flush=True)
    if status == 200 and health.get("commit") == commit:
        break
    time.sleep(20)
else:
    sys.exit(f"{commit} is not running")

failed = []
if not health.get("caller_known"):
    failed.append("callers can not be told apart: check NAZEL_CLIENT_IP_HEADER")
if not health.get("auth"):
    for url in ("http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:8000/health", "http://10.0.0.1/a.mp4"):
        status, answer = call("/api/extract", {"url": url})
        print(url, status, answer, flush=True)
        if status != 400:
            failed.append(f"{url} was not refused")
    # Says whether a normal link works. Not a failure: the other site may be down.
    print("a normal link:", *call("/api/extract", {"url": "https://www.w3schools.com/html/mov_bbb.mp4"}), flush=True)
sys.exit("\n".join(failed) or None)
