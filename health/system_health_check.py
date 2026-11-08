#!/usr/bin/env python3
"""System health check for a Hermes Agent host.

Prints "[SILENT]" when healthy. Prints an alert report otherwise. Exit 0 always,
because the delivery decision rides on stdout content, not the exit code.

Checks: gateway liveness, optional local LLM endpoint, optional remote host,
cron failures in the last 24h, disk headroom, Time Machine, gateway error log,
and active model/provider.

Configure with environment variables; nothing is hardcoded to a particular host.
"""
import json, sqlite3, os, re, subprocess

HOME = os.path.expanduser("~")
HERMES = os.environ.get("HERMES_HOME") or os.path.join(HOME, ".hermes")
TMP = os.environ.get("TMPDIR", "/tmp")
KEY_FILE = os.path.join(HERMES, ".env")
# Optional: set these to enable the remote-endpoint checks. Empty = skipped.
SPARK_HOST = os.environ.get("SPARK_HOST", "")
SPARK_USER = os.environ.get("SPARK_USER", "")
SPARK_PORT = os.environ.get("SPARK_PORT", "8888")
DISK_WARN_PCT = int(os.environ.get("DISK_WARN_PCT", "90"))
TIMEOUT = 600
issues, lines = [], []
lines.append("=== SYSTEM HEALTH CHECK ===")

def sh(cmd, timeout=25):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""

def env_value(name):
    """Read NAME=value from the Hermes .env file."""
    try:
        with open(KEY_FILE) as f:
            for line in f:
                if line.startswith(name + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""

# 1. Gateway liveness.
# pgrep -f against a long interpreter command line is unreliable (macOS truncates
# the argv it matches on), so prefer the gateway's own state file and confirm the
# recorded pid is actually alive.
gp = ""
try:
    with open(os.path.join(HERMES, "gateway_state.json")) as f:
        state = json.load(f)
    pid = int(state.get("pid") or 0)
    if pid and state.get("gateway_state") == "running":
        try:
            os.kill(pid, 0)
            gp = str(pid)
        except ProcessLookupError:
            pass
        except PermissionError:
            gp = str(pid)  # alive, owned by another user
except Exception:
    gp = sh("pgrep -f 'gateway run' | head -1").strip()
lines.append(f"1. Gateway: {'OK running (PID ' + gp + ')' if gp else 'DOWN'}")
if not gp: issues.append("Gateway is down")

# 2. Optional local LLM endpoint (OpenAI-compatible).
if SPARK_HOST:
    key = env_value("SPARK_VLLM_API_KEY") or env_value("SPARK_LLM_API_KEY")
    url = f"http://{SPARK_HOST}:{SPARK_PORT}/v1/models"
    probe_out = os.path.join(TMP, "llm-probe.json")
    auth = f'-H "Authorization: Bearer {key}" ' if key else ""
    code = sh(f'curl -sf -m 5 {auth}{url} -w \'%{{http_code}}\' -o "{probe_out}" 2>/dev/null || echo 000').strip()
    model = ""
    if code.endswith("200"):
        try:
            model = json.load(open(probe_out))["data"][0]["id"]
        except Exception:
            model = "unknown"
    lines.append(f"2. LLM endpoint {SPARK_HOST}:{SPARK_PORT}: {'OK ' + model if code.endswith('200') else 'FAILED (HTTP ' + code + ')'}")
    if not code.endswith("200"): issues.append(f"LLM endpoint unhealthy (HTTP {code})")

    # 2b. Remote host memory headroom + container state.
    if SPARK_USER:
        ssh = sh(f'ssh -o ConnectTimeout=6 -o StrictHostKeyChecking=no {SPARK_USER}@{SPARK_HOST} '
                 f'"free -g | head -2 | tail -1; docker ps --format \'{{{{.Names}}}} {{{{.Status}}}}\' | head -3"', timeout=25).strip()
        if ssh:
            lines.append("2b. Remote host:\n    " + ssh.replace("\n", "\n    "))
        else:
            lines.append(f"2b. Remote host: SSH unreachable ({SPARK_USER}@{SPARK_HOST})")
            issues.append("Remote host unreachable over SSH")
else:
    lines.append("2. LLM endpoint: not configured (set SPARK_HOST to enable)")

# 3. Cron failures in last 24h (executions.db)
edb = os.path.join(HERMES, "cron", "executions.db")
if os.path.exists(edb):
    try:
        con = sqlite3.connect(f"file:{edb}?mode=ro", uri=True)
        bad = con.execute("SELECT job_id, error FROM executions WHERE started_at > datetime('now','-1 day') AND error IS NOT NULL AND error != ''").fetchall()
        con.close()
        msg = f"3. Cron (24h): {len(bad)} failed executions"
        for jid, err in bad[:6]:
            msg += f"\n    {jid}: {err[:80]}"
        lines.append(msg)
        if bad: issues.append(f"{len(bad)} cron failures in last 24h")
    except Exception as e:
        lines.append(f"3. Cron db: unreadable ({e})")

# 4. Disk headroom on the volume holding $HOME.
du = sh(f'df -h "{HOME}" | awk \'NR==2 {{print $5}}\'').strip().rstrip("%")
lines.append(f"4. Disk {HOME}: {du}% used")
if du and du.isdigit() and int(du) >= DISK_WARN_PCT:
    issues.append(f"Disk at {du}% — free space before the next large job")
    lines.append("4b. Top space users:")
    for path in (os.path.join(HOME, ".cache"), os.path.join(HOME, "Library", "Caches"),
                 os.path.join(HOME, "Downloads"), os.path.join(HOME, "Desktop")):
        if os.path.isdir(path):
            top = sh(f'du -xh -d 1 "{path}" 2>/dev/null | sort -rh | head -4', timeout=TIMEOUT)
            if top.strip():
                lines.append("    " + path.replace(HOME, "~") + ":")
                lines.extend("      " + l for l in top.strip().splitlines())

# 5. Time Machine destination (macOS only).
try:
    if subprocess.run(["tmutil", "destinationinfo"], capture_output=True, text=True, timeout=20).stdout.strip():
        lines.append("5. Time Machine: destination configured")
    else:
        lines.append("5. Time Machine: NO DESTINATION — automatic backups are off")
        issues.append("Time Machine off — manual snapshots are the only backup")
except Exception:
    lines.append("5. Time Machine: not applicable")

# 6. Telegram + Nous (gateway routing health)
tg = sh(f"tail -40 {os.path.join(HERMES, 'logs', 'gateway.error.log')} 2>/dev/null | grep -c 'Telegram'").strip()
lines.append(f"6. Telegram path: {'recent errors — sticky-path fallback active' if tg and tg != '0' else 'quiet'}")

# 7. Model / sessions (informational)
st = sh("hermes status 2>/dev/null")
for pat, label in (("Model:\\s+(\\S+)", "Model"), ("Provider:\\s+(\\S+)", "Provider")):
    m = re.search(pat, st)
    if m: lines.append(f"7. {label}: {m.group(1)}")

# healthy => print ONLY "[SILENT]" (gateway suppresses it; no Telegram spam);
# issues => alert + full detail. Exactly one branch prints.
if not issues:
    print("[SILENT]")
else:
    print("ALERT — ISSUES FOUND:")
    for i in issues:
        print("  - " + i)
    print()
    print("\n".join(lines))
