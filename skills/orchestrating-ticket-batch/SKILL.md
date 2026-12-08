---
name: orchestrating-ticket-batch
description: Use only when the user explicitly asks to build a batch of tickets of the same family (for example content-type work - bundles, form displays, URL aliases, JSON:API exposure) in one autonomous run. Plans every ticket in parallel, runs all their slices in epic-wide waves on one epic branch, delivers one MR, with no approval stop and a single end-of-batch digest. Never use for ordinary tickets.
---

# Orchestrating a ticket batch

> **Plugin root:** `${CLAUDE_PLUGIN_ROOT}`. In this skill's `references/` files, `<plugin-root>` means this exact path. Spawn the plugin's agents with `subagent_type: "drupal-factory:<agent-name>"` (for example `drupal-factory:drupal-developer`).

Same engine as the `orchestrating-epic-tickets` skill of this plugin (read its `SKILL.md` and its
`references/` and follow them), with the overrides below. **Read first:** `references/epic-waves.md`
(mandatory): it replaces the base skill's ticket-by-ticket sequence (one ticket in flight, chained branch
per ticket, per-ticket close-out) with parallel planning, an epic-wide slice graph run in waves, one epic
branch and one MR. Everything not overridden here or there applies unchanged: dedicated agents, wrappers
only, state directory kept current, credentials rules, `Claude`-owned vs `User`-owned checks, no
worktree isolation.

When the batch contains "edit-form display review" tickets, also read `references/form-review-loop.md`:
those tickets get a bounded designer/developer/contributor loop (5 rounds maximum) before the reviews, when the
project provides a back-office reviewer agent.

Knowledge base: the project's batch knowledge base (`KNOWLEDGE_BASE_DIR`, for example
`.drupal-factory/knowledge/<family>/`, with its `decision-log.md`), when the project has one. Every plan agent
reads it before planning. A precedent there is applied without asking.

## Batch charter (the only upfront approval)

The user's message starting the batch is the charter: ordered ticket list (flat list, state directory
`STATE_DIR/orchestrating-epic-tickets/<batch-id>/`, `INDEX.md` as usual). It authorises, for every
ticket of the list, without further approval: implementation, commits on the epic branch, archive of
each OpenSpec change, push of the epic branch, **one** merge request into the integration branch
(`INTEGRATION_BRANCH`, the business-acceptance branch, not `MAIN_BRANCH`) for the whole batch, Jira
transition of every ticket to the code-review status (`JIRA_STATUS_CODE_REVIEW`, `epic-waves.md` Phase 5).

## Overrides of the per-ticket loop

| Base step | In batch mode |
|---|---|
| Phase A questions | None that waits. Decide (see Initiative policy), then post the Medium/High-risk decisions as one non-blocking list after the plan audits (`epic-waves.md` Phase 1, "Early decisions"). |
| Public surface and its validation stop (`PUBLIC_SURFACE_VALIDATION`, epic orchestrator only) | Never in a batch, whatever the profile says: no `## Public surface` section in `design.md`, no stop. Tell every propose agent and plan auditor so in its brief. |
| Step 3/4 plan relay + STOP #1 | The plan is self-approved. Still run the plan auditor; fold in every finding. Write the plan, the "Decisions taken by default" and "Decisions taken on initiative" in `design.md`. No wait. |
| Between code review and the other reviewers | No stop; the three reviews run in the base order. |
| Step 7 STOP #2, step 8 fixes | No stop. Apply the Fix policy, re-review (max two rounds). |
| Step 9 STOP #3 | No stop; the settled state goes to the digest. |
| Step 1 branch and ticket start | Once for the batch (`epic-waves.md` Phase 0): epic branch, Jira per ticket, one sync. |
| Step 4b explore, step 5 implement | Per wave of the epic slice graph: write, barrier, verify (`epic-waves.md` Phases 2-3). |
| Step 10 close-out | Once, automatic: archive every change + delta spec sync, push, one MR, wait for its pipeline and fix what is red in the same MR (two rounds at most, `epic-waves.md` Phase 5), Jira per ticket, epic check. |
| Step 11 STOP #4 | No stop. Run log: one run, `run-log.sh start <EPIC-ID>` at batch start and `run-log.sh end <EPIC-ID>` at batch end (summary path in the digest), never per ticket. No coach, no process analyst. |
| `User`-tagged checks | Not run, not waited for. Collected per ticket (with the test dataset when needed) into the one test report of the batch (`epic-waves.md` Phase 5), to be done once the whole batch is finished; the digest only points to it. |
| Progress reporting | Dashboard events per ticket and per wave when `DASHBOARD` is not `off` (`epic-waves.md`, Orchestrator reporting). |
| Edit-form display review tickets | After the ticket's last verified wave and before the Phase 4 reviews, run the designer/developer/contributor loop of `references/form-review-loop.md` in loop waves (max 5 rounds, contributor passes serial, no field group change), when the project provides a back-office reviewer agent. No stop; a ticket without `OK` at round 5 is "to arbitrate" in the digest. Without that agent, the loop is skipped and listed as a `User` check. |

Feedback the user sends after the digest (back-office check failures, code review) goes into one
follow-up review ticket on the epic branch, and every general rule it states is written into the
project's good practices (`GOOD_PRACTICES_DIR`) or the knowledge base (`epic-waves.md` Phase 6).

## Drift check (before each wave)

Plans are written against the planned state of the tickets they depend on. Before each wave, compare
the plans of that wave's slices with the real repo (`CONFIG_SYNC_DIR`, modules, earlier waves' commits).
Mechanical drift (something already delivered, a renamed file, shifted weights): update the plan, note
it. Drift that changes visible behaviour: apply the Initiative policy.

## Initiative policy (replaces asking)

When the base skill would ask the user, decide instead:
1. Look for a precedent in the knowledge base; apply it.
2. Else pick the option that complies with, in order: the project's CLAUDE.md, ADRs, good practices
   (`GOOD_PRACTICES_DIR`), the closest sibling precedent (same logic as another ticket of the family),
   the orchestrator's recommended option. Never depart from a project rule to satisfy Jira wording: keep
   the rule and record the Jira deviation.
3. Record every such decision in `design.md` under "Decisions taken on initiative": point, choice,
   main alternative, risk level (Low / Medium), how to reverse it. List them all in the digest.

## High-risk stops (the only reasons to halt the batch)

Stop the chain, write the state, report to the user with the options, when:
- a change risks irreversible data loss (database content, existing nodes/terms/media, uuids of
  existing config) or needs a destructive git/DB operation;
- a security finding of high or critical severity;
- a breaking change to an API already consumed by the front end, other than one the knowledge base
  already accepts;
- a change to a shared module/configuration used by existing types beyond what the knowledge base
  allows, a new Composer package outside the ones already approved, or a core/contrib patch;
- `config:status` still dirty or tests still failing after two fix rounds;
- a merge conflict, a missing target branch on the server, or a refused permission;
- a ticket whose token usage is far above the batch's running average (runaway agent).

Anything else is decided on initiative. When in doubt between Medium and High, treat as High only if
reversing later would cost more than a ticket's worth of work.

## Fix policy (replaces STOP #2)

- Fix automatically: findings of medium severity or above, and completeness defects (unticked
  `tasks.md` Claude checks, stale `design.md`/`proposal.md`/spec delta after a fix round, garbled names,
  docs of other tickets made false by the change, missing config file, long lines, and test relevance
  findings: a test that re-reads config, tests the framework, checks the interface or duplicates another).
- Do not fix, list in the digest: low/info findings, optional doc sentences, deliberately opaque
  behaviour, harmless redundancy and nits on non-test code (a test relevance finding is a medium finding, fixed). Out-of-scope renames are reverted by a commit.
- ADRs and archived OpenSpec changes are never edited.
- Tick a `Claude` check in `tasks.md` only with executed proof; leave every `User` check unticked.

## End-of-batch digest (single stop)

One message, in this order: (1) tickets delivered (epic branch, the MR link, Jira state per ticket,
the wave table) and tickets halted with the reason; (2) every decision taken on initiative, one line each with its risk level, the early decisions the user answered marked as such and the unanswered ones first; (3) every
precedent applied, with its source ticket; (4) every Jira deviation; (5) findings not fixed;
(6) per-agent usage; (7) the `User` back-office checks, grouped per ticket in batch order, with the
test dataset (mentioned first) and expected results; (8) *(removed: coach/optimizer reports)*; (9) for each edit-form display review ticket: rounds used, final verdict, "to arbitrate" tickets with their remaining misunderstandings, rejected suggestions, items "not fixable under the field-group freeze", test data, and tickets whose detection was unclear; when no back-office reviewer agent was available, the skipped review as a `User` check.

## Agent hand-backs (rule I-1)

Every plan, review, verify, docs and contributor (form review loop) agent writes its full report to a file in the state directory
(`reviews/<id>.md`, `tickets/<id>.*.md`) and hands back to the orchestrator one verdict line plus that
path, never the report itself. Long hand-backs are re-read at every turn and push the context from about
100k to 700k tokens, forcing compactions. The orchestrator opens a report file only to act on a finding.

Every brief ends with the hand-back format: at most 10 lines, verdict first, then the report path,
then only what the orchestrator must act on (a decision, a red, a drift). Writers and test agents
included: hundreds of agent wake-ups otherwise force repeated compactions.

## Context

State is fully written to the state directory after every event, so a session can resume after
`/compact`. Run the next wave from `slice-graph.md` and the `tickets/<id>.md` files, never from
conversation memory.

`INDEX.md` gets at most three lines per event (what was done, the report path, what is next); the
detail stays in the report files, which the orchestrator does not re-read once acted on. At each
phase boundary (plans folded in, last code wave verified, before close-out), once the state is
written, the one-line progress message tells the user it is a good moment for `/compact`: a
compaction there costs less than one forced mid-loop (6-10 min each).
