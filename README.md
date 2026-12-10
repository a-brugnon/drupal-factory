# drupal-factory

A Claude Code plugin for Drupal 11 projects. It orchestrates tickets end to end (OpenSpec proposal, implementation, three independent reviews, merge request), ships the agents that do the work, a baseline of Drupal good practices, and the helper scripts they rely on.

**It is closely tied to working with a ticketing tool such as Jira.** The orchestrators read the ticket and its links, move it through the workflow, assign it, put it in the current sprint, and base the branch, the OpenSpec change and the merge request on it. Without a ticket tool and a ticket per unit of work, the plugin has nothing to drive.

## Initialize a new project

In the project, run the command `/drupal-factory:init`. It creates the project profile and the `docs/` skeleton, fills the profile from what it finds in the project (modules, runtime, branches, ticket keys), asks you for what only you know (Jira URL, project key, workflow statuses), proposes the conventions block for the project's `CLAUDE.md`, and runs the checks. It never overwrites an existing file, commits nothing and never handles the Jira token.

The mechanical part is `scripts/init-project.sh` (idempotent): profile, docs skeleton, `.gitignore` entries for the local state and logs, root `phpunit.xml`, and `openspec/` through `openspec init --tools none` (never `--tools claude`: OpenSpec would add its own skills and commands under `.claude/`, next to the plugin's).

## Check the documentation

`bash <plugin-root>/scripts/check-docs.sh [--strict] [--only modules|endpoints|links]` checks the project's `docs/` against the conventions illustrated in `examples/docs/`:

- every custom module has its documentation file, a row in the register, the required sections, and every permission of its `*.permissions.yml` documented;
- every endpoint file has its required sections and a register row; a custom endpoint has its `.openapi.yaml`, and every OpenAPI file is a valid document with a matching endpoint file;
- no relative link in `docs/` is broken;
- `--strict` turns warnings (orphan docs, missing templates) into errors. Exit code 1 on any error.

## Run log

The orchestrators keep one journal per ticket (per epic for a batch): `scripts/run-log.sh start <ID>` when the branch starts, `scripts/run-log.sh end <ID>` after the merge request. While a run is active, the plugin hooks append one JSON line per event (tool call, prompt, subagent end, compaction) to `STATE_DIR/runs/<ID>/journal.jsonl`; `end` writes `SUMMARY.md` next to it (tool calls per agent and per tool, subagents launched, files read more than once, files written, failed tool calls, measured usage per session). The `orchestrator-optimizer` agent reads them. `run-log.sh status` shows the active run.

The journal records tool names, file paths, commands truncated to 300 characters and prompt excerpts truncated to 200, with obvious secrets (`token=`, `Authorization:`, `Bearer`…) masked; never tool outputs. It stays local, under `STATE_DIR`. When no run is active, the hooks do nothing.

## Dashboard

The orchestrators write one small event at every status or phase change instead of posting progress messages. A local live page shows them, so you see where a run stands without asking:

- `bash <plugin-root>/scripts/dashboard.sh start` (or `/drupal-factory:dashboard`) starts a read-only server on `127.0.0.1` (port `DASHBOARD_PORT`, the next free one if taken) and prints its URL. The orchestrators start it themselves at the beginning of a run and give you the URL once.
- The page lists every run (newest first), the ticket cards (status, phase, slices done, agent, time in status, link), overall progress, elapsed time, the branch and merge request, and a live journal. A red banner "Waiting for you" appears whenever the run stops for you (a high-risk stop or the Public surface validation), with the exact question.
- Events are lines of `<STATE_DIR>/runs/<id>/events.jsonl`, written by `scripts/emit-event.sh` (the timestamp is added by the script). Statuses: `queued`, `planning`, `awaiting-user`, `implementing`, `reviewing`, `committed`, `mr`, `done`, `blocked`, `failed`, `info`.
- With the dashboard on, the conversation keeps only the stops that need you and the end-of-ticket digest. Set `DASHBOARD="off"` in the profile to get the progress lines back in the chat and no events.

## Test report

At the end of a ticket (or of a batch) the orchestrator writes the test report: the checklist of what to test by hand, built from the Jira acceptance criteria, the spec scenarios, the `User`-tagged checks and the decisions taken on initiative, each check with its expected result and its source. The digest only points to it.

- Sections: before you test (branch, MR, environment steps, test data, known reds), checks per ticket, decisions to confirm, not verified, blocked or failed tickets (template: `templates/test-report.md`).
- `scripts/dashboard.sh report <id>` renders `<STATE_DIR>/runs/<id>/test-report.html`, a standalone page whose ticks are kept in your browser only. The dashboard serves it at `/report?run=<id>` and links it.
- `/drupal-factory:test-report <id>` writes or refreshes the report of a run on demand.

## Security audit

`/drupal-factory:module-security-audit` (or `bash <plugin-root>/scripts/security-audit.sh run`) audits the Composer dependencies and answers one question per update: how soon? It is **strictly read only** (no write in git, Jira, `composer.json`/`composer.lock` or the database, no real `composer update`) and needs no interaction, so it can run from a cron job (`claude -p "/drupal-factory:module-security-audit"`, or `security-audit.sh run` alone for the script stage). Everything is written under `STATE_DIR/security-audit/`, by default `<project root>/.drupal-factory/state/security-audit/` (no profile needed; local state, never committed: the report warns when git does not ignore it, add it to `.gitignore` or `.git/info/exclude`).

- **Two branches**: the production branch (`PROD_BRANCH`, detected main/master; `origin/<branch>` preferred) and the current branch. They are read with `git show` / `git grep` on their commits (working tree untouched; uncommitted changes to `composer.json`/`composer.lock` are reported as a warning). Each action says whether it touches production, the current branch or both; a flaw present only on the current branch is flagged "à corriger avant merge".
- **One line per action**: the advisories of `composer audit --locked --format=json` are grouped by package, so `drupal/webform` with 23 advisories is one `composer update drupal/webform` to the corrective version. The severity of the line is that of the worst advisory. Composer's `severity` is often null for Drupal: it is then read from the title ("Critical", "Moderately critical", "Less critical").
- **Stage 1, deterministic (script, no LLM)**: `require` or `require-dev` (dev packages are shown with a "dev" badge, with the reason: the deployment build files, `iac/` `ci/` etc., are searched for `composer install` without `--no-dev`; CI test jobs are listed but do not decide); Drupal module enabled or not (`core.extension` of the exported config); usage in custom code and config; local patches (`extra.patches`, `patches/`, also on packages the fix drags along); major jump; fix blocked by a constraint of another package (read from the lock, plus a `composer update <pkg> --dry-run` run on a throwaway copy, never in the project); dependency chain (what `composer why` would say, read from the lock so that it works per branch without `vendor/`).
- **Blocked fix is not a dead end (generic rule, written in `security-audit/verdict-grid.json`, section `unblock`; no package name is hard-coded)**: when the fix of a vulnerable package is refused by the constraint of one or more installed parent packages, the auditor looks, for each blocking parent, for the lowest published version (`composer show -a`, network: packagist and packages.drupal.org, run in a throwaway copy) that (1) allows the fix and (2) stays compatible with the installed core, the declared PHP platform and the constraints on the other installed packages. If it finds one for every blocking parent, the action becomes **composite**: one record (one ticket) with `packages` (all packages to update together), `blocked_by`, `unblock_with` (list, with versions and constraints such as `^1.5`, whether `composer.json` already allows them), a composite `command` (`composer update parent vendor/pkg --with-dependencies`, or a `composer require` first when `composer.json` must be widened), a `composer update --dry-run` of the whole set, and the cumulated risk (major jump of each, direct usage in custom code, local patches). The severity of the action stays that of the advisories of the vulnerable package: the parents' risk never raises the criticality, it is written in the reasons. If a blocking parent has no compatible version, the action is `blocked` with the faulty constraint (`unresolved_blockers`); a lookup failure is reported, never invented. A new parent version may itself be refused by its own parents: the search recurses up to `unblock.max_depth` (default 3, `SECURITY_UNBLOCK_DEPTH`), with cycle detection. The page shows the linked packages on the action's line.
- **No critical advisory stays "not verified"**: for every critical advisory, and every RCE, SSTI, deserialization, SQL injection, path traversal or access bypass (`llm.must_verify` of the grid), the explorer must read the routes, the permissions of the anonymous and authenticated roles in the exported config, the exported webforms, the upload widgets, and give a status `verified` (with `reachable_by` and proof) or `unverifiable` (with the reason: missing data, for example a production configuration that is not exported). The script refuses a decision while one of these advisories has no status, and a decision cannot go below "Demain" while one is unverifiable. The command relaunches the explorer on what was refused (two rounds at most). The statuses and proofs appear in a table in the page.
- **Stage 2, targeted analysis, only for critical or ambiguous actions** (the grid decides which, `llm` section): the exposure that code reading alone can tell (is the route reachable by an anonymous visitor? sensitive data?). `drupal-security-explorer` (Sonnet) explores the code and writes a JSON file; `drupal-security-decider` (Fable, the most capable model) takes the final decision from the grid, the triage and that file. Nothing the script can settle goes to a model. **Cost**: at most one explorer and one decider per critical or ambiguous action (the script-only run costs no tokens); a reused cache costs nothing; the explorer only analyses the advisories not already explored. Choose the models in the grid (`llm.models`); `--no-llm` skips the stage and marks those actions "provisoire" (the grid level is shown, by caution).
- **Verdict per action**, four levels, labels "Maintenant", "Demain", "Semaine prochaine", "Rien d'urgent". The delays are informative, not deadlines: "Demain" is important but not to patch the same evening (Drupal fixes ship in the evening, French time). The grid crossing severity, exposure, known exploit and the risk of the fix is **a file you can edit**: `security-audit/verdict-grid.json` (copy it and point `SECURITY_GRID_FILE` to your copy). Every verdict carries readable reasons and its proofs (files read, commands, values); the script refuses a targeted decision without them.
- **Ceiling for flaws not in production** (rule `ceilings` of the grid, generic and editable): a flaw present only on the current branch (absent from the production branch, two branches compared) is not in production, so its verdict is **never "Maintenant"**: it is capped at "Demain" ("pas en production, à corriger avant le merge"). It is a cap, not a floor: a minor flaw stays low. The cap applies after every raise (known exploit, code execution...) and to the decision of the targeted analysis: the script refuses a decision above it. Present on both branches, only on production, or with a single branch analysed (current = production): no effect. The applicator treats these "avant merge" actions like any other and commits on the current branch.
- **Ceiling by exposure** (rule `exposure_ceilings` of the grid, generic and editable: reachability classes only, no role or package name): the real reachability found by the targeted analysis caps the criticality like the "not in production" ceiling. `reachable_by` = `anonymous`: no ceiling; `authenticated` (an account without a trusted role): "Demain"; `trusted` (a role of `SECURITY_TRUSTED_ROLES`, "requires a trusted account"): "Demain"; `admin` (administrative permission, an administrator can already do everything): "Semaine prochaine"; `unknown`, `unverifiable` or `none`: no ceiling (prudence unchanged). It only plays when the reachability is `verified` with a proof for EVERY advisory of the maximal severity of the action (the most exposed wins: one advisory reachable by an anonymous visitor cancels the cap), after every raise, cumulated with the "not in production" ceiling (the lowest wins). The explorer must read `user.settings` (`registration.open`): if any visitor can create an account, `authenticated` counts as `anonymous` (no ceiling, proof cited); config not exported: unknown, no ceiling. With `SECURITY_TRUSTED_ROLES` empty, `trusted` is never produced (the script refuses such a file). A decision above the ceiling is refused; the level before the cap stays visible (`verdict.uncapped_level`, `grid.uncapped_level`) and the reason is in the verdict and on the page.
- **Incremental cache and signed verdict**: `cache/advisories/<id>.json` (first seen, exploration) and `cache/actions/<pkg>.json` (verdict), each signed with the `composer.lock` hash of each branch, the grid hash, the **rules signature** (`RULES_VERSION` of `scripts/security_audit.py` + hash of `agents/drupal-security-explorer.md` and `agents/drupal-security-decider.md`, whose prompts change the verdict), the advisory set and the date. A verdict (and an already consumed `llm/` file, which has no signature of its own) is stale, archived in `history/stale-<date>/` and the action goes back to `llm-queue.json`, when a lock, the grid, the plugin rules or the advisory set changed, when the signature does not match (tampered file: refused), or after `SECURITY_CACHE_TTL_DAYS` (default 7; **`0` = no cache**). The report says why (for example "règles du plugin changées").
- **Forcing a recompute**: `security-audit.sh run --refresh` (or `/drupal-factory:module-security-audit --refresh`) ignores the verdict cache and the existing `llm/` files, recomputes everything and requeues the targeted analysis of every eligible action; nothing is deleted: the previous `cache/`, `llm/`, `report.json` and `llm-queue.json` go to `<state>/security-audit/history/refresh-<date>/`. `--refresh-llm` only invalidates the targeted analyses (`llm/`, cached decisions and explorations; `first_seen` is kept). Both are refused by `merge` (it would archive the files the analyses just wrote). **For maintainers: increment `RULES_VERSION` in `scripts/security_audit.py` whenever you change the verdict logic** (triage, ceilings, raises, validation of the analyses); editing the two agent prompts or the grid is detected by hash.
- **Collateral and pinned versions**: the simulations (`composer update --dry-run` on a temporary copy) run on the LOWEST corrective version (`--with <pkg>:~<target>`, composer.json untouched): without it composer takes the latest version the constraints allow (jwt-library 4.2.10 became 4.3.1, which also adds `web-token/jwt-rsa15` and `jwt-unsecured`). The lock-file operations of the simulation are read, so each action carries `pins` (the validated pinned versions; `pin_failed` when the pinned resolution failed and the unpinned one is announced instead) and `collateral`: the packages **added, removed, downgraded or upgraded** besides the action's own, `{package, type: installed|upgraded|downgraded|removed, from, to, jump, major}`. They appear in the page (folded box, open when something is added, removed or jumps a major version) and in the fix risk (the grid: `collateral_added` = medium, `collateral_major` = high).
- **Output**: `report.json` (schema version 1; one record per action, `id` `update:<vendor/pkg>`, with `command`, `target`, per-branch versions, advisories, `triage`, `verdict`; meant to be consumed by the future applicator), `report.html` (one static page, no server, no script, no external resource, a Content-Security-Policy forbids them; reading order: a "to do first" banner with the command, counters by level and severity, an overview table of all actions, then one card per action with a plain-language verdict, 3-6 short points and, for composite actions, a "update together" box; advisories grouped by severity, proofs and the full analysis are folded; level and severity always carry a symbol and a word; light/dark, print, mobile cards for the overview table), `llm-queue.json`, `history/`. Events go to the dashboard (`security-audit` run) through `emit-event.sh` unless `DASHBOARD="off"`.
- **Exit code**: 0 nothing at or above `SECURITY_FAIL_ON` (default "demain"); 10 something at or above, nothing "maintenant"; 20 something "maintenant"; 2 bad setup; 3 the audit failed (composer or network failure: reported, never invented).
- **Profile**: `PROD_BRANCH`, `SECURITY_EPIC` (declared for the applicator, never used by the auditor), `SECURITY_IGNORE_PACKAGES` (reason mandatory; listed apart), `SECURITY_WATCH_PACKAGES`, `SECURITY_KNOWN_EXPLOITED`, `SECURITY_TRUSTED_ROLES`, `SECURITY_FAIL_ON` and the optional paths, documented in `templates/drupal-factory.env`. The profile is optional for this command (detection and defaults apply).
- **Tests**: `bash tests/security-audit.test.sh` (stdlib unittest, fixtures of `composer audit` JSON in `tests/fixtures/security-audit/`).

## Security apply

`/drupal-factory:module-security-apply` applies the security updates the auditor recommends. It reads the latest `STATE_DIR/security-audit/report.json` and refuses to act on a stale one: when the `composer.lock` hash differs from the verdict's (or there is no report) it asks to run the auditor first (exit 4 or 5; unattended it refuses with that message). Scripts: `security-apply.sh` (mechanical steps) and `security_apply.py` (selection, impact rule, ticket text; it reuses the auditor's `security_audit.py` and the plugin's `jira.sh`, `drush-run.sh`, `phpunit-run.sh`, `emit-event.sh`, `run-log.sh`, `push-and-open-mr.sh`). It writes only under `STATE_DIR/security-apply/` and `STATE_DIR/runs/<run>/`.

- **Selection**: by default only the levels of `SECURITY_APPLY_LEVELS` (`maintenant,demain`). `--force <vendor/pkg>` (repeatable) or `--all` also applies the other actions, with no extra confirmation; every bypass is traced (dashboard `info` event with the real time, the Jira ticket, the MR and commit text, `STATE_DIR/security-apply/journal.jsonl`): "appliqué malgré le verdict X, raison : flag". A bypass never crosses a hard stop (local patch, no fix version, blocked fix without an unblocking parent).
- **One action = one ticket + one branch + one MR** (`--batch`: one branch and MR, still one ticket per action). The ticket is created under `SECURITY_EPIC` with the parent set at creation (`SECURITY_EPIC` empty: exit 6, the command asks the user), titled "Mise à jour sécurité : <pkg> <old> → <new>", with advisories, verdict, reasons and proofs. The branch and commit message follow `COMMIT_MESSAGE_FORMAT` and the project's `CLAUDE.md` (key of the ticket). The branch starts from production, or from the current branch for "avant merge" actions.
- **Per action**: targeted `composer update <pkg>` (never a global update; `--with-dependencies` only when the auditor saw mandatory collateral updates, and the reason is logged), pinned on the lowest versions the auditor announces (`pins`, a temporary `--with`; when the auditor's pinned simulation failed, its unpinned simulation is what is announced and applied); a change of `composer.json` or of `patches/` fails it; `drush updb`, `drush cex` and config diff (an unexpected diff is reported and discarded, never committed); phpunit scoped to the custom modules that use the package; smoke test (home page and `SECURITY_SMOKE_PATHS`); re-audit (the advisory must be gone from `composer audit`); commit of `composer.json` and `composer.lock` only. A failure restores both files (and `composer install`), marks the ticket blocked with the reason and the dashboard `blocked`. A skipped step is reported "non-exécuté", never "ok".
- **Composite action**: when the fix is blocked by a parent package (the auditor's `blocked_by`, `unblock_with` and composite `command`; fallback: the parent named in `blocked_by`), the parent and the vulnerable package are updated together by one action and one ticket (`composer update <parent> <pkg> --with-dependencies`, the parent pinned to the lowest compatible version through a temporary `--with` constraint when the auditor gives one; `composer.json` stays untouched). A blocked fix with no unblocking parent (or `unresolved_blockers`, or a simulation of the whole that does not reach the fix) stays `blocked` (follow-up ticket). The applicator consumes the auditor's schema (`packages`, `composite`, `blocked_by`, `unblock_with` with versions, `validated_by_dry_run` and `branches`, `unresolved_blockers`, `pins`, `collateral`, `command`) and keeps a tolerant fallback (names or `{package, version|constraint}`). Pinning rule: the lowest compatible version announced by `unblock_with` (smtp 1.5.0, not the 1.6.0 a plain update would pick); if it fails, the action is reported and rolled back, the constraint is never widened silently.
- **Constraint widening**: when the auditor's command starts with `composer require <pkg>:<constraint> -W` (the project's own constraint in `composer.json` must be widened), that is an impact: `awaiting-user`, applied only with `--approve <pkg>` (then `composer require --no-update` for those entries only, and the pinned update; any other change of `composer.json` fails the action).
- **Collateral**: announced upgrades without major jump or patch are applied. A package added, removed or downgraded, or a major jump, asks for agreement (`awaiting-user`, `--approve`). A local patch on a collateral package is a stop. A difference found at run time (a package the auditor did not announce, an announced one resolved to another version or with another effect, the package under the audited target) stops the action and rolls it back.
- **Tests run** (only `composer.lock` changes): by default the custom modules whose code uses the package (or its parent); when none does, the **whole** custom suite (`scripts/phpunit-all-custom.sh` without argument; never `--changed`, which maps a lock change to no module). `APPLY_PHPUNIT_CMD` replaces this scope; the scope chosen and why are a step of the result.
- **Major jump**: the user is asked only if there is an impact: direct usages of the package (or of its parent) in custom services, classes, hooks, plugins, config or theme, or a local patch. Without usage the action is applied and the proof (patterns searched, zero hit) goes in the plan and the report. With an impact: dashboard `awaiting-user` ("Waiting for you") with the exact question, resumed with `--approve <pkg>`. Without a TTY (future cron) the action is marked `awaiting-user` and skipped.
- **Run**: `run-log.sh start/end`, `emit-event.sh` at each status change, one final push per batch (`security-apply.sh push`, never with `--dry-run`), no merge, a digest and a test report (`templates/test-report.md` layout) at the end. `--dry-run`: no Jira or GitLab call, the ticket payload and the MR text are written under `STATE_DIR/security-apply/dry-run/<pkg>/`.
- **Security model**: it may change `composer.lock` only (`composer.json` only for an approved constraint widening), create a branch named after the ticket, commit those two files, create Jira tickets and comments under `SECURITY_EPIC`, and push the branch once at the end of the batch. It never touches `patches/`, `extra.patches`, constraints, custom code, config (an unexpected config diff is discarded), the production branch, other tickets or merge requests; it never merges, force-pushes or runs a global `composer update`. Secrets are read by `jira.sh` from `JIRA_CREDENTIALS_FILE` and never written to logs or reports. The working tree must have no uncommitted `composer.json`/`composer.lock` change.
- **Environment knobs** for hosts that differ from the project runtime: `APPLY_COMPOSER_FLAGS` (e.g. `--ignore-platform-reqs --no-scripts --no-install`), `APPLY_SKIP_DRUSH`, `APPLY_SKIP_PHPUNIT`, `APPLY_SKIP_SMOKE`, `APPLY_PHPUNIT_CMD` (replaces the default test scope).
- **Tests**: `bash tests/security-apply.test.sh` (selection, levels, bypass, impact, composite, ticket payload, freshness, CLI exit codes, on fixtures); `bash tests/security-audit.test.sh` still applies.

## How to adopt it

Start small. Use the epic orchestrator (`orchestrating-epic-tickets`) first: it takes one ticket at a time through the whole path and accompanies you along it, so you can check that your project is being guided properly (proposal, audit, implementation, reviews, merge request, digest). Once that is stable, move to the batch orchestrator (`orchestrating-ticket-batch`) to chain tickets easily.


## Install

    /plugin marketplace add a-brugnon/drupal-factory   # or the full git URL, or a local path
    /plugin install drupal-factory@drupal-factory

Local test without installing: `claude --plugin-dir <path-to-drupal-factory>`

## What lives where

In the plugin:

- `skills/`: `orchestrating-epic-tickets` (one ticket at a time, from proposal to MR, one autonomous run) and `orchestrating-ticket-batch` (a batch of tickets planned in parallel and built in waves on one branch, one MR).
- `agents/`: `drupal-developer`, `drupal-code-reviewer`, `drupal-spec-compliance-reviewer`, `drupal-documentation-reviewer`, `drupal-plan-auditor`, `drupal-backoffice-contributor`, `drupal-backoffice-designer`, `orchestrator-optimizer`, `drupal-security-explorer`, `drupal-security-decider`.
- `good-practices/`: baseline Drupal coding conventions (index in `good-practices/README.md`).
- `commands/`: `/drupal-factory:init` (project initializer), `/drupal-factory:dashboard` (start, stop, status), `/drupal-factory:test-report <id>`, `/drupal-factory:module-security-audit` (read-only security audit of the Composer dependencies), `/drupal-factory:module-security-apply` (applies the audited updates: ticket, branch, tests, re-audit, rollback).
- `scripts/`: Jira client, Drush and PHPUnit runners, preflight, ticket-start sync, MR opener, test-scope helpers, run log, `init-project.sh` and `check-docs.sh`; the dashboard (`dashboard.sh`, `emit-event.sh`, `dashboard.py`, pages in `dashboard/`); the security auditor (`security-audit.sh`, `security_audit.py`, `security_audit_report.py`) and applicator (`security-apply.sh`, `security_apply.py`).
- `security-audit/verdict-grid.json`: the editable verdict grid of the security audit. `tests/`: the auditor's and the applicator's tests.
- `hooks/hooks.json`: the run log hooks.
- `templates/drupal-factory.env`: the project profile template; `templates/docs/`: blank module and endpoint documentation templates; `templates/CLAUDE.snippet.md`: the conventions block for the project's `CLAUDE.md`.
- `examples/test-report.md`: a filled test report.
- `examples/docs/`: a complete documentation example (one module, one endpoint) with a validation checklist, to compare a project's `docs/` against.

In each project (never in the plugin):

- `CLAUDE.md`: it defines the commit message format and the branch naming that the plugin follows.
- `docs/` (ADRs, module and endpoint documentation, project-specific good practices) and `openspec/`.
- The project profile `.drupal-factory/profile.env` (committed).
- The orchestrator state (`STATE_DIR`, default `.drupal-factory/state/`, local, never committed), including the run logs under `STATE_DIR/runs/`, and the script logs, test PHP settings and run marker under `.drupal-factory/local/` (never committed).
- A root `phpunit.xml` (created by `init-project.sh` from core's `phpunit.xml.dist`).

Nothing of the plugin lives under `.claude/`: Claude Code treats that directory as sensitive and refuses agent edits there, so the profile and the state would become read-only for the orchestrators. A profile found at the old place `.claude/drupal-factory.env` still works with a warning; `init-project.sh` moves it.
- Secrets, notably the Jira credentials file.

## Project profile

`init-project.sh` copies `${CLAUDE_PLUGIN_ROOT}/templates/drupal-factory.env` to `.drupal-factory/profile.env` at the repository root; edit it. It is a shell-sourceable file (`KEY=value`); never put a secret in it. `init-project.sh` also writes `.drupal-factory/.gitattributes`, which keeps it in LF line endings (not the root `.gitattributes`, which Drupal's composer scaffold rewrites): with `core.autocrlf=true` (common on Windows and WSL), git would otherwise check it out with CRLF after a branch switch (the scripts drop the carriage returns anyway). Every script and skill reads the project's facts from it.

| Variable | Meaning |
|---|---|
| `PROJECT_NAME` | Human-readable project name. |
| `CUSTOM_MODULE_PREFIX` | Prefix of the project's custom modules, used to scope tests. |
| `TICKET_KEY_REGEX` | Regex of a ticket key (for example `[A-Z][A-Z0-9]+-[0-9]+`). |
| `JIRA_BASE_URL` | Jira Cloud base URL. |
| `JIRA_PROJECT_KEY` | Project key used to find the scrum board (current sprint). |
| `JIRA_CREDENTIALS_FILE` | File exporting the Jira credentials, outside the repository. |
| `JIRA_EPIC_CHILDREN` | How an epic's children are found: `parent` (default: the issues whose parent is the epic) or `link:<link type name>` (for example `link:Contain`: the issues the epic links to with that type). |
| `JIRA_STATUS_ORDER` | Workflow statuses in order, `\|`-separated; `jira.sh to` walks them one transition at a time. |
| `JIRA_STATUS_IN_PROGRESS`, `JIRA_STATUS_CODE_REVIEW` | Status names the orchestrator moves tickets to. |
| `MAIN_BRANCH` | Main branch. |
| `INTEGRATION_BRANCH` | Target of the merge requests the orchestrator opens. |
| `RUNTIME_EXEC` | Command prefix that runs a command in the Drupal runtime (`ddev exec` by default; empty when PHP runs on the host). |
| `DRUSH_BIN` | Drush binary, as seen from the runtime. |
| `RUNTIME_ROOT` | Repository root as seen from inside the runtime (ignored when `RUNTIME_EXEC` is empty). |
| `LOCAL_SITE_URL`, `LOGIN_PATH` | Local site URL and login path, probed by preflight and used by the browser review loop. |
| `FORM_REVIEW_AGENT`, `FORM_DESIGN_AGENT` | Agents of the batch's back-office form review loop: a developer improves an edit page, a novice contributor judges it in the browser, a designer turns each report into the next developer brief (max 5 rounds). Defaults are the plugin's agents; empty `FORM_REVIEW_AGENT` skips the loop, empty `FORM_DESIGN_AGENT` skips the design step. |
| `CUSTOM_MODULES_DIR` | Directory of the custom modules. |
| `CONFIG_SYNC_DIR` | Configuration sync directory. |
| `RECIPES_DIR` | Recipes directory (skipped when absent). |
| `RECIPE_APPLY_BIN` | Command (inside the runtime) that applies a recipe. |
| `SIMPLETEST_DB_DEFAULT`, `SIMPLETEST_BASE_URL_DEFAULT` | Test database and base URL used by `phpunit-run.sh` when not exported. Default: a SQLite file inside the runtime, which needs no extra service; for heavy parallel runs, a dedicated MySQL service of the runtime. Never the site's own database. |
| `FIXTURE_CACHE_ENV_VAR` | Optional name of the environment variable the project's Kernel test bases read to locate a fixture cache; empty disables it. |
| `DOCS_DIR`, `DOCS_MODULES_DIR`, `DOCS_ENDPOINTS_DIR`, `DOCS_ADR_DIR` | Project documentation locations. |
| `GOOD_PRACTICES_DIR` | Project-specific good practices, complementing the plugin's baseline. |
| `STATE_DIR` | Orchestrator state directory (default `.drupal-factory/state`, local, never committed; never under `.claude/`). |
| `KNOWLEDGE_BASE_DIR` | Optional knowledge base of precedents read by the orchestrators (default `.drupal-factory/knowledge`). |
| `DASHBOARD`, `DASHBOARD_PORT` | `on` (default) or `off`; start port of the live dashboard (default `4777`). With `off` no event is written and progress goes back to the chat. |
| `PUBLIC_SURFACE_VALIDATION` | `on` (default) or `off`. `orchestrating-epic-tickets` only (the batch orchestrator never uses it). `on`: the plan lists the names and signatures it introduces (Public surface) and the run stops once, before implementation, for you to validate them. `off`: the plan is self-approved and the run has no such stop. A user message can override it for one run. |

### Jira credentials

The file named by `JIRA_CREDENTIALS_FILE` is sourced by `jira.sh`. Keep it outside the repository and make it readable by you only (`chmod 600`):

    export JIRA_EMAIL="you@example.com"
    export JIRA_API_TOKEN="<api token>"

## Prerequisites

- A Drupal runtime reachable through `RUNTIME_EXEC` (DDEV, or any wrapper; empty for a host PHP).
- The test tools in the project, with `drupal/core-dev` on the same minor version as `drupal/core` (otherwise Composer can pick an older core-dev and the wrong PHPUnit, and no test runs): for Drupal 11.4, `composer require --dev "drupal/core-dev:11.4.*" -W` first (the pinned version keeps `-W` from downgrading it; without `-W` it fails on a fresh project), then `composer require --dev brianium/paratest` without `-W` (paratest runs the parallel and whole-suite test runs). In the other order, paratest brings a PHPUnit that core-dev then refuses. And a root `phpunit.xml` (`init-project.sh` creates it).
- The OpenSpec CLI (`npm install -g @fission-ai/openspec`) and the project's `openspec/` directory (`init-project.sh` creates it).
- `git`, `jq`, `curl`, `python3`.
- **GitLab** as the git server: the merge request is opened by the push itself (GitLab push options, `scripts/push-and-open-mr.sh`). Another server refuses the push options; open the merge request by hand there.
- **Jira** (Cloud REST API v3 and Agile API) as the ticket tool.

`preflight.sh` checks the runtime, the site URL, the test tools and their versions (core-dev against core), `jq`, `curl`, `python3`, the OpenSpec CLI and `openspec/`, and the Jira credentials against Jira itself; it prints a WARN line for each missing piece.

Supported platforms: Linux, macOS and WSL (start Claude Code inside WSL; preflight stops on native Windows).

## Versioning

The project profile is the plugin's interface. Adding a required variable is a breaking change: bump the minor version and note it in the release notes.

## License

MIT. See [LICENSE](LICENSE).
