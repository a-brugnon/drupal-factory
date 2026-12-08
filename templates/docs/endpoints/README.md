# Endpoints

One `<endpoint>.md` file per backend endpoint (JSON:API resource or custom JSON route), from
`_template.md`. Every endpoint the front end contacts directly also has a hand-written
`<endpoint>.openapi.yaml` (from `_template.openapi.yaml`), committed in the same commit as its code.
A resource reached only through another resource's `include` has no OpenAPI file.

Back-office routes (admin forms and pages rendered by Drupal) are not endpoints: document them in
their module's file under `docs/modules/`.

| Endpoint | Kind | Summary |
|----------|------|---------|
