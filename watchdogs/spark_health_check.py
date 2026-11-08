#!/usr/bin/env python3
"""Spark vLLM health probe. Prints [SILENT] when healthy; prints alert lines otherwise.
Exit 0 always (cron no_agent script; delivery decision rides on stdout content)."""
import json, os, urllib.error, urllib.request

STATE = os.path.expanduser(os.environ.get("SPARK_HEALTH_STATE", "~/.hermes/state/spark_health.json"))
BASE = os.environ.get("SPARK_VLLM_BASE_URL", "").rstrip("/")
KEY = os.environ.get("SPARK_VLLM_API_KEY", os.environ.get("SPARK_LLM_API_KEY", "")).strip()

if not BASE:
    # Unconfigured: print nothing. Empty stdout means no cron delivery.
    raise SystemExit(0)

def probe(url):
    req = urllib.request.Request(url + "/models",
                                 headers={"Authorization": "***" + KEY} if KEY else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
            models = [m.get("id") for m in body.get("data", [])]
            return r.status, models
    except Exception as e:
        return None, str(e)[:160]

def now():
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")

def main():
    st, detail = probe(BASE)
    healthy = st == 200 and isinstance(detail, list) and len(detail) > 0
    prev = {}
    try:
        with open(STATE) as f: prev = json.loads(f.read())
    except Exception: pass
    was = prev.get("healthy", True)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump({"healthy": healthy, "ts": now(), "via": BASE, "fail_detail": None if healthy else detail}, f)
    lines = []
    if not healthy and was:
        lines.append("SPARK DOWN: %s unreachable -> %s (agent will fall back to a cloud model; answers are not coming from the local endpoint)" % (BASE, detail))
    if not healthy and not was:
        lines.append("SPARK STILL DOWN: last failure %s, now: %s" % (prev.get("ts"), detail))
    if healthy and not was:
        lines.append("SPARK RECOVERED at %s via %s" % (now(), BASE))
    if not lines:
        lines = ["[SILENT]"]
    print("\n".join(lines))

main()
