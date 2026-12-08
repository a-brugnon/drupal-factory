# Good practices — index

This baseline ships with the drupal-factory plugin. A project may add its own conventions in `GOOD_PRACTICES_DIR`; where both cover the same topic, the project's file wins. Read the index, then only the file(s) covering the area you touch, in full, before writing code in that area.

Coding conventions that aren't architecture decisions (see `DOCS_ADR_DIR`) but should be followed
consistently across the codebase. Split by topic so a ticket only pays for reading the topic(s) it
actually touches — don't read every file on every ticket.

Each entry, inside its topic file, is prose only — a rule, a **Why**, and a **How to apply** —
with identifiers (classes, methods, constants) as inline code rather than fenced code-block
examples, to keep these files short and scannable.

Module names such as `<prefix>_global`, `<prefix>_node`, `<prefix>_jsonapi` and `<prefix>_ui` stand
for the custom modules of a project that follows this baseline (`CUSTOM_MODULE_PREFIX`), described by
role: the shared global module, the generic node module, the JSON:API infrastructure module, the
shared UI module.

1. **[Entities and fields](entities-and-fields.md)** — modeling and reading entity/field values:
   closed static value sets as PHP enums, `allowed_values_function` callback placement, injected
   entity storage naming, no magic property access on field values, field values read and written
   through accessors of the entity's bundle class (never a raw `->get('field_x')` from outside it),
   `src/Entity/` contains only entity classes, a vertical-tabs group only with at least two tabs
   (every field in a tab when the form has several groups, no Field Group at all when it has a
   single group), every `/admin/structure/...` route of a custom entity type linked in the
   Structure menu (and a collection page until a hub lists it), custom content entity forms
   extending the shared node-like form base class (node-like Gin layout, not menus), enums backing
   a `list_string` sharing one shared enum helper trait.
2. **[Hooks and events](hooks-and-events.md)** — Drupal extension points: hooks as OOP `#[Hook]`
   classes grouped by family/subject (never procedural `.module` functions), event subscribers as
   a fallback only, update/post-update hooks staying thin.
3. **[Dependency injection and typing](dependency-injection-and-typing.md)** — service wiring
   discipline and static-analysis-friendly PHP: plugin IDs as class constants, entity type ids
   always constants, `StringTranslationTrait` over global `t()` (custom strings and entity
   `label_count` as symbolic keys, each shipped with its `.po` rendering and the `locale` module
   enabled), DI over the `\Drupal` static facade, native typing everywhere,
   named-argument order, `instanceof` narrowing instead of phpdoc-only casts.
4. **[Services and controllers](services-and-controllers.md)** — registering and naming services:
   controllers as services (never a hand-written `create()` factory), `<EntityType>Manager` never
   `<EntityType>Repository`, `services.yml` category/ID conventions (with the `logger.channel.*`
   and `plugin.manager.*` naming exceptions), service classes under `src/Service/`.
5. **[Naming and code organization](naming-and-code-organization.md)** — identifier and file-
   placement rules that don't fit a more specific topic: module assets under `assets/<type>/`, no
   ticket-numbered permanent identifiers, `protected` never `private`, `get`-prefix reserved for a
   bare property return, bundle forms sharing an abstract node form (never a sibling) and module
   code staying in its module (bundle-specific overrides in a per-content-type module, never a
   module that only holds config), every method name starting with the verb of its action, class
   constants `protected` unless something outside the class reads them, and generic logic (no
   knowledge of the current module's domain) placed in a global module rather than in a feature
   module.
6. **[Configuration and JSON:API](config-and-jsonapi.md)** — config entities changed only through
   config management (`CONFIG_SYNC_DIR` + config import), JSON:API default `include` chains
   computed by introspection rather than hardcoded, a module-owned config form gated by its own
   permission (never `administer site configuration`), identifier fields (`uuid`, `nid`, `vid`...)
   never disabled in a JSON:API resource config, Kernel tests of a JSON:API resource extending the
   shared JSON:API Kernel base class, a Recipe holding content and module installs only.
7. **[Stateful client-side JS](stateful-client-js.md)** — any JS behavior carrying state across
   calls (open/close, focus trap, multi-step widget): enumerate idempotent re-invocation,
   stale-target invocation, full-cycle state restoration, and re-entrant/interleaved call
   sequences in `design.md` before implementing, and re-check all of them (not just the last
   reported symptom) on every fix round.
8. **[Prefer the Drupal API over HTML tags](prefer-drupal-api-over-html-tags.md)** — markup from
   PHP and Twig: no raw `<form>` tag (every form is a Form API render array built through the form
   builder), and more broadly render elements/`#type`, theme hooks and `Link`/`Url`/`Html` helpers
   over hand-written tags, `#type => html_tag` or `#markup` strings wherever a Drupal API exists
   for the element; and a select enhancement marked through the project's shared helper, never by
   hand-writing its class or library name.
9. **[Testing](testing.md)** — what to automate and at which level: test logic that can silently
   lose data or break, user decisions deviating from Drupal defaults and security, never framework
   guarantees, config/YAML text or hand-verified UI details; one behavior one test at the cheapest
   level (Kernel before Functional before real AJAX); config-management behavior verified by a real
   export/import run; shared fixtures in a base class; every content-type ticket ships test data;
   no Throwable, closure or resource in the data provider of a separate-process test (it cannot be
   serialized on CI); proving a criterion by running it versus keeping a test, the relevance
   guard, test lifecycle, and cross-content-type parameterised tests.
10. **[Original language of new content](original-language-of-new-content.md)** — every
   translatable content-settings file uses `default_langcode: current_interface` (new content
   takes the editor's interface language; `path_alias` uses `und`), what the hidden/selectable
   `langcode` widget does, the drift guard test, and importers outside the interface (which pin the
   langcode explicitly).
11. **[Back-office UX: Gin and Navigation](back-office-gin-navigation.md)** — how the Gin admin theme
   lays out an edit page (main column, sticky actions, meta sidebar, tabs, dark mode, CSS custom
   properties), what the core Navigation sidebar changes, and the order of levers for a design brief.
   Read by the `drupal-backoffice-designer` agent.

When a change introduces a new convention, add it to the topic file it fits best (creating a new
topic file only once an existing one would otherwise grow past a few unrelated concerns) — this
directory, not `CLAUDE.md`, is the source of truth for these conventions.
