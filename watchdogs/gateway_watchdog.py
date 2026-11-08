#!/usr/bin/env python3
"""External watchdog for the Hermes gateway.

Runs OUTSIDE the gateway (launchd LaunchAgent, every 5 min) so it can heal a
gateway that died with no exit path — the failure mode that left Hermes offline
for 92 minutes on 2026-10-28.

Heal criteria (any one):
  * gateway_state.json missing / unreadable
  * recorded pid is not alive
  * state file stale (> STALE_S since last write)
  * control socket missing while state claims running

Action: launchctl kickstart -k the gateway, then verify recovery.
Exit codes: 0 healthy or healed, 2 heal attempted but failed.
"""
from __future__ import annotations

import json
import os
import re
import socket
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
HERMES = Path(os.environ.get("HERMES_HOME") or (HOME / ".hermes"))
DRY_RUN = os.environ.get("HERMES_WATCHDOG_DRY_RUN") == "1"
STATE = HERMES / "gateway_state.json"
SOCK = HERMES / "gateway.sock"
ENV_FILE = HERMES / ".env"
LABEL = "ai.hermes.gateway"
STALE_S = 180.0          # housekeeping writes every 60s; 3 missed cycles = wedged
TRANSITION_GRACE_S = 120.0  # startup/teardown handoff: state file lags the new pid
VERIFY_TIMEOUT_S = 120.0
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def log(msg: str) -> None:
    print(f"{datetime.now().isoformat(timespec='seconds')} {msg}", flush=True)


def telegram(text: str) -> None:
    try:
        token = ""
        for line in ENV_FILE.read_text(errors="ignore").splitlines():
            if line.startswith("TELEGRAM_BOT_TOKEN="):
                token = line.split("=", 1)[1].strip().strip('"').strip("'")
                break
        if not token or not CHAT_ID:
            return
        data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=20
        ).read()
    except Exception as exc:  # never let alerting break healing
        log(f"telegram alert failed: {exc}")


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sock_responsive(path: Path, timeout: float = 2.0) -> bool:
    """True when something actually accepts on the control socket."""
    try:
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.settimeout(timeout)
        conn.connect(str(path))
        conn.close()
        return True
    except OSError:
        return False


def last_wake_age() -> float | None:
    """Seconds since this machine last woke from sleep (macOS kern.waketime).

    A suspended Mac gives the gateway no CPU, so gateway_state.json freezes while
    the machine sleeps. Treating that frozen file as a wedge is what made the
    watchdog SIGKILL healthy gateways through the 2026-10-29 Maintenance Sleep
    cycles. Returns None when the value is unavailable (non-macOS).
    """
    try:
        out = subprocess.run(
            ["sysctl", "-n", "kern.waketime"], capture_output=True, text=True, timeout=5
        )
        match = re.search(r"sec = (\d+)", out.stdout)
        if match:
            return time.time() - int(match.group(1))
    except Exception:
        pass
    return None


def check() -> tuple[bool, str]:
    if not STATE.exists():
        return False, "gateway_state.json missing"
    try:
        state = json.loads(STATE.read_text())
    except Exception as exc:
        return False, f"gateway_state.json unreadable: {exc}"

    pid = int(state.get("pid") or 0)
    gstate = state.get("gateway_state")
    updated = state.get("updated_at") or ""
    age = None
    try:
        age = time.time() - datetime.fromisoformat(
            updated.replace("Z", "+00:00")
        ).timestamp()
    except Exception:
        pass

    if not pid_alive(pid):
        return False, f"pid {pid} not alive (state={gstate})"
    if age is None:
        return False, f"updated_at unparseable: {updated!r}"

    # Sleep grace: a laptop that just woke has a stale state file because the
    # process got no CPU while suspended. That is not a wedge — do not kill it.
    wake_age = last_wake_age()
    if wake_age is not None and wake_age < STALE_S and age > STALE_S:
        return True, (
            f"sleep grace: system woke {wake_age:.0f}s ago, state age {age:.0f}s, "
            f"pid {pid} — letting it resume"
        )

    # Transitional grace: a graceful restart writes gateway_state=stopped and the
    # replacement pid can open the control socket before the state file catches up.
    # Without this the watchdog kickstarts the *new* gateway (2026-10-29 19:23:43
    # SIGKILLed pid 63964 0.3s after it started listening).
    if gstate not in ("running", "starting") and age < TRANSITION_GRACE_S:
        return True, (
            f"transitional {gstate} (pid {pid} alive, state age {age:.0f}s) — no action"
        )

    if age > STALE_S:
        return False, f"state stale {age:.0f}s (> {STALE_S:.0f}s), pid {pid}"
    if gstate not in ("running", "starting"):
        return False, f"gateway_state={gstate}, pid {pid}"
    if not SOCK.exists():
        return False, f"control socket missing, state claims {gstate} (pid {pid})"
    if not sock_responsive(SOCK):
        # Alive but wedged: the process holds the pid and the socket file, but nothing
        # accepts on it. launchd will not relaunch a live process, so this is the
        # failure the watchdog exists for (2026-10-28 20:45-21:02 wedge).
        return False, f"control socket not accepting (wedged), state age {age:.0f}s, pid {pid}"
    return True, f"healthy: pid {pid}, {gstate}, state age {age:.0f}s"


def dump_stacks(pid: int) -> None:
    """Ask the wedged gateway for an all-thread stack dump before we kill it.

    The gateway registers faulthandler on SIGUSR2 (gateway/run_startup.py), writing to
    ~/.hermes/logs/gateway_faulthandler.log. If it never registered, SIGUSR2's default
    action terminates the process — which is what we are about to do anyway.
    """
    try:
        os.kill(pid, signal.SIGUSR2)
        time.sleep(2.0)
        log(f"SIGUSR2 stack dump requested from pid {pid} -> logs/gateway_faulthandler.log")
    except Exception as exc:
        log(f"stack dump request failed: {exc}")


def kickstart() -> None:
    uid = os.getuid()
    subprocess.run(
        ["launchctl", "kickstart", "-k", f"gui/{uid}/{LABEL}"],
        capture_output=True,
        timeout=60,
    )


def verify() -> tuple[bool, str]:
    deadline = time.time() + VERIFY_TIMEOUT_S
    last = "no state yet"
    while time.time() < deadline:
        ok, detail = check()
        last = detail
        if ok:
            return True, detail
        time.sleep(5)
    return False, last


def recorded_pid() -> int:
    try:
        return int(json.loads(STATE.read_text()).get("pid") or 0)
    except Exception:
        return 0


def main() -> int:
    ok, detail = check()
    if ok:
        log(f"OK {detail}")
        return 0

    log(f"UNHEALTHY {detail} -> kickstarting {LABEL}")
    if DRY_RUN:
        log("DRY_RUN: skipping stack dump, kickstart and telegram alert")
        return 0
    pid = recorded_pid()
    if pid and pid_alive(pid):
        dump_stacks(pid)
    telegram(f"⚠️ Hermes gateway watchdog: {detail}. Restarting gateway.")
    kickstart()
    healed, vdetail = verify()
    if healed:
        log(f"HEALED {vdetail}")
        telegram(f"✅ Hermes gateway recovered: {vdetail}")
        return 0
    log(f"HEAL FAILED {vdetail}")
    telegram(f"❌ Hermes gateway did not recover after restart: {vdetail}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
