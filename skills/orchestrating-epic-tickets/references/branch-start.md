# Loop step 1 — Branch and ticket start

Do all of the following, in this order, before spawning the propose subagent. Jira calls go
through `bash <plugin-root>/scripts/jira.sh` (see `credentials-and-jira.md`).

0. **Preflight**: run `bash <plugin-root>/scripts/preflight.sh` and relay its STOP lines,
   waiting for the user; its warnings are informational on macOS/Linux. A session on native Windows
   must be restarted inside WSL.
1. **Branch**: create/checkout the ticket's branch, named as the project's CLAUDE.md prescribes
   (normally the ticket ID exactly), from the current HEAD (the user is already on the intended
   base, e.g. the previous ticket's branch), unless the user names another base. `git fetch` first;
   if the branch already exists, check it out and resume.
2. **Jira in progress**: set that ticket's own Jira status to `JIRA_STATUS_IN_PROGRESS` —
   `jira.sh <TICKET> transitions` to find that specific issue's own transition id (don't assume it's
   the same id as a previous ticket's — check per issue), then `jira.sh <TICKET> go <id>`.
3. **Assign the ticket to the user** right after the transition (Jira's automatic assignment on the
   in-progress transition cannot be relied on): `jira.sh <TICKET> assign` (expects HTTP 204).
4. **Add the ticket to the current sprint** (standing rule): `jira.sh <TICKET> sprint`.
   The current sprint changes often, so never reuse a remembered sprint id — the script resolves
   it on every ticket and refuses (exit 3) unless there is exactly one active sprint — relay that
   error to the user (high-risk stop) rather than picking one.
5. **Start the run log** for this ticket: `bash <plugin-root>/scripts/run-log.sh start <TICKET-ID>`,
   so the plugin hooks capture every event before any propose/explore/implement work happens on
   this ticket. Re-running it on the ticket already active just resumes it. If it refuses (exit 3)
   because another run is still active (a prior ticket not closed, or unrelated work the user has
   open), relay the message as-is (high-risk stop) and let the user decide whether to close that run —
   don't close it for them, and don't skip the run log to work around the conflict.
6. **Sync the local Drupal with the new branch** (standing rule), before the propose
   subagent: run `bash <plugin-root>/scripts/ticket-start-sync.sh`. It runs `composer install`,
   `drush updb`, the custom-module locale import, `drush cim` (after the import, which wipes the
   `language.en` overrides) and `drush cr` through `drush-run.sh`, prints each step, then **refuses to
   continue if `CONFIG_SYNC_DIR` is dirty** — relay that STOP to the user instead of starting the
   ticket (high-risk stop).
   Run it in the foreground with Bash `timeout: 600000` (it takes about 1 minute), never in the background
   followed by a `pgrep -f` wait loop (it matches itself and never ends).
   In a linked git worktree that has no Drupal runtime of its own, the script stops with a PROPOSAL:
   relay it to the user (high-risk stop).
   Skipping the sync shows up later as unexplained `config:export` drift — that drift
   is a missed sync, not a ticket side effect.
6b. **Dashboard** (`DASHBOARD` not `off`): `bash <plugin-root>/scripts/dashboard.sh start`, give the user
   the URL once, then emit the `queued` event (`dashboard.md`).
7. **Present the ticket's objective to the user** (standing rule, not a stop). With the dashboard on,
   the `queued` event of step 6b is the announcement and this step is skipped. Otherwise: as soon as the
   branch is created and the Jira description fetched, post a short summary in the conversation, then
   start the propose subagent without waiting (in the user's language, a few lines: what the ticket delivers and
   why, its scope boundaries, and the ticket key of the predecessor it builds on) — never just a silent
   start.
