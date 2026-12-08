# Good practices — dependency injection and typing

Coding conventions for service wiring discipline and static-analysis-friendly PHP. See
`README.md` of this directory for the full index and when to read this file.

## A PHP attribute's `id` is always a class constant, not a repeated string literal

This applies to every Drupal PHP-attribute-declared plugin, not only entity types: `#[ContentEntityType]`/`#[ConfigEntityType]`
(`ENTITY_TYPE_ID`), `#[FieldType]`/`#[FieldWidget]`/`#[FieldFormatter]` (`PLUGIN_ID`),
`#[Constraint]`, and any other attribute-based plugin the project defines. The declaring class
exposes a `public const string PLUGIN_ID = '...';` (named `ENTITY_TYPE_ID` specifically for
entity types, `PLUGIN_ID` otherwise) and uses that constant everywhere the ID is needed —
inside the attribute itself (e.g. `id: MenuLink::ENTITY_TYPE_ID`, `id: RichLinkItem::PLUGIN_ID`,
since PHP attribute arguments accept class-constant expressions, including a constant from
another class), and in every calling site that currently hardcodes that plugin's machine name:
`$this->entityTypeManager->getStorage(MenuLink::ENTITY_TYPE_ID)`, a `FieldType` attribute's own
`default_widget`/`default_formatter` referencing `RichLinkItemWidget::PLUGIN_ID`/
`RichLinkItemFormatter::PLUGIN_ID` (never the bare widget/formatter ID string), an entity type's
`constraints` key referencing `MenuLinkLinkOrPanelConstraint::PLUGIN_ID`, and a `FieldWidget`/
`FieldFormatter` attribute's own `field_types` list referencing the field type class's
`PLUGIN_ID` constant rather than repeating its string.

**Why**: a plugin ID is repeated across its own attribute, every other plugin that references it
(a field type naming its default widget/formatter, an entity type naming its constraints, calling
code doing `getStorage()`/`FieldStorageConfig::create(['type' => ...])`), and test code. A raw
string literal at each site can silently drift from the declaring attribute's `id` if the plugin
is ever renamed, with no autocompletion or static-analysis safety net. A class constant makes the
ID a single, refactor-safe source of truth — exactly the same rationale as for entity type IDs,
just not limited to them.

**How to apply**: any new attribute-based plugin class defines its ID as a `public const string`
(`ENTITY_TYPE_ID` for entity types, `PLUGIN_ID` for every other plugin type) and references it
from its own attribute and from every other place in the codebase that currently hardcodes that
plugin's machine name — config/`.routing.yml`/`.permissions.yml`/`.schema.yml` machine names
excepted, since YAML can't reference a PHP constant (e.g. a field storage config's `type:
rich_link_item` stays a literal string in YAML).

## Use `StringTranslationTrait`, not the global `t()` function, inside classes

Any class that needs to translate a string uses
`Drupal\Core\StringTranslation\StringTranslationTrait` and calls `$this->t(...)`, instead of
calling the global `t()` function directly.

**Custom-owned strings use a symbolic key, not a literal English sentence, as the msgid.** Use a
key of the form `@<module>.<context>.<identifier>`, with the English and other-language renderings
supplied by `.po` files imported through `drush locale:import`. If the project documents the exact key
format and the `.po` mechanism in an ADR (`DOCS_ADR_DIR`), follow it. This only applies to strings the
project owns the wording of; a core/contrib string keeps using the literal upstream English sentence as
its msgid.

**An entity type's `label_count` follows the same rule.** `singular` and `plural` hold the keys
`@<module>.<entity>_entity_type.label_count` and `@<module>.<entity>_entity_type.label_count_plural`
(never `@count <literal sentence>`), and the `.po` files declare the pair as one plural entry
(`msgid` / `msgid_plural` / `msgstr[0]` / `msgstr[1]`, with `@count` in each rendering) because core's
`EntityType::getCountLabel()` passes both values to `formatPlural()`. The project keeps a Kernel test
in its global module that fails on any custom entity type declaring a literal.

**Exception — PHP enums cannot use this trait.** `StringTranslationTrait` declares a property
(`$stringTranslation`), and PHP enums are not allowed to declare properties at all (their only
state is their fixed set of cases) — `use StringTranslationTrait;` inside an `enum` is a fatal
error (`Enum ... cannot include properties`), regardless of whether the enum's case list itself
needs no state. This is a hard PHP language limitation, not a project convention to work around:
an enum method that needs a translatable string (e.g. a `label()` method) calls the global `t()`
function directly instead — this is the one place global `t()` is the correct, not merely
tolerated, choice. See `Drupal\link\LinkTitleVisibility::label()` in core for the same pattern.

**Why**: the global `t()` function always resolves the translation service through
`\Drupal::translation()`, bypassing dependency injection and making the class harder to unit
test in isolation. `StringTranslationTrait` exposes an injectable `$stringTranslation` property
(via `setStringTranslation()`) that a service container or a test can override, while still
falling back to `\Drupal::translation()` when unset — so it costs nothing and is strictly more
testable. Enums can't get this benefit at all (the trait doesn't fit the type), so there's
nothing to trade off there — just use `t()` directly and move on.

**How to apply**: any new or touched class that calls `t()` adds `use StringTranslationTrait;`
and calls `$this->t(...)` instead. Only genuinely procedural code with no enclosing class (e.g.
a `.install` file callback) and enum methods (per the exception above) keep using the global
`t()` function.

## Every symbolic key ships with its `.po` rendering, and the project can render it

A project is always multilingual: whether one language or several are enabled is configuration,
not a design choice. So the translation mechanism the symbolic keys rely on is always in place, and
a key never reaches the UI raw:

- The `locale` and `language` modules are enabled, and English is translatable
  (`locale.settings:translate_english: true`), so the English rendering comes from the `.po` like
  any other language. The ticket that finds them missing enables and sets them, and exports the
  config to `CONFIG_SYNC_DIR` with its own changes.
- Every module that declares a key ships `translations/<langcode>.po` (the path
  `ticket-start-sync.sh` imports) with an entry for that key in every enabled language, `en`
  included: route and menu titles, form labels and messages, permission titles, `label_count`
  pairs.
- The changed `.po` files are imported (`drush locale:import <langcode> <path> --type=custom
  --override=all`, then `drush cim -y`, as the developer rules say) before the ticket is done.
- Order on the ticket that enables them: enable `locale` and `language`, set `translate_english`,
  `drush config:export`, then the `.po` import, then `drush cim -y`. A `cim` before the export
  uninstalls the modules just enabled, since `CONFIG_SYNC_DIR` does not list them yet.

**Why**: a key without a rendering is shown as is (`@module.settings_form.title`) in menus, forms
and messages. Tests rarely see it, since Kernel and Functional tests run without the project's
translations, so the defect only appears when someone opens the page.

**How to apply**: for each key the diff adds or renames, check its entry in each module's `.po`.
After the import, render at least one of the new keys on the real site (open the page, or
`drush php:eval "echo t('@module.context.id');"`) and check that the text shown is not the key.

## Static access to Drupal's global facade (`\Drupal::service()`, `\Drupal::config()`, etc.) is a fallback, not a default

Constructor injection is the default way for any injectable service/class to reach its
dependencies, per the project's "prefer services over procedural code, use dependency injection
whenever possible". Static access through the `\Drupal` facade is acceptable only in contexts
where DI genuinely isn't available: a `public static` method (e.g. an `allowedValues()`
callback), or a procedural hook imposed by core (`hook_post_update_NAME()`, `hook_update_N()`).
It is never a substitute for constructor injection inside an injectable class.

**Why**: static facade calls resolve the real global container, which can't be swapped for a
mock in a unit test and hides a class's real dependencies from its constructor signature —
exactly the problem constructor injection solves. Reserving it for contexts where the container
genuinely can't inject a dependency (static methods, core-imposed procedural hooks) keeps the
project's DI-first stance consistent instead of treating static access as a normal alternative.

**How to apply**: inside any class instantiated by the service container, inject dependencies
through the constructor. Reach for `\Drupal::service(...)`/`\Drupal::config(...)` only in a
static method or a procedural hook that core does not let you convert to a DI-managed class.

## Class properties, callable parameters, and return values are natively typed, never typed only via phpdoc

Every declared class property, every method/function parameter (including by-reference ones,
e.g. Drupal's `callback_allowed_values_function()` `&$cacheable`), and every method/function's
return value carries a real PHP type declaration. This includes overriding a method whose
parent/interface declares no return type at all (e.g. `FieldableEntityInterface::baseFieldDefinitions()`)
— PHP's return-type covariance rule lets an override add a type the parent doesn't have (the
reverse of parameter types, which can't be narrowed — see the dedicated rule on that below), so
there is never a reason to leave an override's return untyped just because the parent is. A
`@var`/`@param`/`@return` phpdoc tag documents intent *in addition to* a native type when the
native type alone can't express something useful (a narrower array shape, a union PHPStan
understands better, etc.) — it never stands in as the only place the type is recorded, and
Drupal's own coding standard does not require a `@return` tag to exist at all (it only validates
one if present), so a natively-typed method with no `@return` tag is complete, not incomplete.

**Why**: a phpdoc-only type is a comment, not a language construct — nothing enforces it at
runtime or catches a mismatch at the call site, and IDE/static-analysis tooling has to infer it
rather than read it authoritatively. This is exactly the class of bug a project can't afford
silently: a field, a callback parameter, a config entity property, or a method's return value
drifting from its documented type without any tool ever flagging it.

**How to apply**: any new or touched class property, method/function parameter, or
method/function return value gets a native PHP type matching what its phpdoc already claims (or
would claim) — including config/content entity properties (`protected string $id;`, not
`protected $id;` with a `@var string` comment), by-reference callback parameters (`bool
&$cacheable`, not untyped `&$cacheable`), and return types on overrides even when the
parent/interface method has none (`public static function baseFieldDefinitions(...): array`,
even though `ContentEntityBase`'s own signature has no return type). Do not add a `@return` tag
purely to compensate for a native return type already being present — that's redundant, not
required by the project's coding standard.

## PHP attribute and constructor named arguments follow the target's declaration order

When calling a constructor or a PHP attribute with named arguments (`id: ..., label: ...`, as
used throughout `#[ContentEntityType(...)]`/`#[ConfigEntityType(...)]`), list them in the same
order the target constructor declares its parameters — even though named arguments don't
require any particular order to work correctly.

**Why**: named arguments out of declaration order still execute correctly, but they read as if
the two lists (what you wrote, what the constructor expects) have silently diverged, which is
exactly what IDE tooling (e.g. PhpStorm's "named arguments order does not match parameters
order" inspection) flags — and a genuine divergence (the wrong value under the wrong name) is
easy to miss when the visual order doesn't match the source you'd compare against.

**How to apply**: before adding or reordering a named-argument call to a constructor or
attribute, check the target's parameter declaration order (e.g.
`Drupal\Core\Entity\Attribute\ContentEntityType::__construct()`) and match it.

## Narrowing a weakly-typed value uses `instanceof`, never a phpdoc-only cast

Whenever a value's real static type is narrower than what the language/API gives it — an
overridden method whose parent/interface declares a parameter as untyped or `mixed` (a common
case for framework extension points, e.g.
`Symfony\Component\Validator\ConstraintValidatorInterface::validate(mixed $value, ...)`), or a
local variable assigned from an API that returns a wider type than the call site actually expects
(e.g. `SomeEntityClass::load($id)`, typed `?EntityInterface`/`?static` only via the parent's own
phpdoc, not a native return type) — do not "type" it by adding a `/** @var SpecificType $var
*/` docblock comment above its first use. That is an unenforced annotation, not a real type
check, and drifts silently if the assumption ever stops holding. Add a real `instanceof` guard
immediately (early return, or throw, for the non-matching case) so the narrowing is an actual
runtime check that static analysis can also verify. For an overridden parameter specifically,
PHP's contravariance rules also forbid narrowing the type in the signature itself, making the
runtime guard the only correct option, not just the preferred one.

**Why**: a docblock-only cast tells the IDE and PHPStan to *trust* a claim that nothing verifies
at runtime — if the actual runtime value is ever something else (a different entity type reusing
the same constraint, a bug upstream, a config entity that failed to load), the code silently
calls methods that don't exist on it instead of failing predictably at the guard.

**How to apply**: keep the inherited parameter's real type as declared by the parent/interface
(`mixed $value`, or whatever it is); for a local variable from a weakly-typed API, do not add a
`@var` annotation at all. In both cases, guard with `if (!$value instanceof ExpectedType) {
return; }` (or throw, if reaching this point with the wrong type/NULL indicates a real bug)
immediately after the assignment, before using any `ExpectedType`-specific API — this single
check also replaces a separate `=== NULL` check when NULL is one of the values being excluded.

## An entity type id is always a constant, never a string literal

Wherever PHP code in `src/` or `tests/` names an entity type (`getStorage()`, `Entity::create()`,
an entity type check, a `BundleForm` plugin), it uses a constant. A custom entity type uses its
own `ENTITY_TYPE_ID`. A type that is not custom uses a constant of the project's shared entity-type-id
holder class in its global module (for example `EntityTypeId::USER`); if none exists yet, create it
there. The node family may have two spellings of the same id: `Node::ENTITY_TYPE_ID` in the node
family of modules (where the `Node` bundle-class alias is kept so they do not need the holder) and
`EntityTypeId::NODE` everywhere else. Exempt by definition: YAML (config, routing, services), `.po`
files, Twig, module names (`$modules`, `installSchema()`, `installConfig()`), route parameter names
(`node_type`, `node`), database table names, cache contexts, operation names and config object
names. In a docblock annotation the constant only resolves fully qualified (for example
`@BundleForm(entity_type = \Drupal\<prefix>_node\Entity\Node::ENTITY_TYPE_ID)`, with no `use`
statement for it, which the annotation parser does not follow); PHP attributes accept a normal
`use`.

**Why**: a repeated literal drifts silently (a typo is a runtime error found late), cannot be
found by a reference search, and makes a refactor of the id a grep exercise.

**How to apply**: when a literal entity type id is about to be typed, use the existing constant;
if none exists for that type, add it to the shared holder in the same commit as its first user.
Check a change with a grep for quoted entity type ids under `CUSTOM_MODULES_DIR` and justify
each remaining hit by one of the exemptions above.
