---
description: Audit the Composer dependencies for security advisories (read only), one verdict per update action, static HTML report.
argument-hint: "[--no-llm] [--no-dry-run] [--refresh | --refresh-llm]"
allowed-tools: Bash, Read, Agent
---

Run the security audit of the current project (from the project root, or pass `--project <path>` to the script; launched from the plugin directory it refuses). **Strictly read only**: no tracked-file write, no commit, no Jira, no `composer.json`/`composer.lock`
change, no database, no `composer update` for real. Everything is written under `STATE_DIR/security-audit/` (and, when git does not ignore `.drupal-factory/`, the line `/.drupal-factory/` is added to the untracked `.git/info/exclude`) (default: `<project root>/.drupal-factory/state/security-audit/`, local state, never committed; give its path in your reply). Never ask the user
anything (the command must also run unattended, for example `claude -p "/drupal-factory:module-security-audit"` from a cron job):
decide from the profile and the defaults, and report what you could not do.

Arguments: `$ARGUMENTS` (`--no-llm`: script only, no targeted analysis; `--no-dry-run`: skip the `composer update --dry-run` simulations;
`--refresh`: ignore the verdict cache and the existing `llm/` files, recompute everything and requeue the targeted analysis of every eligible action, the previous state being archived (never deleted) in `STATE_DIR/security-audit/history/refresh-<date>/`;
`--refresh-llm`: invalidate only the targeted analyses (archived the same way), keep the rest). Everything the plugin produces is in English (page, reasons, tickets): the targeted-analysis agents write `reasons`, `evidence` and `why` in English. Use `--refresh` after changing the plugin rules or the agent prompts if you do not want to wait for the automatic invalidation (the cache signature already covers the grid, `RULES_VERSION` and the explorer/decider prompts), never move `cache/` or `llm/` by hand.
`SECURITY_CACHE_TTL_DAYS=0` means "no cache".
Pass `--refresh`/`--refresh-llm` to the `run` of step 1 only, never to the `merge` of step 3.

1. **Deterministic stage (no LLM).** Run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/security-audit.sh run $ARGUMENTS` and keep its exit
   code. It runs `composer audit` on the production branch (`PROD_BRANCH`, detected main/master when unset) and on the current branch
   (git objects only, working tree untouched), groups the advisories by update action, triages each action (dev/prod, module enabled,
   custom usage, local patches, major jump, blocked fix) and resolves blocked fixes (generic rule: when a parent package's constraint refuses the corrective version, it looks for the lowest compatible parent version and turns the action into one composite action, see `unblock` in the grid), applies the verdict grid (with its `ceilings`: a flaw only on the current branch is not in production, capped at "Tomorrow", never "Now"; the decider may not go above it) `${CLAUDE_PLUGIN_ROOT}/security-audit/verdict-grid.json`
   (or `SECURITY_GRID_FILE`). Exit 3 (composer or network failure) or 2 (bad setup): report the error as is and stop; never invent a result.

2. **Targeted analysis, only for what the script cannot settle.** Read `STATE_DIR/security-audit/llm-queue.json` (`bash ${CLAUDE_PLUGIN_ROOT}/scripts/security-audit.sh path`
   gives the directory). Skip this step when `items` is empty or `--no-llm` was given (the report then marks those actions "provisional").
   For each item, in parallel:
   a. **Explore** (`models.explore` of the item, default `sonnet`): launch the agent `drupal-factory:drupal-security-explorer` with a
      brief holding the action record from `report.json` (the entry whose `id` is the item's `action_id`), the branches and revisions, the item's
      `advisory_ids` (and `advisories_already_explored`: reuse the cached exploration for those, analyse only the others), and the absolute path
      of `exploration_file` (relative to the security-audit directory).
      Put the item's `trusted_roles` (profile `SECURITY_TRUSTED_ROLES`, possibly empty) in the brief, with this rule: `reachable_by` is anonymous | authenticated | trusted (the role holding the needed
      permission is in `trusted_roles`; never when the list is empty) | admin (`restrict access` or administrative permission) | none | unknown, and the explorer MUST read `user.settings` (`register`)
      and report `registration.open` (open to any visitor: `authenticated` counts as `anonymous`; config not exported: unknown). The script then caps the level by exposure (grid `exposure_ceilings`:
      authenticated or trusted "Tomorrow", admin "Next week", anonymous/unknown/unverifiable none), only when every maximal-severity advisory is `verified`, and refuses a decision above the cap.
   b. **Decide** (only when `needs.decide` is true; model `models.decide` of the item, default `fable`, the most capable one, reserved for this decision): once the explorer is done,
      launch `drupal-factory:drupal-security-decider` with the action record, the grid file, the exploration file and the absolute path of `decision_file`.
   The explorer must give a status (verified | unverifiable, with proof, and a reason if unverifiable) for every id of the item's `must_verify_ids`: no critical advisory stays "not verified".
   **Loop**: after step 3, if an item of the new `llm-queue.json` carries `refused` (incomplete or invalid file), relaunch the explorer (then the decider) for that item with the refusal text and the missing ids,
   and merge again; at most two rounds. What is still refused after that is reported as is (the report keeps the prudent grid verdict, marked provisional).
   Pass the `model` parameter explicitly when launching them. These agents only read the project and write their own JSON file.
   If an agent fails, leave its file absent: the report keeps the grid verdict, marked provisional.

3. **Merge and render.** Run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/security-audit.sh merge`. It validates the agents' files (a decision without reasons and
   proofs, or about other advisories than the current ones, is refused), signs and caches the verdicts, and rewrites `report.json` and `report.html`.

4. **Reply in a few lines**: the exit code (0 nothing at or above `SECURITY_FAIL_ON`, 10 something at "tomorrow" or more, 20 something "now"),
   the actions per level with their verdict, the actions present only on the current branch ("to fix before merge"), what was not verified
   (failed dry-runs, missing agent files, provisional verdicts), and the path of `report.html`. Do not paste the report.
