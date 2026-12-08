# Good practices — hooks and events

Coding conventions for implementing Drupal extension points. See
`README.md` of this directory for the full index and when to read this file.

## Hooks are implemented as OOP hook classes, never as procedural functions in the `.module` file

Drupal 11's OOP hook system (`\Drupal\Core\Hook\Attribute\Hook`) lets any hook implementation be
a method on a plain PHP class, autowired as a service. Every custom module hook implementation
must use this form: a class under `src/Hook/` of the owning module, with each hook method tagged
`#[Hook('hook_name')]`. A procedural `function my_module_hook_name(...)` in the `.module` file is
only acceptable for the handful of hooks core does not yet support as attributes (check first —
this is rare).

With this, the `.module` file for a module with only OOP hooks contains nothing but the file
docblock, or does not need to exist at all.

A hook class is scoped to one concern — the subject it acts on within one hook family — not one
class per module lumping together every hook the module implements, and not one class per single
hook method either. Group hook classes into a subdirectory of `src/Hook/` named after the hook
family they belong to (e.g. `src/Hook/FormAlter/` for anything implementing
`hook_form_alter()`/`hook_field_widget_single_element_form_alter()`/etc., `src/Hook/EntityHooks/`
for entity CRUD hooks), and name the class itself after the subject it handles within that family,
not after the module or the raw hook name (e.g. `MenuLinkFormAlter` grouping every form-alter hook
method concerned with the `MenuLink` entity/form, not `MyModuleHooks` lumping in
unrelated entity hooks, and not a separate one-method class per altered form). Each method on the
class is named after the hook's suffix (`alter`, `insert`, `login`, …) — a class legitimately
gains more than one method only when Drupal itself exposes more than one hook variant for the
same subject and family (e.g. both `hook_form_alter()` and `hook_form_FORM_ID_alter()` for the
same form). A class using `#[Hook]` (on the class or on any of its methods) is automatically
registered as an **autowired** service, with the class name as the service ID — per Drupal
core's own `Hook` attribute docblock. A constructor-typed dependency (e.g.
`ModuleExtensionList $moduleExtensionList`) is injected automatically; no `MODULE.services.yml`
entry is needed for the common case. Only fall back to a manual `services.yml` service
definition when autowiring genuinely can't resolve an argument (e.g. a scalar/config value, or a
service Drupal's container can't autowire by type alone).

**Why**: procedural hooks in the `.module` file cannot receive constructor-injected services,
can't be autoloaded/organized by namespace, and mix unrelated hook implementations in one
global-function-soup file. OOP hook classes fix the DI and autoloading problem, but a single
catch-all `Hooks` class per module reintroduces the same problem in a new shape: unrelated
concerns (a form alter, an entity hook, a cache-tag hook) end up sharing one file and one class
name that describes nothing. Grouping by hook family and subject keeps hook implementations
discoverable and named the way any other service in the codebase is, without swinging to the
opposite extreme of a one-method-per-file explosion that makes a module's hooks harder to survey.

**How to apply**: any new hook implementation goes on a class under `src/Hook/<HookFamily>/` of
the owning module (e.g. `src/Hook/FormAlter/`), named after the subject it handles (e.g.
`MenuLinkFormAlter`), tagged with `#[Hook('hook_name')]` per method. Add any dependency directly
as a constructor-promoted, typed property — it autowires, no `services.yml` entry needed (see
the autowiring note above); only add a manual `services.yml` definition if autowiring can't
resolve a specific argument. A new hook for a subject that already has a class in that family is
added as a method on that existing class, not a new file. Do not add new procedural hook
functions to a `.module` file, and do not add a new hook for an unrelated subject to an existing
class — when touching an existing procedural hook or a catch-all `Hooks` class, split/migrate it
into a class per family+subject under `src/Hook/<HookFamily>/` as part of that change.

## Event subscribers are a fallback, not a default alternative to hooks

Do not reach for an event subscriber in place of a hook by default. Use one only when: a
response needs to be intercepted, a hook cannot achieve the goal, or early/late kernel-level
processing is required.

**Why**: OOP hooks already cover most extension points and are simpler to discover and test.
Event subscribers add a separate mechanism (event dispatching) that should stay reserved for
the cases hooks genuinely don't cover.

**How to apply**: before adding an event subscriber, check whether an existing Drupal hook
already covers the need; only add the subscriber once that's ruled out.

## Post-update and update hooks stay procedural, but never carry business logic themselves

`hook_post_update_NAME()` (in `MODULE.post_update.php`) and `hook_update_N()` (in
`MODULE.install`) are procedural entry points imposed by Drupal core — they are not migrated to
the OOP `#[Hook]` system. The function body must not contain business logic: it only calls into
a DI-managed service (e.g. `\Drupal::service('module.service')->doTheWork()`) and returns the
status message the service provides.

**Why**: without this delegation, migration/update logic ends up in an untestable procedural
function, gets duplicated across similar hooks over time, and can't benefit from constructor
injection.

**How to apply**: any new `hook_post_update_NAME()`/`hook_update_N()` is a thin call into a
service method — never inline logic.

## Route alteration is the sanctioned event-subscriber case

Drupal 11 has no hook for altering routes: changing or removing another module's routes goes
through a route subscriber extending `Drupal\Core\Routing\RouteSubscriberBase` and implementing
`alterRoutes()`, registered with the `event_subscriber` tag.

**Why**: the "event subscribers are a fallback" rule above exists because hooks cover most
extension points; route alteration is one they do not cover, so a subscriber is the correct tool,
not a shortcut.

A companion subscriber on `ConfigEvents::SAVE` is likewise sanctioned when a route alteration
depends on configuration: it flags `router.builder`'s `setRebuildNeeded()` when that config is
saved, which also covers a configuration import.

**How to apply**: alter routes with a `RouteSubscriberBase` subclass (e.g.
`Drupal\my_module\Routing\MyRouteSubscriber`) registered in `MODULE.services.yml`
under a `# Route subscribers` category; do not reach for a subscriber for anything a hook covers.
