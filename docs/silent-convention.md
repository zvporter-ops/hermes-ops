# The silent convention

Every script in this repo reports through **stdout text**, not exit status.

```
healthy   -> print "[SILENT]" (or nothing)
unhealthy -> print an alert block
exit code -> 0 in both cases
```

## Why

Schedulers that deliver on failure (`&& notify || notify`) cannot distinguish "the check ran and the host is
fine" from "the check crashed". Exit 0 always, and let the text decide:

- A Hermes `no_agent` cron job delivers a message only when stdout is non-empty and is not `[SILENT]`.
- A launchd job with `StandardOutPath` gives you a log where silence means health.
- A shell wrapper can do `out=$(script); [ -n "$out" ] && [ "$out" != "[SILENT]" ] && notify "$out"`.

This also means a crashing watchdog is invisible unless you watch its own exit path. Two guards:

1. Wrap `main()` so an exception prints a real alert line instead of a traceback.
2. Add a heartbeat: if the state file has not been written in N cycles, alert. A watchdog that stopped running
   looks exactly like a healthy host.

## Edge triggering

A poll-triggered alert fires every cycle: a 30-minute probe on a two-hour outage sends four messages. Keep a
small JSON state file and alert only on transitions:

| previous | current | message |
|---|---|---|
| healthy | down | `DOWN` |
| down | down | `STILL DOWN` (once, or on a longer interval) |
| down | healthy | `RECOVERED` |
| healthy | healthy | nothing |

The state file also gives you `since` timestamps for free, which is what people actually want to know.
