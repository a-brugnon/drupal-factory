# Stateful client-side JS

Any custom-module JS behavior that carries state across calls (an open/close toggle, a focus
trap, a multi-step widget, anything that snapshots or mutates shared DOM state) is designed and
reviewed against an explicit list of call **sequences**, not only its nominal single-call
behavior.

## Enumerate sequences before implementing

At OpenSpec design time (`design.md`), before any implementation, list how the behavior handles
at least these sequences — add more if the specific behavior has other stateful branches:

- **Idempotent re-invocation**: the same "start" call fires again while already in the started
  state (e.g. `open()` on an already-open instance).
- **Invocation on a stale/mismatched target**: a "stop" call names an element that isn't the one
  currently active.
- **Full-cycle state restoration**: after one complete start→stop cycle, anything the behavior
  temporarily overrode (an ARIA attribute, an inline style, a class) is back to exactly what it
  was before, including the case where the prior value wasn't the default/absent one.
- **Re-entrant/interleaved calls**: a second "start" call (same or different target) arrives
  before the first has been stopped.

**Why**: this class of bug survives successive review-fix rounds, because each fix correctly
resolves the one reported symptom but introduces a new regression in a sequence nobody re-checked:
fixing a missing `aria-hidden`/`inert` snapshot can omit restoring a genuinely pre-existing value,
and fixing that omission can let a re-entrant `open()` re-snapshot an already-overridden state as if
it were original. Each round only re-verifies the single symptom just fixed, not the sequence list
as a whole, which is why the same subsystem keeps regressing instead of stabilizing after the first
fix.

## How to apply

- **At design time**: `design.md` names the sequences above explicitly (per the checklist) and
  states the intended behavior for each — not just the happy path — before implementation starts.
- **At code-review time**: trace the diff against every listed sequence, not only the behavior the
  ticket/fix description calls out. When re-reviewing a fix to already-flagged stateful logic,
  deliberately re-derive all sequences again — the fix that resolved the last-reported one is
  exactly where the next regression tends to hide.
- **At verification time**: unless the project has an automated JS test runner (check, do not
  assume), each sequence in the checklist becomes its own `User`-tagged item in `tasks.md`'s
  Verification section (a real-browser check), never something a `Claude`-owned check or a code
  read alone can close out — "the diff looks right" is not evidence for a sequence nobody actually
  exercised.
