---
description: Start, stop or open the local live dashboard of the orchestrator runs.
argument-hint: "[start|stop|status]"
allowed-tools: Bash
---

Manage the drupal-factory live dashboard of the current project. The argument is `start` (default),
`stop` or `status`.

- `start`: run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/dashboard.sh start` and give the user the URL it
  prints, in one line. Mention that it is read-only, listens on 127.0.0.1 only and shows every run found
  under the project's orchestrator state directory, the newest first.
- `stop`: run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/dashboard.sh stop`.
- `status`: run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/dashboard.sh status` and report it.

If the script reports a missing project profile, tell the user to run `/drupal-factory:init`. Do not
change anything else.
