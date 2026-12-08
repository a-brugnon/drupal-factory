## drupal-factory conventions

<!-- Paste into the project's CLAUDE.md and adapt. The drupal-factory plugin follows these rules; it does not define them. -->

### Tickets, branches and commits

- Ticket tool: Jira. One ticket = one branch. Branch name = the ticket key exactly (for example `ABC-123`).
- Commit format: `[TICKET-KEY] type:message` (adapt to your convention; the plugin reads it from here).
- Merge requests target the integration branch (`INTEGRATION_BRANCH` of `.drupal-factory/profile.env`).

### Documentation

- All Markdown files of the project are written in English.
- `docs/` holds persistent knowledge; OpenSpec holds working documentation for a change in progress.
- Every custom module has `docs/modules/<module>.md` (see `docs/modules/_template.md`).
- Every backend endpoint (JSON:API resource or custom JSON route) has `docs/endpoints/<endpoint>.md`; every endpoint the front end contacts directly also has a hand-written `docs/endpoints/<endpoint>.openapi.yaml`, committed in the same commit as its code.
- Back-office routes are not endpoints: document them in their module file.
- A ticket that creates or changes a module or an endpoint updates these files in the same ticket.
- `bash ${CLAUDE_PLUGIN_ROOT}/scripts/check-docs.sh` must pass.

### Good practices

- The plugin ships a baseline of Drupal conventions. Project-specific conventions live in `docs/good-practices/` (index in its `README.md`); the project's file wins on a shared topic.
