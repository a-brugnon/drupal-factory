# Dashboard: progress without chat

The orchestrator reports progress by writing events, not by posting chat messages. The user watches
a local live page and does not have to ask where the run stands. Setting: `DASHBOARD` in the project
profile, `on` by default. Run id = the ID given to `run-log.sh` (the ticket ID, or the epic ID for a
batch).

## Start (once per run, at ticket start)

After the run log starts (`branch-start.md`): `bash <plugin-root>/scripts/dashboard.sh start`. It is
idempotent and prints the URL (the port is `DASHBOARD_PORT`, the next free one when taken). Give the
user the URL **once**, in one line, the first time in the conversation; do not repeat it per ticket.
If it fails (exit 3), say so once and continue: the events are still written, only the page is
missing. The server is read-only and listens on 127.0.0.1 only. It is left running; `dashboard.sh
stop` ends it.

When `DASHBOARD` is `off`, no event is written and nothing is started: post the short progress
lines in the conversation instead, as the autonomous-run rules describe.

## Emit (every state change)

`bash <plugin-root>/scripts/emit-event.sh <RUN-ID> --status <status> [--ticket KEY] [--phase P]
[--agent A] [--slices N/M] [--level warn|error] [--url U] [--branch B] "one short line"`. The
timestamp is added by the script: never type one. One line, no secret, no ticket text. A failed
write never blocks the work.

| Moment | Status | Fields |
|---|---|---|
| Ticket accepted (branch step) | `queued` | `--ticket`, `--branch`, the ticket title as message |
| Propose started | `planning` | `--phase propose` |
| Plan audit running / folded | `planning` | `--phase audit` |
| Public surface validation or any high-risk stop: the run waits for the user | `awaiting-user` | the exact question or the choice needed as message |
| User replied | the status the run resumes in | |
| Explore, implement, per wave | `implementing` | `--phase "wave N"`, `--slices done/total`, `--agent` |
| Code, spec and documentation reviews, fix rounds | `reviewing` | `--phase "review"` or `"fix round N"`, `--agent` |
| All commits made | `committed` | |
| MR opened | `mr` | `--url`, once per run, no `--ticket` |
| Ticket complete (Jira moved to review, state files final) | `done` | |
| Blocked, failed, runaway agent | `blocked` or `failed` | `--level error` and the reason |
| Batch-level or run-level note, "run finished" | `info` | no `--ticket` |

Emit at every status change and at every wave or phase change, nothing in between: the dashboard
computes durations from the timestamps, so a heartbeat adds no information.

## What the chat keeps

With the dashboard on, the conversation carries only: the dashboard URL (once), the stops that need
the user (a high-risk stop, the Public surface validation), the end-of-ticket digest, and answers to
what the user asks. No objective block, no per-phase progress line, no per-agent message.
