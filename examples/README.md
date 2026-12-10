# Examples

`security-profile.env.example` is a generic, ready-to-copy set of settings for the security audit and apply commands
(copy it to `<project>/.drupal-factory/profile.env`; the real profile of a project never lives in the plugin, and never holds a secret).

## Documentation example

`docs/` is a small, complete example of the documentation tree the plugin's reviewers expect from a
project: one fictional module (`acme_event`) and one endpoint (`events`). The blank starting points
are in `../templates/docs/`.

## Layout to reproduce

```
docs/
  modules/
    README.md           register of every custom module, one row each
    _template.md        copied from templates/docs/modules/
    <module>.md         one file per custom module (or <module>/README.md once split)
  endpoints/
    README.md           register of every endpoint, one row each
    _template.md        copied from templates/docs/endpoints/
    _template.openapi.yaml
    <endpoint>.md       one file per endpoint
    <endpoint>.openapi.yaml   level-1 endpoints only (the front end contacts them directly)
  adr/                  the project's architecture decision records (example: adr/0012-*.md)
  good-practices/       optional project-specific conventions (see the plugin baseline)
```

## Checklist to validate a project's docs

Modules:
- [ ] Every custom module under `CUSTOM_MODULES_DIR` has a file in `DOCS_MODULES_DIR` and a row in its `README.md`.
- [ ] Each module file has `Purpose`, `Provides`, `Depends on`; `Permissions` and `Governing ADRs` only when they apply.
- [ ] `Provides` lists real services, plugins, hooks, routes and commands (check the code, not memory).
- [ ] Every permission of `MODULE.permissions.yml` is documented with what it gates.
- [ ] A module over the split threshold uses `<module>/README.md` plus topic files, and the two `Topics` tables match.

Endpoints:
- [ ] Every JSON:API resource and custom JSON route has a file in `DOCS_ENDPOINTS_DIR` and a row in its `README.md`.
- [ ] `Behavior not visible in a schema` covers caching, authentication and permissions, side effects.
- [ ] Every endpoint the front end contacts directly has a hand-written `.openapi.yaml`, changed in the same commit as the code.
- [ ] Back-office routes are documented in their module file, not as endpoints.

General:
- [ ] Everything is written in the language the project's CLAUDE.md prescribes.
- [ ] Docs describe the final state of the system, not the history of the implementation.
- [ ] Ticket references use the project's real ticket keys (`TICKET_KEY_REGEX`).
