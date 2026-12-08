# Usage watch

Flag to the user — don't just note it privately — when a single subagent run's tool-call count
or elapsed time is far outside the norm set by earlier tickets in the same run. There is no
direct token-usage API available to the orchestrator for the orchestrator's *own* consumption;
tool-call count and duration (both reported in the task-completion notification) are the
observable proxies for a retry/loop runaway.

Every subagent's task-completion notification does report that subagent's own token usage
(`subagent_tokens`), alongside its tool-call count and duration. Log all three for every subagent
spawned under this skill (propose, explore, implementation, and all reviewer agents) in
that ticket's own `usage/<ticket-id>.md`, as they complete — not batched at the end, same as
every other state-changing event. **Never leave a usage row at "n/a"**: after every subagent returns, copy the
`subagent_tokens` figure of its completion notification into the row before spawning the next
agent; for an agent resumed by `SendMessage` the notification figure is cumulative, so log the
difference with the previous figure (or mark the row "cumulative"). When a ticket reaches its
digest, also display the per-agent breakdown and the ticket's running
total in the conversation, not just in its usage file, so the user sees it without having to ask.

**Dev vs. test split (any implementation-type agent, including fix rounds)**: the
task-completion notification only gives one aggregate `subagent_tokens`/tool-call/duration figure
for the whole run — there is no separate token count exposed per phase of a single agent's work.
So when briefing an implementation (or fix) subagent, always ask it to end its report with a
self-estimated breakdown of its own tool-calls and wall-clock time between (a) application
code/config — the actual feature/fix logic — and (b) test-writing — new or modified test files,
running the suite, fixing test regressions. Apportion that run's single `subagent_tokens` figure
across the two rows in the same proportion as the tool-call split it reports (tool-calls are the
finer-grained signal; duration can drift from token cost, tokens can't be sub-counted after the
fact). Log this as **two rows** in the ticket's `usage/<ticket-id>.md` per such run — `<name> (dev)` and `<name>
(tests)` — instead of one, and show both in the per-agent breakdown in the digest.
Propose/review agents don't get this split (they don't write tests) — log them as a single row as
before.
