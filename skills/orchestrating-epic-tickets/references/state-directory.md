# Step 2b — Maintain a real-time resumable state directory

Before starting Step 3, create the state directory as **multiple files**, not one monolithic
file — a single growing file eventually forces a full read (by the agent and by the user) just
to find the one line that changed. Layout, under
`<STATE_DIR>/<epic-ticket-id>/` (`STATE_DIR` from the project profile):

- `INDEX.md` — the only file that must always be read to resume. Contains: the ordered ticket
  table (see status columns below), which ticket/file is currently active, the running subagent
  usage total, and one-line pointers to the other files. Keep this short (aim: readable in one
  pass, no scrolling through history).
- `standing-rules.md` — durable, cross-ticket decisions: repo-specific setup already done
  (config changes, external repo paths already confirmed — so they're never re-guessed), the
  credential-handling pattern, a log of user decisions already made (so they're never re-asked),
  and any standing process changes applied to this skill itself. Read only when checking
  "have we already decided X" — not needed for a routine resume.
- `usage/<ticket-id>.md` — one per-agent subagent usage log per ticket (agent name,
  `subagent_tokens`, tool-call count, duration — see `usage-watch.md`), created when the
  ticket's first subagent completes and updated as each further subagent completes. For any
  implementation/fix-type agent, dev and test-writing effort are logged as two separate rows
  (see `usage-watch.md`, Dev vs. test split). Ends with a `**<ticket-id> total: N tokens**` line,
  which is also what `INDEX.md`'s running total is summed from. Read only the file of the ticket
  being reported on (or analysed) — never the whole `usage/` directory.
- `repo-map.md` — a running, cross-ticket cache of what the step 4b explorer has already located:
  one entry per class/service/config-entity/API surface it identified, as `` `Fully\Qualified\Name`
  — one-line description — file:line (as of <ticket-id>) ``. Append to it after every explorer
  run; never delete an entry, only add. Give every explorer subagent this file's current content
  up front and tell it to check here before re-locating something from scratch, and to only
  actually re-verify (not blindly trust) an entry when the file path it names no longer exists or
  the ticket at hand touches that exact area — a stale entry silently trusted past that point is
  worse than the redundant lookup it was meant to save. Read/updated only by the explorer step;
  not needed for a routine resume.
- `tickets/<ticket-id>.md` — one file per ticket. Created at the very start of step 2 (Propose)
  with the ticket's raw Jira description written into it verbatim, before the propose subagent is
  spawned — every later subagent for this ticket (explorer, implementer, reviewers) is pointed at
  this file instead of having the description re-pasted into its prompt. While a ticket is
  **active**, keep it in full detail (exact resume procedure, real repo state verified via
  `git`/`tasks.md`, in-flight agent state) so a different agent with zero conversation history can
  pick up correctly from this file plus the repo's current state alone. Once a ticket is **fully done** (shipped,
  reviewed clean, archived) — compress its file down to a summary: final state, key
  decisions/deviations, notable gotchas, links to commits/MR/archive path. Drop the
  blow-by-blow round-by-round narrative at that point; git history, the OpenSpec archive, and
  the shipped docs are the durable record from then on, not this file.
  **An external party's answer (infra, a third team) or the user's closing/scope decision relayed
  in chat counts as a state-changing event the moment it is received** — write it into `tickets/<id>.md` before
  it is referenced in any subsequent subagent prompt, never after. Relaying it inline into a
  subagent's prompt without first recording it here is exactly the gap a later spec-compliance
  review will catch as a NON-COMPLIANT finding, costing a full extra fix-and-re-review round.

**Read these files narrowly.** They grow over a run and every full read stays in the context for
the rest of the session. Never `Read`/`cat` a whole `usage/<ticket-id>.md`, `standing-rules.md` or
`repo-map.md` when one fact is needed: take a ticket's total with
`tail -n 1 usage/<ticket-id>.md`, find a decision or entry with `grep -n -i '<keyword>' <file>`,
and use `Read` with `offset`/`limit` for a known section. Read `INDEX.md` and the active
`tickets/<id>.md` in full on a resume (that is their job); read in full any other file only when
about to edit it or when a narrow lookup was not enough. Do not re-read a file already in the
context unless it was edited since.

This whole directory is **local-only**: never commit it. `init-project.sh` puts `STATE_DIR`
(default `.drupal-factory/state/`) in the repo's `.gitignore`; add it yourself if it is missing.
Never move it under `.claude/`: Claude Code refuses agent edits there. Write everything in
**English**, regardless of the language the conversation is happening in — these files may be
read by a different agent/session later.

`INDEX.md`'s ordered ticket table needs **one status column per loop sub-stage**, not a single
overall status — dev, code review, and spec-compliance review advance and can fail
independently, and a single "in progress"/"done" column hides which one actually needs
attention:

| Column | Values |
|---|---|
| Dev | `not started` / `in progress` / `done` |
| Code review | `not started` / `in progress` / `done` / `KO` |
| Spec review | `not started` / `in progress` / `done` / `KO` |
| Doc review | `not started` / `in progress` / `done` / `KO` |

While a ticket waits for the Public surface validation (`propose.md`), its `Dev` column reads
`not started` and its one-line status in `INDEX.md` reads `awaiting surface validation`.

`KO` means that reviewer reported findings not yet resolved — distinct from `in progress` (the
reviewer hasn't finished yet) and from `done` (reviewer ran and reported no unresolved
findings). A ticket is only ready for the final approval-to-move-on stop once all four columns
read `done`. (A quick one-line status per ticket is enough in the `INDEX.md` table itself — the
per-substage detail can live in that ticket's own `tickets/<id>.md` file.)

Keep `INDEX.md` and the active ticket's file current after **every** state-changing event
(branch created, agent launched, agent finished, user approval received) — not just at the end.
The user can stop at any point and must be able to resume from `INDEX.md` plus the active
ticket's file alone, in a fresh session that has no memory of this conversation.
