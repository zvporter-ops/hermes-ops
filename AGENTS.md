# AGENTS.md — hermes-ops

Guidance for coding agents (Hermes, Codex, Claude Code, Cursor, Zed) working in this repo.

## What this repo is

Dependency-free operational scripts for a Hermes Agent host and a local LLM endpoint. Standard
library only — no `requirements.txt`, no install step. Every script is run directly with `python3`.

| Path | Role |
|---|---|
| `watchdogs/spark_health_check.py` | Endpoint probe. Prints `[SILENT]` when healthy, an alert otherwise. |
| `health/system_health_check.py` | Host health: gateway, endpoint, cron failures, disk, Time Machine, active model. |
| `bench/` | Endpoint benchmarking (latency and throughput across OpenAI-compatible endpoints). |
| `repo_shape/check_repo_shape.py` | Janitor: file-size and directory-count gate; exits 1 with fix instructions. |
| `tests/` | `unittest` suite, offline, no network. |

## Invariants — do not break these

1. **Delivery rides on stdout, not exit code.** A probe that is healthy must print exactly
   `[SILENT]` (and nothing else). Any other output is treated as an alert by cron and will page
   the operator. Exit code stays 0 on the silent path.
2. **No hardcoded host, path, or chat id.** Everything comes from environment variables:
   `HERMES_HOME`, `SPARK_HOST`, `SPARK_USER`, `SPARK_PORT`, `DISK_WARN_PCT`, `TELEGRAM_CHAT_ID`.
   A literal `/Users/<name>` or a bare IP in a script is a bug, not a convenience.
3. **No third-party imports.** If a change needs `requests`, `psutil`, or `yaml`, it belongs in a
   different repo or behind a `try/except ImportError` fallback to stdlib.
4. **Every new script gets a test.** A watchdog that only fails in production is a watchdog nobody
   trusts; the suite is the contract.

## Commands

```bash
python3 -m py_compile watchdogs/*.py health/*.py bench/*.py repo_shape/*.py
python3 -m unittest discover -s tests -v
python3 repo_shape/check_repo_shape.py .
python3 health/system_health_check.py        # prints [SILENT] on a healthy host
```

These are exactly the steps in `.github/workflows/ci.yml` — run them before you claim a change works.
A green local run and a green CI run must be the same command list.

## Style

- Keep each script under the shape gate's file-size limit; split rather than grow.
- Docstring first line states what the script prints, not what it checks.
- Errors go to stderr with the literal next action ("set SPARK_HOST or unset the check").
