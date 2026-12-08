# Good practices — configuration and JSON:API

Coding conventions for Drupal configuration management and JSON:API-serving endpoints. See
`README.md` of this directory for the full index and when to read this file.

## Config entities are created and changed through config management, never through a PHP script

Config entities (views, roles, field storage/config, content types, etc.) are created or
changed by exporting the resulting configuration to the config sync directory (`CONFIG_SYNC_DIR`,
at the project root, not under `web/`) and importing it with config import. Never write a one-off
PHP script that calls `create()`/`save()` on a config entity to produce a given state.

**Why**: a one-off PHP script creates config state that isn't traceable, isn't replayable on
another environment, and bypasses Drupal's configuration management system, which is the
project's versioned source of truth for config entities.

**How to apply**: any new or changed config entity is built through the config export/import
workflow (`CONFIG_SYNC_DIR` + config import), never through an ad hoc PHP script.

## A JSON:API resource's default `include` chain is computed by introspection, not hardcoded

A resource's default set of relationships to auto-resolve (the `include` a parameter-free request
falls back to) is computed at runtime by walking that resource's own JSON:API `ResourceType`
relationships — via `ResourceType::getRelatableResourceTypes()`, following only a relationship
whose target resource type is itself enabled (not `ResourceType::isInternal()`) — down to a fixed,
documented recursion depth, rather than hand-maintained as a literal string constant (e.g.
`'panel,panel.articles'`). The result is safe to cache permanently, keyed by resource type name and
invalidated by the same cache tags the JSON:API resource-type repository itself already
invalidates on (a relationship field or an enabled resource config changing) — the computation
depends only on configuration, never on request-specific data. A client-supplied `?include=` query
parameter still always overrides the computed default outright.

**Why**: a hardcoded default-include string silently goes stale the moment a curated relationship
is added or removed in the back office — a developer has to remember to find and edit the PHP
constant, and nothing fails loudly if they don't; the endpoint just quietly omits (or wastefully
still includes) a relationship. Computing it from the resource type's own already-curated
relationship graph means the default always matches what is actually reachable and enabled, with
no separate maintenance step, while the depth bound and cache-tag invalidation keep this a
one-time-per-config-change cost rather than a per-request tree walk. This is a durable, reusable
convention for any current or future JSON:API-serving controller in the codebase.

**How to apply**: a new JSON:API-serving controller/endpoint that needs a computed default
`include` reuses the project's shared include-chain resolver, which lives in the JSON:API
infrastructure module (`<prefix>_jsonapi`) and is generalized rather than duplicated; if none
exists yet, create it there instead of hand-writing a new hardcoded include string. A fixed maximum
recursion depth is chosen explicitly (not left unbounded) and documented alongside the resolver.

## A module-owned configuration form is gated by its own permission, never `administer site configuration`

A configuration form that edits a config object owned by a custom module (e.g.
`my_module.settings`) defines its own permission in that module's `MODULE.permissions.yml` (with
`restrict access: true`), and its route requires that permission. `administer site configuration`
is reserved for Drupal core's own configuration and never gates a config object a project module
owns.

**Why**: `administer site configuration` is held by every role that manages core settings, so
reusing it silently hands access to project-specific settings to whoever received it for an
unrelated reason. A dedicated permission keeps each module-owned setting's audience explicit and
independently grantable, and lets Administrator hold it through `is_admin` without any content
role inheriting it by accident.

**How to apply**: any new or touched custom config form adds its own `administer <module>`-style
permission, uses it in the route's `_permission` requirement, and does not grant it explicitly to
any role config unless the ticket says so. The permission title is a symbolic translation key (see
the symbolic-key rule in `dependency-injection-and-typing.md`).

## A JSON:API resource config never disables the identifier fields of the entity it exposes

A JSON:API Extras resource config (`jsonapi_extras.jsonapi_resource_config.*`) keeps the entity's
identifier fields enabled: for nodes `nid` and `vid` (exposed as `drupal_internal__nid` and
`drupal_internal__vid`), with the equivalent id and revision-id fields (`tid`, `revision_id`) of other
entity types. The UUID needs no entry: it is always served as the JSON:API `id` member, and an enabled
`uuid` entry is a no-op. They are never set to `disabled: true`, even when a ticket text lists them as
disabled or when a pre-existing resource config (such as the neutral stub a bundle-creation ticket leaves behind) disables them.

**Why**: the front and any integration need a stable way to identify and reference the entity and
its revision, and a disabled identifier cannot be recovered from the response.

**How to apply**: when writing a resource config, list every identifier field as enabled; a ticket
text that says otherwise is recorded as a deviation in the plan's decisions, not followed silently
and not asked about again.

## A JSON:API resource config disables the content translation bookkeeping fields and the owner

A resource of a translatable entity type (node or content entity) disables `content_translation_source` and
`content_translation_outdated` explicitly, plus `uid` on a node and `content_translation_uid` on a content entity,
on top of the other fields it does not serve. They are translation and ownership bookkeeping, not content the
front end renders, and a resource config that leaves them out would serve them (an absent `resourceFields` entry
means enabled).

**Why**: a resource that ships these members by omission needs a fix commit to hide them; listing them as
disabled from the start avoids it, and a guard test's "every field has an entry" assertion checks it.

**How to apply**: when writing a resource config, add the disabled entries for these fields in the same pass as
the curated attributes.

## `jsonapi_defaults` is a resource config dependency whenever the resource sets a default include

A resource config must declare `module: [jsonapi_defaults]` in its `dependencies` when it carries
`third_party_settings.jsonapi_defaults.default_include`, and needs it otherwise only if it keeps other `jsonapi_defaults`
settings (a dependency kept without a default include is harmless, not required). A resource with no relationship to
resolve has no `jsonapi_defaults` settings and no such dependency.

**Why**: an unused dependency makes the resource config require the submodule for nothing and clutters the export
diff.

**How to apply**: add the dependency together with the `default_include`, never in advance.

## A Kernel test of a JSON:API resource extends the shared base class

Any Kernel test of a JSON:API resource extends the project's shared JSON:API resource Kernel test base class
(in the JSON:API infrastructure module, `<prefix>_jsonapi`; if none exists yet, create it there) and never
re-implements what it already handles. The first two items below belong in a shared trait of the global module
(`<prefix>_global`), which a test that cannot extend the base class uses directly:

- `cache.jsonapi_resource_types` replaced by a `NullBackend` (the memory backend fails with "Serialization of
  'Closure'" after a `jsonapi_extras` config save).
- `$strictConfigSchema` set to `FALSE` (the shipped enhancer settings have no schema).
- `installShippedResourceConfigs()`: every resource a request reaches, including included ones such as
  `media--image` and `file--file`, needs its config because `jsonapi_extras.settings` has `default_disabled: true`.
- `grantAnonymousPermissions()`: grants on the existing anonymous role or creates it; `access content` and
  `view media` are required for anonymous requests.
- `requestAnonymousDocument($path, $expectedStatus = 200)`: a real anonymous GET through `http_kernel`; pass 404
  to check a refused or missing resource. If the project's API surface answers a canonical empty 404, the helper
  returns an empty array for an empty body.

The base class declares no `$modules`, and a subclass's `$modules` replaces the parent's instead of merging with it.
The helpers need at least `user`, `serialization`, `jsonapi` and `jsonapi_extras`, exposed as a `JSONAPI_MODULES`
constant: a subclass spreads it (`...self::JSONAPI_MODULES`) at the start of its own list.

**Why**: each of these pitfalls costs a long debugging session the first time and fails with a misleading error.

**How to apply**: extend the base class, list the resources in `$modules` (starting with `...self::JSONAPI_MODULES`)
and the config ids to install, and add a new shared pitfall to the base class rather than to a single test.

The base class has no helper for a non-GET request. A test that checks the read-only contract (405 on POST, PATCH and
DELETE) declares its own `sendRequest(string $method, string $path, string $content = '')` that sends the request
through `http_kernel` with the JSON:API `Accept` and `Content-Type` headers; the helper is copied into each
exposure test and not shared.

## A Recipe holds content and module installs only

A Recipe under `RECIPES_DIR` carries content and module installs; configuration stays in
`CONFIG_SYNC_DIR`. Page-builder data fields (for example a layout JSON field) are left empty, and its
description is in English. Content is imported with the skip policy (existing UUID kept), so a re-apply at
deploy never overwrites back-office edits (a forced re-apply, if the project offers one, is an
administrator-only explicit action that overwrites them on purpose).

**Why**: two homes for configuration would diverge, seeded page-builder data is stale as soon as the editor
saves, and the skip policy is what makes the Recipe safe to apply on every deployment (a forced re-apply is a
separate, explicit action).

**How to apply**: put any config entity in `CONFIG_SYNC_DIR` through config management, leave the
page-builder data field out of the Recipe content, write the description in English, and keep a fixed
UUID per content item so re-application skips it.
