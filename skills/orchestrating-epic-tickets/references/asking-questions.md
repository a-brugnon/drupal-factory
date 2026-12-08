# How to ask the user questions (high-risk stops only)

The run is autonomous (`autonomous-run.md`): no open question, plan-auditor finding or decision is
ever asked; they are decided on initiative and listed in the digest. This file applies only when a
high-risk stop halts the run, and to the Public surface validation (`propose.md`) when
`PUBLIC_SURFACE_VALIDATION` is `on`.

Standing rule: **never use the `AskUserQuestion` tool**. Write the question
as **plain text in the conversation**: the question, then the list of choices (lettered, one line
each with its trade-off), the recommended choice marked "(Recommended)" and listed first. One
question at a time; after the answer, record it in `tickets/<id>.md` and resume.
