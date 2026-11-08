# hermes-ops

Small, dependency-free operational scripts for running a [Hermes Agent](https://github.com/NousResearch/hermes-agent)
host and a local LLM endpoint. Pure Python standard library — no pip install, no virtualenv.

Every script follows the same delivery convention: **print `[SILENT]` (or nothing) when healthy, print an alert
when not, and always exit 0.** Cron jobs use the stdout text — not the exit code — to decide whether to notify
you. See [`docs/silent-convention.md`](docs/silent-convention.md).

## What's here

| Script | Purpose |
|---|---|
| `watchdogs/gateway_watchdog.py` | External watchdog for the Hermes gateway. Runs *outside* the gateway (launchd/systemd, every 5 min) so it can restart a gateway that died with no exit path. Verifies the new pid actually serves before declaring recovery. |
| `watchdogs/compression_watchdog.py` | Warns **before** context compression kills a session — fires when a session accumulates truncated-summary events, so you can start a new session instead of losing the run. |
| `watchdogs/spark_health_check.py` | Probes an OpenAI-compatible endpoint's `/v1/models`. Alerts DOWN / STILL DOWN / RECOVERED with edge-triggered state, so you get one message per transition instead of one per poll. |
| `health/system_health_check.py` | One-pass host check: gateway liveness, LLM endpoint, cron failures in 24h, disk headroom with top space users, Time Machine, gateway error log, active model/provider. |
| `health/session_audit.py` | Dumps agent sessions from `state.db` to CSV with category counts and token totals. Useful for finding what you actually spend tokens on. |
| `bench/model_bench.py` | Benchmarks up to three OpenAI-compatible endpoints on TTFT, tokens/sec, and pass/fail quality checks. Splits transport (`llm_client.py`) from the runner. |
| `repo_shape/check_repo_shape.py` | File-size and directory-file-count janitor. Exits **1** with imperative fix messages — designed as a feedback channel for coding agents, not a warning generator. |

## Why these exist

Each script encodes a failure that cost real time:

- **Gateway watchdog** — a gateway process died with no exit path and the host was offline for 92 minutes. A
  watchdog that lives inside the gateway cannot heal the gateway.
- **Compression watchdog** — sessions were dying mid-run because context compression failed silently. The
  alert fires *before* the death, not after.
- **Health check** — `pgrep -f 'hermes.*gateway'` reported DOWN while the gateway was running. macOS truncates
  the argv that `pgrep` matches on, so a long interpreter command line never matched. This version reads the
  gateway's own state file and confirms the recorded pid is alive.
- **Repo-shape janitor** — agents ignore warnings. A linter that exits 0 on oversize files teaches nothing;
  one that exits 1 with "SPLIT at a natural boundary (~line 300)" changes behavior.

## Install

```bash
git clone <this repo> ~/hermes-ops
chmod +x ~/hermes-ops/watchdogs/*.py ~/hermes-ops/health/*.py
```

No dependencies. Python 3.10+.

## Configure

Everything is environment-driven. Nothing is hardcoded to a host.

| Variable | Used by | Meaning |
|---|---|---|
| `HERMES_HOME` | all | Defaults to `~/.hermes` |
| `SPARK_VLLM_BASE_URL` | spark_health_check, model_bench | OpenAI-compatible base URL, e.g. `http://localhost:8000/v1` |
| `SPARK_VLLM_API_KEY` | spark_health_check, system_health_check | Bearer token (blank is allowed) |
| `SPARK_HOST` / `SPARK_USER` / `SPARK_PORT` | system_health_check | Set `SPARK_HOST` to enable the remote-endpoint block; leave empty to skip it |
| `SPARK_HEALTH_STATE` | spark_health_check | State file path for edge-triggered alerts |
| `TELEGRAM_CHAT_ID` | gateway_watchdog | Alert destination; blank disables Telegram |
| `DISK_WARN_PCT` | system_health_check | Disk alert threshold (default 90) |

## Schedule them

launchd (macOS) — gateway watchdog every 5 minutes:

```xml
<key>StartInterval</key><integer>300</integer>
<key>ProgramArguments</key>
<array>
  <string>/usr/bin/python3</string>
  <string>/Users/you/hermes-ops/watchdogs/gateway_watchdog.py</string>
</array>
```

Hermes cron (`no_agent` job, output decides delivery):

```bash
hermes cron create --schedule "*/30 * * * *" \
  --no-agent --command "python3 ~/hermes-ops/watchdogs/spark_health_check.py"
```

## Verified

Run on the author's host, 2026-11-03:

- 7/7 modules compile; `repo_shape/check_repo_shape.py` reports `repo shape ok` (exit 0).
- `system_health_check.py` → gateway `OK running (PID 68667)` where the old pgrep probe reported DOWN.
- `model_bench.py` against a live vLLM endpoint → `TTFT=1.54s  TPS=39.6  Tokens=61  [PASS]`, exit 0.
- `spark_health_check.py` → `[SILENT]` on a healthy endpoint; `compression_watchdog.py` → `[SILENT]`.

## Tests

```bash
python3 -m unittest discover -s tests -v    # 6 tests
```

`tests/test_repo_shape.py` exercises the janitor directly: oversize files flagged with a `SPLIT` message,
comments and blank lines excluded from the count, skipped directories ignored, and the file-count rule.

CI compiles every module, runs the suite, and runs the janitor on the repo itself
(`.github/workflows/ci.yml`).

## Related

Part of a set built on the same host:

- [`transcript-forge`](https://github.com/zvporter-ops/transcript-forge) — two-pass transcript distillation with a
  mechanical quote gate
- [`cgp`](https://github.com/zvporter-ops/cgp) — confidence-gated retrieval that abstains when the corpus is silent
- [`hermes-skills`](https://github.com/zvporter-ops/hermes-skills) — 39 agent skills, including the ops conventions
  these scripts encode

## License

MIT. See `LICENSE`.
