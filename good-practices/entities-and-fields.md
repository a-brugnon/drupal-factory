# Good practices — entities and fields

Coding conventions for modeling and accessing content/config entities and their fields. See
`README.md` of this directory for the full index and when to read this file.

## Closed, static value sets use a PHP enum, not a raw `list_string`/`list_integer` field

When a field (or any property) has a fixed, known-at-development-time set of allowed values —
e.g. a mode switch like "link or panel", a status, a type discriminator — define a PHP 8.1+
backed enum as the single source of truth for those values and their human-readable labels,
instead of hardcoding the allowed values as a literal array in the field's Drupal storage
settings (`list_string`/`list_integer` `allowed_values`) or scattering raw string/int literals
across the codebase. A case's label is returned by a method on the enum (e.g. `label()`,
matching on `$this`), using the global `t()` function — enums cannot use
`StringTranslationTrait` at all (see `dependency-injection-and-typing.md` for why).

If the value still needs to live in a Drupal field (for storage/widget purposes), generate the
field's allowed values from the enum (e.g. via an `allowed_values_function` callback that maps
`LinkType::cases()` to `[case->value => case->label()]`) rather than duplicating the value list
in field storage config. Everywhere else in PHP code, compare against and branch on the enum's
cases (`LinkType::Link`), never on the raw string/int literal — this gives static analysis and
IDE autocompletion a real, typed contract instead of magic strings that can silently drift or
typo.

**Why**: a raw `list_string` allowed-values array is untyped free text — nothing catches a typo
in a machine key used elsewhere (e.g. a validation constraint or a JSON:API field-presence rule
comparing against `'link'`/`'panel'`), and the set of valid values isn't discoverable from PHP
tooling. An enum makes the set of values, and their machine keys, a first-class PHP type.

**How to apply**: any new field/property backing a closed set of static values (not a taxonomy,
not editor-managed options) defines a backed enum in `src/Enum/` of the owning module, before
wiring it into a field definition, a constraint validator, or any comparison logic.

## An `allowed_values_function` callback is never a procedural function in the `.module` file

A field's `allowed_values_function` setting must reference a PHP callable that lives in
`src/AllowedValues/` of the owning module — never a bare function defined in the module's
`.module` file. Reference it as `[ClassName::class, 'allowedValues']`, not as a bare function
name.

- If the values come from a PHP enum (see the rule above), the enum itself exposes the
  callback as a `public static` method (e.g. `allowedValues()`, implementing
  `callback_allowed_values_function()` by mapping `self::cases()` to `[case->value =>
  case->label()]`) — do not add a separate class just to wrap `cases()`.
- If the values come from a service (e.g. computed from configuration, another entity type,
  or anything not expressible as a fixed enum), define a dedicated class under
  `src/AllowedValues/` with a `public static` callback method of the same shape. The static
  method may reach the service via `\Drupal::service(...)` internally if it needs one, since
  `allowed_values_function` callables are invoked as plain callables, not services.
- When one service-fed list feeds fields owned by several modules (or a field defined in
  configuration only), the callback lives in the module that owns the service, not in a
  consumer: for example a `BrandColourAllowedValues` class sits next to the brand options
  provider that owns the list and serves a colour field of another module. The callback stays
  generic (it takes the field definition, never a hard-coded field name).

**Why**: a procedural function in a `.module` file cannot be unit-tested in isolation, doesn't
benefit from a namespace, and scatters allowed-values logic away from the enum or service it
actually describes. Keeping it as a static method on the enum (or a small dedicated class next
to the service it wraps) keeps the single source of truth for a value set in one discoverable
place.

**How to apply**: whenever a field needs an `allowed_values_function`, check whether the values
come from an enum or a service, add the `allowedValues()` static method to that enum/class (in
`src/AllowedValues/` for the service case), and reference it as `[ClassName::class,
'allowedValues']` — never as a bare function name in the `.module` file.

## An injected entity storage is a specifically-named property, not a generic one with a getter

When a service needs a particular entity storage, it injects `EntityTypeManagerInterface` in
the constructor, immediately resolves `getStorage(...)` for that entity type, and assigns the
result to a typed property named after the entity type it stores (e.g. `$nextSiteStorage`, not
a generic `$storage` or a reused `$entityTypeManager` property). No getter is needed — the rest
of the class uses `$this->nextSiteStorage` directly.

**Why**: naming the property after the entity type it stores makes the class self-documenting
and avoids calling `getStorage()` repeatedly throughout the class. A getter adds nothing since
the property is only used internally by the class.

**How to apply**: any constructor that needs a storage resolves `getStorage()` once and assigns
it to a property named after that entity type.

## A field's value is never read via magic property access; wrap it behind an explicit accessor

Never read a field's value at the call site via magic property access (`$item->value`, which
resolves through `TypedData`'s `__get()`), even though this pattern is common in older Drupal
code. Use the field API's own explicit methods instead (`->getString()`, `->getValue()`,
`->isEmpty()`, `->first()`, etc. — all real interface methods, not magic). For a **custom**
entity type, go one step further: don't call even the explicit field-API methods from unrelated
code (a constraint validator, a service, another module) — wrap the read behind a typed getter
method on the entity class itself (e.g. `MenuLink::getLinkType(): ?LinkType`), and have every
other caller use that getter.

**Why**: magic property access bypasses the field API's real, typed interface and gives
IDE/static-analysis tooling nothing to check — a renamed or retyped field silently breaks at
runtime instead of at analysis time. For a custom entity specifically, a getter is also the
single place that turns a raw field value into the domain type calling code actually wants (e.g.
`LinkType::tryFrom(...)` from `link_type`'s stored string), so that translation isn't duplicated
and re-drifted at every call site.

**How to apply**: any new or touched field read replaces `->value`/other magic access with the
matching explicit field-API method; any field read on a custom entity type from outside that
entity's own class goes through a getter added to (or already existing on) that entity class,
not a direct `->get('field_name')` call from the calling code.

## A field's value goes through accessors of the entity's bundle class

When an entity has its own class (a custom entity type's class, or a bundle class of a core
entity such as a node bundle), the values of its fields are read and written through typed
getters and setters of that class, never through a raw `->get('field_x')` access from code
outside it. The accessors of a field are added by the first ticket that needs them, not in
advance.

**Why**: a raw field access scatters the field name and its value shape across call sites, which
then drift apart when the field is renamed or retyped, and gives static analysis nothing to
check. One accessor on the class is the single place that knows the field name and turns its
stored value into the type callers want; adding accessors only when needed keeps the class small.

**How to apply**: add `getX(): type` and a fluent `setX(type): static` to the class that owns the
field (a bundle class, or its abstract base shared by several bundles); use `get`/`set` only for
such direct accessors (`naming-and-code-organization.md`); code outside the class, tests
included, calls them. Example: a node bundle class exposing `getUrlTitle()` and `setUrlTitle()`,
documented in the module's file under `DOCS_MODULES_DIR`.

## A module's `src/Entity/` directory contains only entity classes

`src/Entity/` (or whatever a module names its own entity-classes directory) holds content and
config entity classes only — never a handler class (a list builder, an access control handler,
a storage class, or any other class an entity type's attribute merely references via its
`handlers: [...]` list). A handler class lives in its own top-level directory named after what it
is (e.g. `src/ListBuilder/`, `src/Access/`), a sibling of `src/Entity/`, not nested inside it.

**Why**: a strict `Entity/`-contains-only-entities convention makes the module's directory
structure a reliable map of what each class *is* — an entity object versus a handler that acts on
one — without having to open the file to tell the two apart. Nesting a handler under `Entity/`
because it's referenced from an entity type's attribute conflates "related to an entity type"
with "is an entity", which is a different thing.

**How to apply**: any new handler class referenced from an entity type's `#[ContentEntityType]`/
`#[ConfigEntityType]` `handlers: [...]` list goes under its own top-level directory named after
its role (`src/ListBuilder/`, `src/Access/`, `src/Storage/`, etc.), never under `src/Entity/`.

## A tab group only exists with at least two tabs

When a content type's edit form has two or more groups of fields, every field of the form, the
title included, belongs to one tab of a vertical-tabs group: a Field Group `tabs` parent
(direction vertical) holding `tab` children. A tab holds several fields, never just one. Each tab
has an English machine name (`group_<name>`), a source-language label in the form display and an
English override under the config sync directory's `language/en/` folder. Only the Gin sidebar
elements (publishing status, authoring, URL alias, revision) and the hidden fields stay outside the
tabs. When the form has a single group of fields, there is no Field Group at all: the fields sit
directly in the form, in the order of their weights. A form that later grows a second group of
fields creates the `tabs` parent and moves all its fields into tabs in the same ticket.

**Why**: one navigable structure for every edit form that has several groups, and the same
behavior everywhere (required marker on the tab link, the tab holding an error opening by itself).
One tab per field would turn the tab list into a second field list and defeat the grouping, and a
tab list with a single tab is a navigation with nothing to navigate: it only adds a click and a
level of nesting.

**How to apply**: count the groups of fields by editor task (main information, media, taxonomy,
SEO, publication). With two or more, group them, put the identifying fields in the first tab and
the dates in the last, and take an existing multi-group form display of the project as the
reference example. With one, declare no `field_group` section in the form display and no group
label override.

## Back-office routes of a custom entity type

Every route a module registers under `/admin/structure/...` (the Field UI anchor pages included)
has a link in the module's `<module>.links.menu.yml` with `parent: system.admin_structure`, so the
page is reachable from the Structure menu. Until the project's back-office hub (if it has one) lists
an entity type, that type also has a `collection` link template, a list builder that shows its
internal label, a menu link in the `content` menu under `navigation.content` and an "Add" action link
on the collection route.

**Why**: a route with only a local task (the Field UI tab anchor) belongs to no menu, so editors
and administrators cannot find it, and an entity type with no collection page cannot be browsed
from the back office at all.

**How to apply**: add the `links.menu.yml` entry in the same ticket as the route; for a type the
hub does not list yet, declare the `collection` link and the list builder handler (in
`src/Handler/` or the module's handler directory), the `collection_permission` of the entity type,
the menu link and the `links.action.yml` entry. Remove the interim collection only when the hub
lists the type.

## Custom content entity forms use the node-like Gin layout

The add and edit forms of a custom content entity type extend the project's shared node-like content
entity form base class (in the global module, `<prefix>_global`; if none exists yet, create it there),
so the Gin admin theme lays them out like a node edit form: sidebar with the status panel, Published
toggle in the sticky header, sticky action bar. Menus and menu links keep their own forms.

**Why**: editors move between nodes and custom entities; a form without the sidebar and with the
Published checkbox lost at the bottom looks like another product. Gin applies the layout only to
the routes returned by `hook_gin_content_form_routes()`, which the shared base class fills from the
form classes, so the opt-in is the base class and nothing else.

**How to apply**: declare the base class (or a subclass) for the `add` and `edit` form handlers; keep a
boolean `status` field with the `boolean_checkbox` widget in the form display; do not copy Gin's
alterations into a form alter.

## Enums backing a `list_string` share one helper trait

A string-backed enum that feeds a `list_string` field uses the project's shared enum helper trait
(in the global module, `<prefix>_global`; if none exists yet, create it there) for the two helpers
every such enum needs: `allowedValues()` (the `allowed_values_function` callback) and `listValues()`
(the list of backing values). The enum keeps only its cases and its `label()` method.

**Why**: the same two methods would otherwise be copied into every enum; one trait keeps the callback
contract (call shape of `options_allowed_values()`) in a single place.

**How to apply**: declare `use <the shared trait>;` in the enum, implement `label()`, and do not
redefine `allowedValues()` or `listValues()` locally.
