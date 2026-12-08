---
description: Write (or refresh) the test report, the "what to test" checklist, of a ticket or batch run.
argument-hint: "<run-id>"
allowed-tools: Bash, Read, Write, Glob, Grep
---

Produce the test report of the run `$ARGUMENTS` (the ticket ID, or the epic ID of a batch).

1. Read `${CLAUDE_PLUGIN_ROOT}/skills/orchestrating-epic-tickets/references/test-report.md` in full and follow it
   (replace `<plugin-root>` there with `${CLAUDE_PLUGIN_ROOT}`).
2. Find the run's state: the orchestrator state directory (`STATE_DIR` of `.drupal-factory/profile.env`),
   `<epic-id>/tickets/<id>.md`, the OpenSpec change of each ticket, `design.md`, the review reports. If
   there is no state for the run id, say so and stop: do not invent checks from the diff alone. When the user
   names a ticket that was done without the orchestrator, use its Jira text (`scripts/jira.sh <TICKET> get`),
   its OpenSpec change if any, and its commits, and say which sources were missing.
3. Write `<STATE_DIR>/runs/<run-id>/test-report.md` from `${CLAUDE_PLUGIN_ROOT}/templates/test-report.md`.
   If one already exists, update it: keep the checks the user already wrote or reordered.
4. Render it: `bash ${CLAUDE_PLUGIN_ROOT}/scripts/dashboard.sh report <run-id>`.
5. Reply with the path of the `.md` and `.html` files and, if the dashboard runs
   (`bash ${CLAUDE_PLUGIN_ROOT}/scripts/dashboard.sh url`), its `/report?run=<run-id>` link. Do not repeat the
   checks in the conversation.
