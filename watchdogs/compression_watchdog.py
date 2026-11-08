#!/usr/bin/env python3
"""Compression-failure watchdog. Alerts when a session's context compression
starts failing (summary truncated / context overflow) BEFORE the session dies,
so the user can run /new in time. Prints [SILENT] when quiet; alert lines
otherwise. Exit 0 always (cron no_agent script; delivery rides on stdout).

Alert tiers (once per session per tier, deduped via state file):
  WARN  - >=2 truncated-summary events for one session -> run /new now
  DEAD  - 'Cannot compress further' seen -> session is dying; /new + check lanes
"""
import os, re, json, collections

STATE = os.path.expanduser("~/.hermes/state/compression_watch.json")
LOGS = [os.path.expanduser("~/.hermes/logs/errors.log")]
TAIL_BYTES = 400_000  # only scan the tail; rotated .1/.2 are historical

RE_TRUNC = re.compile(r"^(\S+ \S+) WARNING \[(\w+)\] agent\.context_compressor: Failed to generate context summary")
RE_DEAD  = re.compile(r"^(\S+ \S+) ERROR \[(\w+)\] agent\.conversation_loop: Context length exceeded: ([\d,]+) tokens\. Cannot compress further")
# keep-alive guard: also catch "insufficient progress" — compression fighting the ceiling and losing
RE_STALL = re.compile(r"^(\S+ \S+) WARNING \[(\w+)\] agent\.conversation_loop: Pre-API compression made insufficient progress")

def read_tails():
    lines = []
    for p in LOGS:
        try:
            with open(p, "rb") as f:
                size = f.seek(0, 2)
                if size > TAIL_BYTES:
                    f.seek(size - TAIL_BYTES)
                    f.readline()  # drop partial line
                else:
                    f.seek(0)
                lines.extend(f.read().decode("utf-8", "replace").splitlines())
        except OSError:
            pass
    return lines

def main():
    trunc = collections.Counter()   # session -> count of truncated-summary events in tail
    dead = {}                        # session -> (last ts, tokens)
    for line in read_tails():
        m = RE_TRUNC.match(line)
        if m:
            trunc[m.group(2)] += 1
            continue
        m = RE_STALL.match(line)
        if m:
            trunc[m.group(2)] += 1
            continue
        m = RE_DEAD.match(line)
        if m:
            dead[m.group(2)] = (m.group(1), m.group(3))

    try:
        with open(STATE) as f:
            seen = json.load(f)
    except Exception:
        seen = {}

    lines = []
    for sess, toks in dead.items():
        key = sess + ":dead"
        if key not in seen:
            lines.append("[DEAD] session %s OVERFLOWED (last at %s, %s tokens) — it is failing every turn now. Start /new; long-task work belongs in /delegate or a fresh session, not one mega-session." % (sess, toks[0], toks[1]))
            seen[key] = toks[0]
    for sess, n in trunc.items():
        if n >= 2:
            key = sess + ":warn"
            if key not in seen and sess not in dead:
                lines.append("[WARN] session %s: compression failing (truncated summaries x%d) — context is growing faster than it can shrink. Run /new or /compress within the hour or the session will die. If long research, use /delegate for subtasks." % (sess, n))
                seen[key] = n
            elif sess in dead and (sess + ":warn") not in seen:
                seen[sess + ":warn"] = n  # don't warn retroactively once already DEAD-alerted

    # prune state keys for sessions not in tail window (keeps file small)
    seen = {k: v for k, v in seen.items() if k.split(":")[0] in set(trunc) | set(dead)}

    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump(seen, f)

    if not lines:
        lines = ["[SILENT]"]
    print("\n".join(lines))

main()
