# Rationalizations to reject

Each row names the excuse, the reason it fails, and where the authoritative rule lives (the rule
is stated once, in that file; this table does not restate it).

| Rationalization | Reality | Rule |
|---|---|---|
| "isolation: worktree is safer, use it for every subagent" | A worktree has no Drupal runtime, `vendor/` or database of its own. Spawn without isolation and rely on strict one-ticket-at-a-time sequencing. | SKILL.md invariants |
| "I can guess the other repo's namespace/path" | Guessing burns failed clone attempts and risks hitting the wrong project; ask once, then reuse the answer. | SKILL.md invariants |
| "The tests pass and the module is enabled, so implementation is done" | Passing tests only prove the code; `drush config:status` can still show ticket-relevant config as "Only in DB"/"Different" until exported. | `implement.md` |
| "Kernel tests all pass, so the live site works too" | `KernelTestBase` rebuilds the service container every test, so it cannot catch a stale *compiled* container on the real site referencing an old constructor signature; `drush cr` plus a live smoke check every time constructor/service wiring changed. | `implement.md` |
| "One reviewer covering both code quality and spec compliance is enough" | The two lenses catch different things (a clean diff can miss an acceptance criterion; a spec-compliant diff can be bad code). | `review.md` step 6 |
| "The code/spec reviewer already reads the docs, a third reviewer is redundant" | Neither judges whether the docs are complete enough for someone to resume the subject cold; that is a distinct lens. | `review.md` step 6 |
| "This fix is code-only, the docs can catch up on their own review pass" | A shape-changing fix makes the docs stale the moment it lands; leaving it to a later pass is how docs drift from code. | `review.md` step 8 |
| "I'll just cat/sed the whole credentials file to find the Jira token quickly" | Any command whose output includes the literal secret prints it into the visible conversation. Use it only via the runtime-sourcing script. | `credentials-and-jira.md` |
| "`grep -n '^export JIRA_'` is safe, it only shows names and line numbers" | It shows the whole matching line, value included. Use `grep -c` or an `awk` printing only `NR`. | `credentials-and-jira.md` |
| "The MR/push/Jira-status sequence is the whole on-approval job" | Archiving the ticket's own OpenSpec change (and syncing its delta spec) comes first. | `close-out.md` step 10 |
| "The implementation agent can just explore the repo itself, a separate explorer step is overhead" | The implementation agent's own broad `grep`/`find`/whole-file exploration is the largest avoidable token cost in its run; a disposable read-only explorer is cheaper. | `implement.md` step 4b |
| "It's simpler to paste the Jira description/OpenSpec artifacts into every subagent's prompt than to point it at a file" | Pasting duplicates tokens the subagent could read itself, every time. Only the propose subagent gets the raw description inline. | SKILL.md Overview |
| "A generic subagent briefed with the repo's conventions (to implement, or to review) is good enough" | Re-explaining conventions/review dimensions/report format every round is a recurring token cost with no reuse; the dedicated agents of this plugin bake it in once, so brief them with ticket-specific pointers only. | `implement.md`, `review.md` |
| "The propose subagent already checked its own plan for gaps, a separate audit is redundant" | It is structurally biased toward confirming what it wrote (same reason the code reviewer stays blind to ticket text); `drupal-plan-auditor` catches gaps before any code exists instead of 2-3 fix rounds into review. | `propose.md` step 2b |
| "Running the whole PHPUnit suite (or raw `phpunit`/`drush`) is simpler than using the wrapper" | Drupal's bootstrap chatter and full stack traces are the largest token cost in a test/Drush loop with no diagnostic value; the wrappers keep the full raw log on disk, so nothing is lost. Use `--filter` after small changes. | `implement.md` |
| "I'll just check this visually in the browser myself to be safe" | Driving a browser is among the most token-expensive verification methods and the user is present to look; any `User`-tagged check stays with the user. | `implement.md` |
| "I should call `pause`, not `end`, at the end of a ticket to be safe" | The standing decision makes step 11 the trigger for `end`; the `end` skill's own rule allows a workflow instruction naming the ticket. | `close-out.md` step 11 |
| "I already know from the sequence table this is the epic's last ticket, no need to re-check Jira" | The cached table reflects the graph as discovered at Step 1; a child can be added afterward. Always query the epic's live children (`jira.sh <EPIC-ID> children`). | `close-out.md` step 10 |
| "This fix resolved the reported bug, the diff is clean" | Consecutive fix rounds on stateful JS each fix the reported sequence while regressing one nobody re-checked; re-derive the full `stateful-client-js.md` checklist every round. | `review.md` step 8 |
| "The findings we deferred earlier are still fine to leave deferred, nothing's changed" | A deferred finding can be reversed after the MR is open; reconfirm every accepted/deferred finding in the settled state and the digest. | `review.md` step 9 |
