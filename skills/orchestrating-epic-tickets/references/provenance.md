# Why these rules exist

One line per rule. The rules themselves live in `SKILL.md` and the other references and stand on
their own; this file is never needed to apply one.

- **Never expose a token (credentials-and-jira.md)**: any command whose output includes the literal secret prints it into the visible conversation, and a leaked token must be rotated.
- **Explicit assignment and current-sprint lookup (branch-start.md)**: Jira's automatic assignment on the in-progress transition cannot be relied on, and the active sprint changes often, so no sprint id is cached.
- **Ticket-start sync (branch-start.md)**: starting a ticket without the local sync produces config drift that looks like a ticket side effect but is a missed sync.
- **Present the ticket's objective (branch-start.md)**: a silent start leaves the user unable to catch a misunderstanding early.
- **One-pass propose, no question round (propose.md)**: a draft rewritten after a round of answers costs far more tokens than deciding on initiative and listing the decision.
- **Complete third-party discovery (propose.md)**: suppositions about a contrib module's behavior cause plan rebuilds.
- **Fold the audit once, with targeted edits (propose.md)**: repeated full rebuilds of the artifacts cost more than one targeted edit pass.
- **Toolchain trials (propose.md)**: an untested toolchain assumption costs a developer restart.
- **Slicing and three-way slice dependencies (propose.md)**: late renames and one monolithic developer pass cost the most, and an undifferentiated "Depends on" hides slices that could run concurrently.
- **Waves planned once (implement.md)**: waves validated with the plan avoid re-deciding concurrency mid-run.
- **Open questions as their own lines (propose.md)**: a judgment call buried in a prose summary gets skimmed past.
- **Stateful client-side JS checklist (propose.md, review.md)**: each fix round tends to resolve the reported sequence and regress one nobody re-checked; the plan audit exists to catch such gaps before code.
- **Settled facts (review.md)**: without a record, a reviewer re-raises a point a developer already verified.
- **Reconfirming deferred findings (review.md)**: a deferred finding can be reversed after the MR is open, which costs an extra commit.
- **Archive first (close-out.md)**: a skill that never archives its OpenSpec change leaves delta specs unsynced.
- **Run log per ticket (branch-start.md, close-out.md)**: a journal bounded by the ticket is what lets the post-ticket analysis tell one ticket's cost from the next one's; the coach and process-analyst steps were removed because nobody read them.
- **Usage rows (usage-watch.md)**: unmeasured rows make the per-agent breakdown useless, so every row is filled as the agent returns.
- **No `AskUserQuestion` (asking-questions.md)**: its clarify option gets in the way and a rejected batch loses the whole round.
- **No worktree isolation (SKILL.md)**: a worktree has no Drupal runtime, `vendor/` or database of its own.
- **Public surface validation, optional (propose.md)**: names and signatures discovered late, in review, cost renames and a large single developer pass; validating them once before implementation avoids that, at the price of one stop. It is on by default and switched off with `PUBLIC_SURFACE_VALIDATION="off"` for projects that prefer a fully autonomous run.
