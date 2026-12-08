# Loop steps 10-11 — Close out the ticket

## Step 10 — Close-out (automatic)

Archive the ticket's own OpenSpec change *first* (on the ticket's own branch, before pushing) —
the convention (visible in `openspec/changes/archive/`) is to archive right after implementation is
confirmed, independent of whether the MR has merged yet. The MR/push/Jira-status sequence alone is
not the whole close-out job. Concretely:

- Run `openspec status --change "<name>" --json`; if any artifact isn't `done`/`skipped` or
  `tasks.md` has unchecked items, fix it (tick a `Claude` task only with executed proof) and, if a `User` item remains, leave it
  unticked and list it in the digest; archive anyway.
- If the change has a delta spec (`artifactPaths.specs.existingOutputPaths` non-empty), its
  ADDED/MODIFIED/REMOVED/RENAMED requirements must reach the main specs under
  `openspec/specs/<capability-path>/spec.md` — never just move the change into `archive/`; an
  un-synced delta spec is exactly as incomplete as unexported config. If the current ticket's branch was created
  *before* an earlier ticket in the chain archived its own change (so the earlier ticket's
  archive commit isn't in this branch's history yet), merge that earlier ticket's branch in first
  (a plain merge commit, no rebase/force-push) so the main spec file actually exists to extend,
  rather than recreating it from scratch and risking a duplicate-creation conflict once both
  branches reach `MAIN_BRANCH`.
- Archive with the CLI: `openspec archive <change> --yes`. It applies every delta (added,
  modified, removed and renamed requirements, new capabilities included) to the main specs and
  moves the change to `openspec/changes/archive/<YYYY-MM-DD>-<change>/`. Never merge a delta or
  move the directory by hand. A new capability gets a placeholder Purpose (`TBD - created by
  archiving change ...`): replace it with one or two sentences from the proposal's Why. A change
  without any spec delta (tooling, docs only) uses `--skip-specs`.
- A requirement the ticket makes obsolete is a `## REMOVED Requirements` entry of the delta (with
  its reason), never a `## MODIFIED Requirements` entry saying it is superseded: the archive then
  drops it from the main spec instead of carrying an obsolete requirement forward.
- Run `openspec validate --specs` and confirm it passes, then `git add -A openspec` (the archive
  deletes the change's files and creates the archived copy) before committing.
- Commit this under the project's commit format (see its CLAUDE.md) with the ticket's own key and the `docs` type, on the ticket's branch.

Then push the ticket's branch, open a merge request into the integration branch
(`INTEGRATION_BRANCH`, via `bash <plugin-root>/scripts/push-and-open-mr.sh`), and set the Jira
ticket's status to `JIRA_STATUS_CODE_REVIEW` (`jira.sh <TICKET> transitions`, then `go <id>`) —
archive, push, MR, and Jira status all four, every time, before creating the next ticket's branch.
The charter authorises all four; don't skip or batch any of them for later.

### Epic completion check

After setting this ticket's own Jira status, list the epic's current children
(`jira.sh <EPIC-ID> children`, one `KEY<TAB>STATUS<TAB>SUMMARY` line each, found as
`JIRA_EPIC_CHILDREN` says) — not the locally-cached sequence table, which can predate a child
added/removed after discovery — and check each direct child's own status. If every direct child of
the epic is now done (its own Jira status
is `JIRA_STATUS_CODE_REVIEW` or any later status of `JIRA_STATUS_ORDER`), transition the **epic
ticket itself** to `JIRA_STATUS_CODE_REVIEW` too (same transitions-lookup + `jira.sh` pattern as any
other Jira status change). Unresolved-predecessor tickets pulled into the sequence via `Blocks`
(Step 1) are not children of the epic and don't count toward this check either way. If any direct
child is still open, do nothing — this check runs after every ticket, not just a ticket
suspected to be last, since the epic's child set can't be assumed stable without checking.

## Step 11 — Immediately after the MR is created

No stop, before creating the next ticket's branch.

### State up to date

Make sure `<STATE_DIR>/<epic-id>/INDEX.md` and the just-finished ticket's `tickets/<id>.md`
(compressed to a summary now that it's done — see `state-directory.md`) are fully up to date with
everything about it (nothing deferred to "log later").

### Run log end

**Close the run log for this ticket**: `bash <plugin-root>/scripts/run-log.sh end <TICKET-ID>`.
It writes `<STATE_DIR>/runs/<TICKET-ID>/SUMMARY.md` (tool calls per agent and per tool, subagents
launched, files read more than once, files written, failed tool calls, and the measured usage of
each session from `usage-from-transcripts.py`). Call it here and nowhere else in the loop, without
asking: this step is the standing instruction. Put the summary path in the digest. If `end`
refuses (exit 3: no such active run, or a journal with no captured event), put that in the digest
rather than silently moving on: it means the plugin hooks did not capture this ticket's work.

### Reusable scripts

Throwaway probe/fixture scripts written during a ticket (by any agent) go only under `<STATE_DIR>/<epic-id>/<ticket>-work/`, never under
`<plugin-root>/scripts/` (that directory holds only the committed, reusable wrappers). Reusable scripts are
never promoted automatically: the digest lists the candidates, the user decides.

### Test report

**Read first:** references/test-report.md. Write and render the test report of this ticket before the
digest; the digest points to it.

### Digest (single message, no stop)

Post the end-of-ticket digest of `autonomous-run.md`. No coach report and no process analysis
(nobody read them).

Then tell the user explicitly to run **`/compact`** now — not `/clear`, which would discard the
conversation instead of summarizing it. This is a user-run terminal command; there is no tool to
trigger it from inside the session. State the reminder plainly (e.g. "Ticket pushed, MR open — run
`/compact` now before we continue") so it isn't missed. For an epic, the next ticket's branch starts
right after the digest and the reminder.

### Committed close-out scripts

`bash <plugin-root>/scripts/openspec-archive-new-capability.sh <change> <capability> <purpose-file>` archives a change whose delta only adds a new capability, with its real Purpose written at once (creates the main spec, `git mv` to the archive, `openspec validate --specs`; refuses when the capability exists or the delta modifies/removes requirements). Any other change goes through `openspec archive <change> --yes` (step 10). `bash <plugin-root>/scripts/push-and-open-mr.sh <branch> <target> <title> <description-file>` pushes and opens the MR in one push.
