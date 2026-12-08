# Autonomous run (decided by the project owner when adopting this workflow)

A ticket runs like a batch of one: the user's message naming the ticket is the **charter**. It
authorises, without any further approval: the branch, Jira transitions, the plan, implementation,
commits, fixes, archive of the OpenSpec change, push and one merge request into the integration
branch (`INTEGRATION_BRANCH`). The only stops are the high-risk ones below and, when
`PUBLIC_SURFACE_VALIDATION` is `on` (the default), the single validation of the Public surface before
implementation (`propose.md`); the only report is the end-of-ticket digest. Reason: the plan-approval, review and close-out stops and the question rounds
cost more wall time than the decisions they protected, and `orchestrating-ticket-batch` already ran
without them.

## Initiative policy (replaces asking)

Whenever a step would ask the user, decide instead:
1. Look for a precedent in the project's knowledge base (`KNOWLEDGE_BASE_DIR`, if it exists) and in the archived
   OpenSpec changes; apply it.
2. Else pick the option that complies with, in order: the project's `CLAUDE.md`, the ADRs
   (`DOCS_ADR_DIR`), the good practices (`GOOD_PRACTICES_DIR`, then
   `<plugin-root>/good-practices/`), the closest sibling precedent in the repo, the agent's
   recommended option. Never depart from a project rule to satisfy Jira wording: keep the rule and
   record the Jira deviation.
3. Record every such decision in `design.md` under "Decisions taken on initiative": point, choice,
   main alternative, risk level (Low / Medium), how to reverse it. All of them go in the digest.

A contradiction or gap in the Jira text, an ADR or `CLAUDE.md` is decided the same way, recorded
and listed in the digest; it is not a stop.

## High-risk stops (the only reasons to halt)

Write the state, emit the `awaiting-user` dashboard event (`dashboard.md`), report to the user with the options, wait, when:
- a change risks irreversible data loss (database content, existing nodes/terms/media, uuids of
  existing config) or needs a destructive git/DB operation;
- a security finding of high or critical severity;
- a breaking change to an API already consumed by the front end;
- a change to a shared module/configuration used by other features beyond what the ticket scopes, a
  new Composer package, or a core/contrib patch;
- `config:status` still dirty or tests still failing after two fix rounds;
- a merge conflict, a missing target branch on the server, a refused permission, a STOP line of
  `preflight.sh` or `ticket-start-sync.sh`;
- a subagent whose token usage is far above the ticket's running average (runaway agent).

When in doubt between Medium and High, treat as High only if reversing later would cost more than
a ticket's worth of work.

## Fix policy (replaces the review stops)

- Fix automatically: findings of medium severity or above, and completeness defects (unticked
  `tasks.md` `Claude` checks, stale `design.md`/`proposal.md`/spec delta after a fix round, garbled
  names, docs made false by the change, missing config file, long lines, and test relevance findings: a
  test that re-reads config, tests the framework, checks the interface or duplicates another).
- Do not fix, list in the digest: low/info findings, optional doc sentences, deliberately opaque
  behaviour, harmless redundancy and nits on non-test code (a test relevance finding is a medium finding, fixed). Out-of-scope renames are reverted by a commit.
- At most two fix rounds, each followed by the re-review of `review.md`; a third failing round is a
  high-risk stop.
- ADRs and archived OpenSpec changes are never edited.
- Tick a `Claude` check in `tasks.md` only with executed proof; leave every `User` check unticked.

## Plan audit

The plan is audited by one `drupal-plan-auditor`, then the propose agent (resumed) folds in every
finding in one edit pass (mechanical or judgment), recording judgment ones under "Decisions taken on
initiative". No relay, no wait for the audit itself. The plan is self-approved, except for its Public
surface when `PUBLIC_SURFACE_VALIDATION` is `on`: that one validation is an actual user reply, asked
after the audit (`propose.md`).

## End-of-ticket digest (single message)

In this order: (1) what was delivered: branch, MR link, Jira state, commits, and the Public surface as validated by the user (with the names the user changed) when the validation was on; (2) every decision taken
on initiative and by default, one line each with its risk level, Medium first (with `DASHBOARD` on, only
the Medium and High ones: all of them, in full, are in section 3 of the test report); (3) every precedent
applied, with its source; (4) every Jira deviation; (5) findings not fixed; (6) per-agent usage
(`usage-watch.md`); (7) the path of the test report (`references/test-report.md`), which holds the `User` back-office checks
with the test dataset (mentioned first) and the expected results, to do once the ticket is delivered;
add its `/report?run=<RUN-ID>` link when the dashboard runs.

Feedback the user sends after the digest goes into the same ticket's branch as a new round of
tasks (the project's CLAUDE.md rule on mid-ticket feedback, minus the approval stop), and every
general rule it states is written into the project's good practices (`GOOD_PRACTICES_DIR`).

## Agent hand-backs

Every plan, review, verify and docs agent writes its full report to a file in the state directory
(`reviews/<id>.md`, `tickets/<id>.*.md`) and hands back one verdict line plus that path, at most 10
lines, verdict first, then only what the orchestrator must act on (a decision, a red, a drift). The
orchestrator opens a report file only to act on a finding. Every brief ends with that format.

With `DASHBOARD` on, post no progress line: write dashboard events instead (`dashboard.md`). With
`DASHBOARD` `off`, post one short progress line per phase (plan folded in, wave done, reviews done),
never one message per returning agent.
