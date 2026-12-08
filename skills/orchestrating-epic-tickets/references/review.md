# Loop steps 6-9 — Review, fixes, settled state

## Step 6 — Review

Once implementation (including config export) is done, spawn the code reviewer subagent first —
never the same subagent that implemented the ticket, and never one reviewer covering more than one
angle. Once it has returned, launch the spec-compliance and documentation reviewers (in parallel
with each other); no stop between them. This applies to every review round, including a re-review
after a fix. Each reviewer writes its report to a file and hands back a verdict line plus the path
(`autonomous-run.md`).

Always run all three lenses, never merged into one pass: a technically clean diff can still miss
an acceptance criterion and a spec-compliant diff can still be bad code; and neither of those
judges whether the docs themselves are complete enough for someone else to resume the subject
cold, which is the documentation reviewer's distinct lens.

Each has its own dedicated agent of this plugin covering its review dimensions,
conventions to check against, and report format — brief each one only with the ticket-specific
paths and the commit range to diff against, not a restatement of what its own file already says
(a generic subagent is never used for these). None has `Edit`/`Write` tool access — none can
apply even a "trivial" fix.

- **Code reviewer**: `subagent_type: "drupal-factory:drupal-code-reviewer"` — correctness, readability,
  architecture, security, performance. Deliberately blind to the ticket text: never hand it the
  ticket's Jira description or OpenSpec artifacts.
- **Spec-compliance reviewer**: `subagent_type: "drupal-factory:drupal-spec-compliance-reviewer"` — needs
  `tickets/<ticket-id>.md` and the approved OpenSpec artifact paths to check the diff against.
- **Documentation reviewer**: `subagent_type: "drupal-factory:drupal-documentation-reviewer"` — needs the same
  OpenSpec artifact paths plus the touched `DOCS_MODULES_DIR`/`DOCS_ENDPOINTS_DIR` paths.

### Settled facts and out-of-scope commits

Keep a "Standing decisions and verified facts" section in `tickets/<ticket-id>.md` (user
decisions, defects found and how they were resolved, facts verified by trial) and a list of
commits that are out of scope for the ticket's diff (process/skill commits). The spec-compliance
and documentation reviewers get that whole section plus the out-of-scope list, told not to raise
a finding that contradicts a settled fact unless they bring new evidence. The code reviewer stays
blind to the ticket text: it gets only the out-of-scope commit list and a short "settled
technical facts" note drawn from that section (toolchain/technical facts only, never the
ticket's acceptance criteria or decisions about behavior).

All three **only report findings** — never edit any file, however small or obviously-correct the
fix looks.

## Step 7 — Apply the fix policy (no stop)

Read the three reports and apply the fix policy of `autonomous-run.md`: fix medium-and-above findings
and completeness defects, list the rest in the digest.

## Step 8 — Fixes

For the findings the fix policy selects: for a **small fix** (5 lines or fewer across 3 files or fewer:
renames, doc wording, a derivation swap) spawn a fresh, small `drupal-developer` given only the
finding text, the file paths, the standing rules and the touched interface definitions — do not
resume a long-lived implementation agent for it (its history is re-read on every call); resume
the long-lived agent only when the fix depends on its earlier design context. Otherwise resume
the `drupal-developer` implementation subagent to apply only the selected fixes (not unrequested
ones it noticed along the way).

**Any approved fix that changes the module's/endpoint's actual shape** (a field, constraint,
hook, entity type, dependency, or any other behavior a docs reviewer would check for) **is not
done until the same fix pass also updates the ticket's own documentation** —
`DOCS_MODULES_DIR/<module>.md` and/or `DOCS_ENDPOINTS_DIR/<endpoint>.md` (+ its `.openapi.yaml`), and the
OpenSpec `design.md`/`tasks.md`/spec delta where the change deviates from what was originally
approved — to match. Treat stale docs left for the next documentation-review pass to catch as an
incomplete fix, the same way unexported config is an incomplete implementation (see
`implement.md`). A pure test-only or internal-refactor fix with no observable shape change
doesn't require a doc update — but check, don't assume.

Then confirm the fix actually resolves the finding before closing. Re-review only the lenses
whose last report had findings; a lens that returned APPROVE/COMPLIANT/COMPLETE with none is skipped unless
the fix touched files in its scope (check `git diff --stat <fix commit>^..<fix commit>`: OpenSpec artifacts
are in the spec-compliance scope, `DOCS_DIR` and ADR copies in the documentation scope, code and config in the
code scope), and the documentation reviewer is always re-run when a doc update was made. For a minor-gap
finding (a stale name, a missing word, a leftover identifier), the orchestrator re-runs the finding's own
grep or check instead of spawning a reviewer.

For a ticket with stateful client-side JS, a re-review pass must re-derive the full sequence
checklist of `GOOD_PRACTICES_DIR/stateful-client-js.md` every round, not only re-check the
just-reported symptom (consecutive fix rounds tend to fix one sequence and break
another nobody re-checked).

## Step 9 — Settled state (no stop)

Record the settled diff/test/review state in `tickets/<id>.md`, with every finding accepted-as-is or
deferred during the review rounds and its reason: all of them go to the digest, together with the
per-agent usage breakdown and the ticket's running total (see `usage-watch.md`).
