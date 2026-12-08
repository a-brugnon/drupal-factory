# Good practices — testing

Policy for what to automate and at which level. See `README.md` of this directory for the
full index and when to read this file.

## Test what can silently break, not what the framework guarantees

Write a test for project-specific logic that can lose data or break without anyone noticing, for
a user decision that deviates from Drupal's defaults, and for security rules (access, validation
of untrusted input). Do not test framework guarantees, the text of a YAML or config file, UI
details a person checks by hand in the browser (field order, menu presence), or a behavior
already proven at another level.

**Why**: a test that restates a framework guarantee or a config file only breaks when someone
edits the file on purpose, and it costs run time and review time on every later change.

**How to apply**: before adding a test, name the failure it would catch. If the answer is "the
YAML says X" or "Drupal does Y", do not write it.

## One behavior, one test, at the cheapest level

Prefer a Kernel test; use a Functional test only when the behavior lives in the wiring between
the form or route, the request and the services (permission gate, submit handler calling a
service, upload handling); use a real-AJAX Functional test only for an AJAX interaction whose
failure is invisible in a plain submit (for example form-cache or closure state surviving a
rebuild). Never assert the same rule at two levels: logic covered by a Kernel test is not
re-asserted through the form.

**How to apply**: put rules and edge values (boundaries, rejected inputs) in one test for the
rule, not one test per input. Keep a Functional test to the one end-to-end path that proves the
wiring.

## Verify protection and deployment behavior by running it

For behavior that depends on configuration management (a Config Ignore entry, an install
default, an export/import round trip), do not assert on the committed YAML. Check the real
behavior: edit a value, run `drush config:export` then `drush config:import` against a scratch
copy, and confirm the value survives.

## Extend a shared base class instead of copying fixtures

Fixtures and helpers shared by several test classes of a module live in one abstract base class
(or in the shared base classes the project already provides, such as the shared JSON:API resource
Kernel base class). Do not copy-paste setup into each class, and remove a helper once nothing
uses it.

## Every content-type ticket ships test data

A ticket that adds or changes a content type leaves a persistent dataset the back-office checks
can use. Where the project seeds content through a Recipe (under `RECIPES_DIR`), the dataset is
that Recipe, applied and left in place at the end of the work: no teardown of the created content
in the live proofs.

**Why**: a content type with no sample content cannot be checked by hand in the back office, and
tearing the sample down forces the next person to rebuild it.

**How to apply**: ship the dataset in the ticket (the Recipe, where the project uses one), apply it
locally, and leave it; do not add a seed script or a cleanup step to the verification.

## Test translatable messages in the source language too

Test translatable messages in the site's source language too, not only in English: a count 0 uses
the singular plural form of the source-language `.po` file, and a literal in `msgstr[0]` only shows
in that language.

## Enable every module the code under test depends on

A Kernel test, or its base class, lists every module whose services, hooks or entity types the code under test uses. A `Cannot autowire`, `non-existent service` or `You have requested a non-existent service` error at container build names the missing module (for example `jsonapi`, `externalauth`, `file`, `menu_link_content`, `autosave_form`, or a custom module): add it to `$modules` in the base class where one exists, never skip the test.

A deliberate skip (`markTestSkipped()`) states its reason and its removal condition in the message, and a test covers the behavior that is active meanwhile.

## No Throwable, closure or resource in a data provider of a separate-process test

A data provider of a class marked `RunTestsInSeparateProcesses` returns scalars and arrays only. PHPUnit serializes the data set to hand it to the separate process; an exception object carries its trace, which holds `ReflectionClass` arguments when `zend.exception_ignore_args` is 0 (the PHP default, so typically the CI image), and PHP refuses to serialize them (`Serialization of 'ReflectionClass' is not allowed`). Closures and resources are never serializable. The provider returns the data needed to build the object (a message, a class name) and the test method builds it. The project keeps a static scan test over its custom test classes that fails on a `new ...Exception`, a closure as provider data or a resource function in such a provider; if none exists yet, create it. A local runtime that ignores exception arguments hides the fault, so it only shows on CI: reproduce it with a CI-faithful local recipe (documented under `DOCS_DIR` if the project has one).

## Prove a criterion by running it; keep a test only for a silent break

An acceptance criterion is proven by a command run once (curl, drush, `config:status`, a script), with its result recorded in `tasks.md`. A permanent PHPUnit test is written only when it names the silent break it catches; a criterion that only states config is proven by the executed script and gets no test that re-reads the YAML, the `.po` or the CSS.

The project keeps a relevance guard test (Unit) that enforces two cases mechanically: a method that reads a shipped `.yml`, `.po`, `.pot` or `.css` file (`config-read`), and a test method that only asserts discovery or registration (`discovery-only`). Its limits: config read through the config service, a reader reached through a helper of another class, and `assertInstanceOf` or `assertNotNull` on a bare `get()` are not detected, so the review of the test remains the rule. A flagged test that is a real regression guard goes to the guard's `ALLOWLIST` with a written reason (`why`) and an end condition (`until`); a stale entry fails the guard. If the project has no such guard yet, create it.

**Why**: a test that re-reads config breaks only when someone edits the config on purpose, while the criterion is already proven by the run.

**How to apply**: for each planned test write "catches: <the silent break>"; if the answer is "the file says X", record the executed command instead.

## Cross-content-type tests: one parameterised class per rule

A rule that every content type must satisfy (for example: a JSON:API resource is read-only and writes answer 405; the source language of an entity; the translated and shared fields matrix; the alias per bundle) is tested by one parameterised class whose data provider lists the types. A new content type adds a row to the data provider of the existing class, never a new class. Where no such class exists yet for a rule, the existing per-type class is the model, and the shared class replaces the per-type copies when the project consolidates them.

**Why**: a per-type copy of the same assertions multiplies the suite with every content type and says nothing more than the shared rule.

**How to apply**: before writing a test for a new content type, look whether the rule already has a parameterised class; if it does, add a data set row.

## Tests have a lifecycle

A test is deleted when the thing it protects is gone.

- An update hook and its test are deleted together, once the update has run in every environment.
- Dead code leaves with its tests: the subject and its tests go in one commit. For a removed field type, check that no storage of it remains before deleting.

**Why**: a test of removed or one-shot code only keeps run time and review time, and hides which tests still matter.

**How to apply**: when a change removes code or an update hook, grep the tests for the removed symbols and delete them in the same commit.
