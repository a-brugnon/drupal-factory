---
description: Apply the security updates recommended by the auditor, one Jira ticket + one branch + one MR per update action, with re-audit and rollback.
argument-hint: "[--force <vendor/pkg>]... [--all] [--batch] [--dry-run] [--approve <vendor/pkg>]... [--full-tests] [--allow-test-timeout]"
allowed-tools: Bash, Read, Agent
---

Apply the security updates of the current project, following the latest report of `/drupal-factory:module-security-audit`.
The mechanical steps are in `${CLAUDE_PLUGIN_ROOT}/scripts/security-apply.sh` (read its header); you do the judgement calls.
Arguments: `$ARGUMENTS`. `--dry-run`: no Jira call, no GitLab call, no push: the ticket and the merge request that would be created are
written under `STATE_DIR/security-apply/dry-run/<package>/`. Never merge. One push at the very end of the batch, never in between.
No "still running" message: notify only on a failure, an awaiting-user question, and at the end.

1. **Start.** `bash ${CLAUDE_PLUGIN_ROOT}/scripts/run-log.sh start security-apply-<date>` (set `APPLY_RUN_ID` to the same id).
2. **Report and selection.** `bash ${CLAUDE_PLUGIN_ROOT}/scripts/security-apply.sh check $ARGUMENTS` (pass the `--force`, `--all`, `--approve`
   flags; add `--non-interactive` when there is no TTY, e.g. a cron job).
   - Exit 5 (no report) or 4 (the `composer.lock` hash differs from the verdict's, or the report was written by an older plugin version with French identifiers: "re-run the audit"): run `/drupal-factory:module-security-audit` first, then `check` again.
     Unattended and unable to run the auditor: refuse with that message.
   - Default selection: levels of `SECURITY_APPLY_LEVELS` (default `now,tomorrow` (the former French identifiers `maintenant`, `demain`, `semaine-prochaine`, `rien-a-faire-urgent` are accepted as aliases)). The other levels are skipped unless `--force <pkg>` or `--all`.
     A bypass needs no confirmation and is traced everywhere (dashboard `info` event, ticket, MR, journal): "applied despite the verdict X, reason: flag".
3. **Per action of the plan** (`STATE_DIR/security-apply/plan.json`):
   - `skip`: nothing. `blocked`: no ticket work beyond the follow-up (`security-apply.sh blocked <pkg> --ticket KEY --reason ...`, after creating the ticket in step 4).
     A fix blocked by a constraint is never worked around by editing `composer.json`; a local patch is never bypassed.
   - `awaiting-user`: the plan carries the exact `question` (usages of the package in custom code on a major jump, a `composer require ... -W` widening of
     the project's constraint, a collateral package added/removed/downgraded or with a major jump). Interactive: ask it, then re-run `check`
     with `--approve <pkg>`. Without a TTY or without an answer: the dashboard is in `awaiting-user` ("Waiting for you"), the action is skipped, the run goes on.
   - `apply`: a major jump without any direct usage is applied without asking, the proof (searched patterns, zero hit) is in the plan and the report.
   - Composite action: when the fix is blocked by a parent package (`blocked_by` / `unblock_with` of the report; fallback: the packages named in `blocked_by`),
     parent and vulnerable package are updated together in ONE action and ONE ticket (`composer update <parent> <pkg> --with-dependencies`, parent pinned to the
     lowest compatible version announced by `unblock_with`, and the vulnerable package on its lowest fix, with temporary `--with` constraints: the auditor's `pins`).
     The impact rule covers both packages. `unresolved_blockers` or a simulation that does not reach the fix: `blocked`, never widened silently.
   - Collateral: announced upgrades (no major jump, no patch) are applied; any difference found at run time (unannounced package, other version) = stop and rollback.
4. **Ticket** (one per action, always under the epic `SECURITY_EPIC`, parent set at creation): `security-apply.sh ticket <pkg> [--dry-run]` prints the key.
   `SECURITY_EPIC` empty (exit 6): ask the user which epic, never create an orphan ticket.
5. **Apply**: `security-apply.sh apply <pkg> --ticket KEY [--dry-run]` creates the branch named after the key (from production, or from the current branch for
   "before merge" actions), then: targeted `composer update`, patches/constraints untouched, `drush updb` + config export and diff, phpunit scoped to ONLY the custom modules
   that use the package (direct usage in their code, or a `.info.yml` dependency on the package's Drupal module; none: phpunit is NOT run, step "not run: no custom code uses the package", the smoke test and the re-audit are the proof; the whole suite only with `--full-tests` or `APPLY_PHPUNIT_CMD`; time limit `APPLY_PHPUNIT_TIMEOUT`, default 900 s: beyond it the step is "interrupted (timeout)" and the action fails with rollback, unless `--allow-test-timeout`, then a warning, never "ok"), smoke test (`LOCAL_SITE_URL`, else the runtime URL such as `ddev describe -j`; URLs and HTTP codes are logged), re-audit (the advisory must be gone), commit of `composer.json`/`composer.lock` only. Any failure, and any interruption (SIGINT/SIGTERM: "interrupted, rolled back": composer files, vendor, trial branch, test directories created by the run), rolls back and moves the
   ticket to blocked (an interruption only comments). Run it from the project root, or pass `--project <path>` before the subcommand. With `--dry-run`, `ticket --dry-run` prints a fake key (DRYRUN-n) that `apply --dry-run` reuses when `--ticket` is omitted. With `--batch`: create the branch once (first action) and pass `--no-branch` to the next ones; still one ticket per action.
6. **End.** `security-apply.sh report` writes `STATE_DIR/runs/<run>/test-report.md` (and the MR text), `run-log.sh end`. Then, unless `--dry-run`, the single
   final `security-apply.sh push <branch>`. Reply with a short digest: applied, bypassed, blocked, awaiting-user, what was not verified (skipped steps are
   listed as "not run", never "ok"), the paths of the report and of the test report. Never put a Jira or GitLab secret in a log or a report.
