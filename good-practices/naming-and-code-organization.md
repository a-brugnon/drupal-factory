# Good practices — naming and code organization

Coding conventions for naming methods/identifiers and placing files that don't fit the other,
more specific topic files. See `README.md` of this directory for the full index and when to
read this file.

## A module's static admin-UI assets (images, etc.) live under `assets/`, not the module root

A custom module's own static files meant for the back-office UI — a screenshot, an icon, any
non-generated binary asset — are placed under `assets/<type>/` (e.g. `assets/images/`), not
directly under the module root (`images/`) and not mixed into `src/`.

**Why**: `assets/` is the project's established location for a module's own static files,
keeping the module root limited to Drupal's own expected top-level files (`.info.yml`,
`.module`, `src/`, `config/`, `tests/`) and grouping every non-code asset type under one
predictable parent directory instead of scattering top-level folders named after each asset
type.

**How to apply**: any new module asset — an admin-UI screenshot, an icon, a font, any static
file shipped with the module — goes under `assets/<type>/` (`assets/images/`, `assets/fonts/`,
etc.), referenced from code via `\Drupal::service('extension.list.module')->getPath('MODULE') .
'/assets/<type>/...'`.

## A permanent code identifier is never named after the ticket that added it

A form element key, a CSS class, a variable name, a config machine name — anything that persists
in the codebase after the change lands — is named after what it *is* or what it *does*, never
after the Jira ticket that introduced it (e.g. `abc_123_instructions`, not `instructions`).

**Why**: a ticket-numbered identifier tells a future reader nothing about the element's purpose,
and the ticket reference itself rots — the ticket gets archived, renumbered in a different
tracker, or simply becomes irrelevant once the feature has existed for a while, while the
identifier stays baked into the code forever. The commit message and MR description are where
a ticket reference belongs; a permanent identifier should read the same whether or not the reader
knows or cares which ticket added it.

**How to apply**: name any new form key/CSS class/variable/machine name after its purpose (e.g.
`menu_panel_instructions`, not a ticket-numbered variant). If the exact ticket provenance matters
for future context, put it in a code comment or the module's `DOCS_MODULES_DIR` entry, not in the
identifier itself.

## No class in the codebase declares a `private` method — always `protected`

Every method on a custom class in the codebase is declared `protected` (or `public`, when it's
part of the class's external contract), never `private`.

**Why**: a `protected`-only convention lets a future subclass — a test double, a decorator, or a
legitimate widget/formatter override — reuse or override an internal helper without a
visibility-driven rewrite forced on it later. `private` buys nothing a project needs and costs
that flexibility the first time a subclass genuinely needs it.

**How to apply**: any new or touched method that would otherwise be `private` is declared
`protected` instead.

## A method beyond a direct property return is never prefixed `get`

A method that loads, queries, computes, or otherwise does non-trivial work to produce its return
value is never named with a `get` prefix. It uses a verb describing the actual work instead —
`load...`/`loadMultiple...` for an entity-storage-style read, `build...` for something assembled
from parts, `find...`/`resolve...`/`compute...` for a query or computation — consistent with
Drupal core's own `EntityStorageInterface::load()`/`loadMultiple()` convention. `get` is reserved
for a method that does nothing more than return an already-held property value, with no
side-effecting work in between (mirroring, e.g., `ResourceTypeField::getPublicName()`).

**Why**: a `get`-prefixed method reads, at the call site, as a cheap, side-effect-free accessor —
exactly the assumption that makes a `getEnabledOrderedForLanguage()` that runs a full entity query on
every call misleading. Naming a method after the work it actually performs sets the right expectation
for a caller deciding whether to cache its result or call it repeatedly.

**How to apply**: before naming a new or renamed method, check whether it does more than return an
already-held property — if it does, name it with a verb describing that work (`load...`,
`build...`, `find...`, `resolve...`, `compute...`), never `get...`.

## Every method has a prefix that states the action it performs

A method's name starts with a verb or prefix matching what it does: `find...` for a lookup that may
return nothing, `load...` for a storage-style read, `build...` for something assembled from parts,
`resolve...` for a computation that settles on one answer, `define...` for a declaration a plugin
supplies, `apply...` / `sort...` / `sanitize...` for a transformation, `is...` / `has...` for a
boolean. A bare-noun name (`targetTypeId()`, `columnKind()`, `orderFields()`) is not allowed.
`get...` / `set...` remain reserved for direct property accessors, as the `get`-prefix entry above
says. Only names a framework really dictates are excepted: methods of a Drupal core interface or
base class (`access()`, `getFormId()`, `getSubscribedEvents()`, `alterRoutes()`), `#[Hook]` methods
whose name follows the hook suffix, event listeners named `on<Event>()`, `allowed_values_function`
static callbacks, and enum `label()`. A route `_controller` or `_title_callback` method is not
dictated by the framework (the route file names it), so it follows the rule (`buildPage()`,
`buildTitle()`).

**Why**: the prefix tells a caller what to expect before reading the body — whether the call is a
cheap accessor, a query, a computation or a mutation — and a bare noun hides all of that, so two
methods that look alike at the call site can cost very different amounts. It also keeps the `get`
rule enforceable: if only accessors may start with `get`, every other method must start with
something else.

**How to apply**: when naming or reviewing a method, check that its first word is an action (or
`is` / `has`); rename bare nouns with the verb matching the work (`targetTypeId()` becomes
`resolveTargetTypeId()`), and update callers, tests and docs in the same change. Leave a
framework-mandated name as the framework spells it.

## Before writing a method, ask whether it is specific to the current module

Before creating a method (or a service), decide whether its logic is specific to the module at hand or
would work unchanged for any caller. Logic that carries no knowledge of the module's own domain (turning a
`public://` URI into a public URL, reading an image's dimensions, formatting a date) goes into a more
global module (the project's shared global module, `<prefix>_global`, by default), as a service under
`src/Service/` named after what it does generically. Only the part that encodes the current module's own
rule stays in the module (which fields get which shape, what an empty value means).

**Why**: a generic helper hidden in a feature module under a feature-specific name (`resolveLogo()`) is
invisible to the next module that needs the same thing, which then rewrites it, and moving it later means
renaming it and updating every caller, test and doc.

**How to apply**: when adding a method, name its job without the module's vocabulary; if that name still
describes it accurately, look for an existing global service first and extend or create one in
the global module; if the name only makes sense with the module's vocabulary, keep it in the module.

## A class constant is `protected` unless something outside the class needs it

A constant declared on a custom class (a cache tag, a key name, a list of keys, a pattern) is `protected`.
It becomes `public` only when another class, a test or a plugin attribute really reads it (the plugin ID
constants of `dependency-injection-and-typing.md` are the standing example). A constant is never `private`,
for the same reason methods are not.

**Why**: a public constant is part of the class's contract; a reader who finds one assumes some other class
depends on it, or that it is a stable value to build on, and a constant that is only an internal detail then
misleads (for example a cache-tag name that nothing invalidates by name). Keeping it `protected` states that it
is internal and still lets a subclass or test double reuse it.

**How to apply**: declare every new constant `protected const`; promote it to `public` in the commit that adds
the first outside reader, and when reviewing, check that each `public const` has such a reader.

## Bundle forms share an abstract parent, and a module's code stays in its module

A `bundle_form` plugin never extends a sibling bundle's plugin (a `ProgramForm` does not extend
`EditorialPageForm`). Logic shared by several bundle forms lives in the abstract, annotation-less
node form base class of the generic node module (`<prefix>_node`), which every node bundle form extends.
All the code of a content domain (bundle class, form plugin, fields, tests) lives in that domain's
module; the generic node module holds only the shared base.

**Why**: inheriting from a sibling drags that bundle's behavior and future changes into an
unrelated one, and code placed in the wrong module breaks the module-to-domain map and creates
reverse dependencies (a generic module knowing a specific one).

**How to apply**: when two bundle forms need the same code, move it up to the abstract node form and let
both extend it. When adding a bundle, put its class, its form and its tests in its own module and
depend on the generic node module, never the reverse.

## Bundle-specific code lives in a per-content-type module; no module holds only config

Everything specific to one bundle (bundle class, enums, `bundle_form` plugin, entity reference
selection plugin, tests) lives in a module dedicated to that content type that depends on
`<prefix>_node`; the generic node module keeps only the bundle-neutral gate (for example a page-gating
interface and its subscribers). A module exists only to carry PHP: a module whose only content
is `config/install` for a bundle is not created, and the bundle config lives in the config sync directory
(`CONFIG_SYNC_DIR`).

**Why**: bundle code in the generic module makes it grow with every content type and know them all,
and a config-only module duplicates the config sync directory, hides the real source of truth and adds
a module to install and uninstall for no behavior.

**How to apply**: put the new bundle's PHP in `<prefix>_<bundle>` with its tests; when a bundle has no
PHP of its own, add its config to `CONFIG_SYNC_DIR` only and create no module.
