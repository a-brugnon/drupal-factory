---
name: orchestrating-epic-tickets
description: Use when a Jira ticket (or an epic / complex-evolution ticket and its child tickets) must be implemented one ticket at a time, each going through an OpenSpec proposal, implementation, three reviews and an MR, in one autonomous run with no question and a single end-of-ticket digest, and one optional validation stop for the plan's public surface (on by default).
---

# Orchestrating epic tickets

> **Plugin root:** `${CLAUDE_PLUGIN_ROOT}`. In this skill's `references/` files, `<plugin-root>` means this exact path. Spawn the plugin's agents with `subagent_type: "drupal-factory:<agent-name>"` (for example `drupal-factory:drupal-developer`).

## Overview

A Jira ticket, or an epic (the epic / complex-evolution issue type of the project, whose children
`jira.sh <EPIC-ID> children` lists as `JIRA_EPIC_CHILDREN` says) ticket by ticket, never in parallel, runs **autonomously**
(`references/autonomous-run.md`, decided by the project owner when adopting this workflow):
the user's message naming the ticket is the charter. Each ticket goes through: branch → OpenSpec
proposal (self-approved, audited) → implementation → reviews and fixes → archive, push, MR → digest.
No approval stop and no question round, except the one Public surface validation before implementation
(`PUBLIC_SURFACE_VALIDATION`, on by default, see `references/propose.md`). You are the
orchestrator; each ticket gets its own disposable `drupal-developer` subagent (the
`drupal-developer` agent of this plugin) for implementation/fix work — never a fork that carries
cross-ticket context forward.

**Hard gate, stated once for the whole skill:** every step below that names a reference starts
with `**Read first:** references/<file>.md`. That read is mandatory: do not act on that step from
memory or from the one-line summary here, which only gives the skeleton. The detailed rules live
in the reference, not in this file.

The project profile `.drupal-factory/profile.env` supplies every project-owned fact (branches, Jira
statuses, runtime, directories); this skill refers to its values by variable name.

Every subagent this skill spawns is briefed with **file paths to read**, not pasted-in content —
the ticket's own `tickets/<id>.md`, its OpenSpec artifacts (`proposal.md`/`design.md`/`tasks.md`/
spec delta), and `repo-map.md`/the step 4b reference list all already exist as real files by the
time a subagent is spawned. Point the subagent at them and let it read them itself; only the
propose subagent (step 2) ever receives a ticket's raw Jira description inline, because no file
holding it exists yet at that point — and even then, its first action is to write that description
verbatim into `tickets/<id>.md` so every later subagent for this ticket can be pointed at the file
instead.

## When to use

- The user asks to do a Jira ticket.
- The user asks to start work on a Jira epic/complex-evolution ticket that has sub-tickets, or to
  "chain"/"sequence" a set of dependent tickets (the ticket loop below runs for each, in order).

## Invariants (hold at every step)

- **One ticket in flight at a time**, never in parallel, even for two independent predecessors.
- **No worktree isolation**: never `isolation: "worktree"` on any subagent against this repo
  (a worktree has no Drupal runtime, `vendor/` or database of its own). Strict sequencing instead.
- **No guessed repo paths**: don't guess an external GitLab group/repo path — ask once, reuse the
  answer.
- **No approval stop, no question**, with one exception: when `PUBLIC_SURFACE_VALIDATION` is `on` (the
  default; the user can switch it off for a run in the message that starts it), the run halts once per
  ticket, after the plan audit and before implementation, for the user to validate the Public surface
  (`references/propose.md`). The ticket request is the charter; every other decision is taken on
  initiative and listed in the digest. The only other halts are the high-risk stops of
  `references/autonomous-run.md`. Approval is always an actual user reply (a tool succeeding or a
  notification is never one). Nothing is implemented before the plan is written and audited.
  Reviewers only report findings; the fix policy of `autonomous-run.md` decides which are fixed.
- **Questions to the user**: none, except at a high-risk stop; then never `AskUserQuestion`, plain
  text (`references/asking-questions.md`).
- **Credentials**: never put a literal Jira/GitLab token in a Bash command or a written file,
  never print it (`references/credentials-and-jira.md`).
- **Checks tagged `User`** in `tasks.md` stay with the user: never drive a browser yourself, never
  wait for them; they go in the digest.
- **Back-office checks that need existing content come with a test dataset**: a ticket whose
  `User`-tagged back-office check needs pre-existing content or terms gets a Claude-owned test-data
  slice (local script, data relevant to what the ticket puts in place, proposed by the orchestrator
  in the plan, table of expected results) planned at propose time; a check where the user creates or
  configures something themselves gets none (`references/propose.md`). Whenever test data is
  mentioned to the user, it comes first in the message.
- **State stays current**: update `INDEX.md` and the active `tickets/<id>.md` after every
  state-changing event (`references/state-directory.md`). State files are written in English.
- **Dedicated agents only**: `drupal-developer`, `drupal-code-reviewer`,
  `drupal-spec-compliance-reviewer`, `drupal-documentation-reviewer`, `drupal-plan-auditor` for their steps, briefed with ticket-specific pointers only.
- **Wrappers only**: `${CLAUDE_PLUGIN_ROOT}/scripts/phpunit-run.sh` / `drush-run.sh`, `--filter`-scoped; never the whole suite.
- **Waiting is never a polling loop**: run `${CLAUDE_PLUGIN_ROOT}/scripts/ticket-start-sync.sh` (about 1 min) and the wrappers in the
  foreground with Bash `timeout: 600000`; a longer command goes `run_in_background: true` and you wait for its
  completion notification. Never `pgrep -f <script>` / `sleep` loops: `pgrep -f` matches the waiting shell's own
  command line, so the loop never ends.
- The run log (`${CLAUDE_PLUGIN_ROOT}/scripts/run-log.sh`) is started at step 1 and ended only at step 11.
- **Progress goes to the dashboard, not to the chat** (`DASHBOARD`, on by default): write an event at every
  status or phase change (`references/dashboard.md`); the conversation keeps only the stops that need the
  user, the digest and answers.
- The digest (step 11) is the only report; the `/compact` reminder follows it, the next ticket of an
  epic starts right after the digest.

## Step 1 — Discover the real ticket graph

List the epic's children with `jira.sh <EPIC-ID> children`. For each child, query its own `issuelinks` for
`Blocks` (predecessor) relationships pointing at tickets *outside* the epic. For every candidate
predecessor, check both:
- its Jira status, **and**
- `openspec/changes/archive/` for a change already matching that ticket ID (the change name is the
  ticket key in lower case, e.g. `*-dft-12`).

Jira status lags reality: a predecessor can still read an early status (the start of `JIRA_STATUS_ORDER`) in Jira while its OpenSpec change is
fully archived and merged. Trust the repo over the Jira status field. Only a predecessor that is
neither Jira-done nor already archived in OpenSpec counts as "unresolved" and gets inserted into
the sequence.

## Step 2 — Compute the order

Topologically sort so every `Blocks` edge is respected. Insert each unresolved predecessor
immediately before the first epic-child ticket it blocks — minimizes context-switching and
matches the branch-chaining rule below. Present the resulting table (ticket → role →
branches-from) to the user before touching anything.

## Step 2b — Resumable state directory

**Read first:** references/state-directory.md (mandatory: do not act on this step from memory.)

Before the loop, create `<STATE_DIR>/<epic-id>/` (the `STATE_DIR` of the profile, local-only, never
committed): `INDEX.md` (the only file always read to resume, with one status column per
sub-stage Dev/Code review/Spec review/Doc review), `standing-rules.md`, `usage/<id>.md`,
`repo-map.md`, `tickets/<id>.md`.

## Jira/GitLab credentials

**Read first:** references/credentials-and-jira.md (mandatory: do not act on this step from memory.)

Any Jira/GitLab call: Jira goes through `bash ${CLAUDE_PLUGIN_ROOT}/scripts/jira.sh <TICKET> get|transitions|to <status>|go <id>|assign|sprint`;
anything else uses the runtime-extraction script pattern. The token is never displayed or written.

## Step 3 — Per-ticket loop

For **each** ticket in the order, in strict sequence. The "step N" numbers below are the ones the
agents and references cite.

1. **Branch and ticket start**
   **Read first:** references/branch-start.md (mandatory: do not act on this step from memory.)
   `${CLAUDE_PLUGIN_ROOT}/scripts/preflight.sh` first (relay its STOP lines and wait; warnings only on
   macOS/Linux) → branch named as the project's CLAUDE.md prescribes (the ticket ID, from the current
   HEAD unless the user names a base) → Jira status `JIRA_STATUS_IN_PROGRESS` → assign to the user →
   current sprint → `run-log.sh start <TICKET>` → local Drupal sync
   (`ticket-start-sync.sh`, relay its STOP on a dirty `CONFIG_SYNC_DIR`) → post the ticket's
   `queued` dashboard event (the ticket's title and branch; when `DASHBOARD` is `off`, post its objective
   in a few lines instead) and carry on.
2. **Propose**
   **Read first:** references/propose.md (mandatory: do not act on this step from memory.)
   Write `tickets/<id>.md` (raw Jira description) first; one propose subagent, zero code changes:
   proposal (after a complete third-party discovery) → `design.md` with "Decisions taken by default"
   and "Decisions taken on initiative", spec delta, `tasks.md` with Verification split `Claude`/`User`,
   slices, waves; plus the `## Public surface` section of `design.md` when `PUBLIC_SURFACE_VALIDATION`
   is `on`.
2b. **Audit the plan**: independent `drupal-plan-auditor`, findings only; the propose agent folds in
   every finding in one edit pass.
3. **Public surface validation** (`PUBLIC_SURFACE_VALIDATION` = `on`, the default): relay the Public
   surface and the slicing to the user in plain text and **stop** until the user replies; apply the
   requested changes (`references/propose.md`). With `off`: the plan is self-approved, nothing is
   relayed, nothing waits; the plan, "Decisions taken by default" and "Decisions taken on
   initiative" in `design.md` go to the digest.
4. *(no other approval wait)*
4b. **Explore**
   **Read first:** references/implement.md (mandatory: do not act on this step from memory.)
   Disposable read-only explorer writes `tickets/<id>.explore.md`; never the implementer.
   Config/docs-only change with files already named in the plan: light explore (implement.md).
5. **Implement**: `drupal-developer` once per slice, waves, only `Claude`-owned checks run by
   you (same reference, read before launching any agent).
6. **Review**
   **Read first:** references/review.md (mandatory: do not act on this step from memory.)
   Code reviewer, then spec-compliance + documentation reviewers, findings only, no stop between.
7. *(no stop)* Apply the fix policy of `references/autonomous-run.md` to the findings.
8. **Fixes** (max two rounds) → re-review with the same order (docs updated in the same pass for
   any shape change).
9. *(no stop)* The settled state, with every deferred finding, goes to the digest.
10. **Close-out**
    **Read first:** references/close-out.md (mandatory: do not act on this step from memory.)
    Archive the OpenSpec change (sync delta spec) → push → MR into the integration branch
    (`INTEGRATION_BRANCH`) → Jira status `JIRA_STATUS_CODE_REVIEW` → epic completion check (live
    `jira.sh <EPIC-ID> children`).
11. **Immediately after the MR** (same reference): state files final → `run-log.sh end <TICKET>` →
    **test report** (**Read first:** references/test-report.md) → **digest** (`autonomous-run.md`) → tell the user to run
    `/compact` → next ticket.

## Dashboard (progress without chat)

**Read first:** references/dashboard.md (mandatory: do not act on this step from memory.)

Start it once per run (`dashboard.sh start`), give the user the URL once, then emit one event per status
or phase change. Waiting for the user is an `awaiting-user` event, written before the stop message.

## Usage watch (every time a subagent returns)

**Read first:** references/usage-watch.md (mandatory: do not act on this step from memory.)

Log each subagent's tokens/tool calls/duration in `usage/<id>.md` as it completes, never "n/a";
flag runaway runs to the user; display the per-agent breakdown in the digest.

## Asking the user anything

**Read first:** references/asking-questions.md (mandatory: do not act on this step from memory.)

Only at a high-risk stop: plain text, lettered choices, "(Recommended)" first, one question at a time.

## Autonomous run

**Read first:** references/autonomous-run.md (mandatory: do not act on this step from memory.)

Initiative policy, high-risk stops, fix policy, digest format, agent hand-backs.

## When tempted to cut a corner

**Read first:** references/rationalizations.md (mandatory: do not act on this step from memory.)

The one-line reason behind each rule: `references/provenance.md` (never needed to apply a rule).

## Red flags — stop and re-check

Trigger-only checklist; the rule behind each line is in the reference named at its end.

- Commit/copy before the OpenSpec proposal is written and audited (propose).
- Implementing before the user validated the Public surface while `PUBLIC_SURFACE_VALIDATION` is `on`, or stopping for it while it is `off` (propose).
- Stopping to ask or to wait for approval outside a high-risk stop (autonomous-run).
- `isolation: "worktree"` on any subagent; a guessed repo path (invariants).
- Trusting a Jira status without cross-checking `openspec/changes/archive/` (Step 1).
- Implementation "done" without a clean `drush config:status`, or from kernel tests alone
  without `drush cr` + a live smoke check after a constructor/service-wiring change (implement).
- Creating a branch without the Jira in-progress transition, `run-log.sh start`, or the local Drupal sync (branch-start).
- Skipping `run-log.sh end` at step 11, or calling it anywhere else (close-out).
- A literal Jira/GitLab token in a Bash command or a written file (credentials-and-jira).
- Reviewing without all three reviewers, or a reviewer editing a file (review).
- Fixing a finding the fix policy says to list, or leaving one it says to fix (autonomous-run).
- A shape-changing fix without `DOCS_MODULES_DIR`/`DOCS_ENDPOINTS_DIR`/OpenSpec updated to match (review).
- Push + MR + Jira code-review transition before archiving the OpenSpec change and syncing its delta
  spec (close-out).
- Skipping the live epic-completion check on `jira.sh <EPIC-ID> children` (close-out).
- Next branch without the `/compact` reminder  (close-out).
- Progress lines or an objective block in the chat while `DASHBOARD` is `on`, or a stop for the user with no `awaiting-user` event first (dashboard).
- A digest that lists the `User` checks instead of pointing to the test report, or no test report at all (close-out).
- Doing a `User`-tagged verification yourself (implement).
- Implementation subagent without the step 4b explorer first (implement).
- `phpunit`/`drush` called directly, or anything broader than a `--filter`-scoped test, even
  right before the digest (implement).
- A state-changing event without first updating `INDEX.md`/`tickets/<id>.md` (state-directory).
- Pasting Jira/OpenSpec content into a subagent prompt instead of a file path; exception: the
  step 2 propose subagent (Overview).
- A generic subagent instead of the dedicated agent for its step, or re-explaining what its
  prompt already covers (implement, review).
- Starting implementation without the independent plan-auditor pass (propose).
- Handing the code reviewer the ticket's Jira/OpenSpec artifacts (review).
- Stateful client-side JS without the `stateful-client-js.md` good-practices checklist in `design.md`, or a
  re-review that only re-checks the just-fixed symptom (propose, review).
- A question or design decision about a contrib module/library with no file:line "Discovery"
  entry (propose).
- A digest without every deferred finding, and without every initiative decision either in it or in the test report it points to (autonomous-run).
- Relaying an infra/user decision into a subagent's prompt without first recording it in
  `tickets/<id>.md` (state-directory).
- A plan for a ticket touching a `protected: true` GitLab CI/CD variable with no `tasks.md`
  Verification item confirming the consuming branch is itself protected (propose).
