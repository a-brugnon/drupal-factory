# Good practices — services and controllers

Coding conventions for how services and controllers are registered, named, and organized. See
`README.md` of this directory for the full index and when to read this file.

## A controller serving one or a few routes is registered as a service, not its own `create()` factory

A route controller that needs injected dependencies is registered as a service in
`MODULE.services.yml`, with its dependencies wired via YAML `arguments`, instead of implementing
`Drupal\Core\DependencyInjection\ContainerInjectionInterface` and writing its own
`create(ContainerInterface $container)` factory method. The route's `_controller` key then uses
the `service_id:method` syntax (e.g. `my_module.controller.menu_link_collection:collection`),
not the FQCN-based `\Drupal\...\SomeController::method` form.

**Why**: a hand-written `create()` re-implements what `services.yml` already does declaratively for
every other injectable class in the codebase, and drifts out of sync with the constructor the
moment a dependency is added or reordered — nothing catches a `create()` that still passes the old
argument list. Registering the controller as a service keeps its dependency wiring in the same
place, and the same format, as every other service.

**How to apply**: any new or touched controller class that takes constructor dependencies is
registered as a service (category `# Controllers`, per the `services.yml`-organization entry
below) instead of implementing `ContainerInjectionInterface`; its route's `_controller` uses the
`service_id:method` syntax.

## A service owning entity query/business logic is named `<EntityType>Manager`, not `<EntityType>Repository`

The project does not use a Repository pattern distinct from a Manager/service. A service class
that owns query, filtering, or other business logic for a specific entity type is named
`<EntityType>Manager` (e.g. `MenuLinkManager`), never `<EntityType>Repository`.

**Why**: introducing "Repository" as a second name for the same kind of class the codebase
already calls a service/Manager elsewhere adds a second vocabulary for one concept, with no
distinction in behavior or layering to justify it — every such class is a plain
constructor-injected service, not a distinct Repository-pattern abstraction (e.g. no interface
swap between a real and in-memory implementation).

**How to apply**: any new or renamed service class that owns entity query/business logic for a
specific entity type is named `<EntityType>Manager`, not `<EntityType>Repository`.

## `services.yml` is organized into named categories, with service IDs following `<module>.<category>.<name>`

A module's `MODULE.services.yml` groups its service definitions under a named `# <Category>`
comment header per category (e.g. `# Managers`, `# Controllers`, `# Openers`, `# Renderers`,
`# Loggers`, `# Autowiring aliases`), rather than listing every service as one flat, uncategorized
block. Each service ID follows `<module>.<category>.<name>` (e.g.
`my_module.manager.menu_link`, `my_module.controller.menu_link_collection`),
not a flat `<module>.<name>` that gives no hint of the service's role. There are two standing exceptions.
A module's own `logger.channel.<module>` service keeps Drupal core's own
`logger.channel.*` naming convention verbatim (needed for `\Drupal::logger()`'s channel-resolution
to find it). A plugin manager keeps Drupal's `plugin.manager.<...>` ID (e.g.
`plugin.manager.my_module_hub_override`), like core's own plugin managers. Each
carries a comment in the YAML noting it is a deliberate exception to the category-naming rule —
not renamed into the module's own category scheme.

**Why**: a flat, uncategorized `services.yml` with generically-named IDs (`my_module.menu_link_repository`)
gives no signal, from the ID or the file's structure alone, of what kind of thing a service is —
the same rationale as the directory-structure conventions (`Entity/`, `Service/`,
`Hook/`), applied to service registration instead of file placement.

**How to apply**: any new service definition is added under the matching `# <Category>` header
(adding a new header if the category doesn't exist yet), with a service ID of the form
`<module>.<category>.<name>` — except `logger.channel.<module>` and `plugin.manager.<...>`, which
stay as Drupal core names them, each called out with a comment.

## A service class lives under a `Service/` directory of its owning module

A class that is registered as a service in `MODULE.services.yml` (or autowired via `#[Hook]`, for
hook classes — which follow the dedicated `Hook/` convention in
`hooks-and-events.md` instead) lives under `src/Service/` of its owning
module, not directly under the module's `src/` root.

**Why**: a dedicated `Service/` directory makes the module's directory structure a reliable map of
what each class *is* — the same rationale as the `Entity/`-contains-only-entities rule (see
`entities-and-fields.md`), applied to services instead of entity classes. A
service class sitting loose at the `src/` root is indistinguishable, from the directory listing
alone, from a class with no defined role at all.

**How to apply**: any new service class (referenced by a `class:` key in `MODULE.services.yml`, or
constructor-autowired by another service/plugin by its FQCN) goes under `src/Service/` of the
owning module.

## Core-integration service classes keep Drupal's conventional directory

An access checker, a route subscriber or a controller registered as a service lives in Drupal's
conventional directory for that role (`src/Access/`, `src/Routing/`, `src/Controller/`), not under
`src/Service/`. The `src/Service/` rule above covers the module's own business services.

**Why**: those directories are already a reliable map of the class's role, which is the point of
the `Service/` rule, and they match every other Drupal module a maintainer reads.

**How to apply**: register them in `MODULE.services.yml` under their own category header
(`# Access checkers`, `# Route subscribers`, `# Controllers`) with an ID of the form
`<module>.<category>.<name>` (e.g. `my_module.access.hub`).
