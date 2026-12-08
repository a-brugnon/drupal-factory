A module's documentation is either a single file or, once it crosses the split threshold
documented in `docs/modules/README.md`, an index plus topic files plus a root-level pointer file.
`docs/modules/README.md` is the source of truth for the threshold and the split layout, not this
file. Copy the `## Single-file module template` section below to start a new single-file module
doc; copy the `## Split-module index template` section to start a split module's own
`<module>/README.md`; copy the `## Split-module root-pointer template` section to start that same
split module's `docs/modules/<module>.md` root-level pointer file. Delete the section(s) you did
not copy from your new file, and this header note with it.

For an already-split module, its `## Topics` table exists in two places (`<module>/README.md` and
the root `<module>.md` pointer) and both must be updated together whenever a topic is added,
renamed or removed.

## Single-file module template

# <module_name>

## Purpose

<!-- Business justification: what problem this module solves, why it exists. -->

## Provides

<!-- Services, plugins, hooks, routes and Drush commands this module exposes. -->

## Depends on

<!-- Other modules or libraries this module requires to function. -->

## Permissions

<!-- Every permission machine name in MODULE.permissions.yml, with what it actually gates.
     Omit this section entirely if the module defines none. -->

## Governing ADRs

<!-- Links to the ADR files this module implements. Omit if none. -->

## Split-module index template

# <module_name>

<!-- One paragraph max: what this module is, pointing into the Topics table below for detail. -->

## Purpose

## Depends on

## Permissions

## Governing ADRs

## Topics

<!-- One row per topic file under this module's own subdirectory. No "Provides" section here:
     everything a single-file module's "Provides" section would hold is distributed across the
     topic files instead. -->

| Topic | File | Summary |
|-------|------|---------|

## Split-module root-pointer template

# <module_name>

<!-- One-line description: the same sentence as this module's Summary cell in
     docs/modules/README.md. -->

See [`<module>/README.md`](<module>/README.md) for `Purpose`/`Depends on`/`Permissions`/
`Governing ADRs`.

## Topics

<!-- Same table as <module>/README.md, each File link prefixed with `<module>/`. -->

| Topic | File | Summary |
|-------|------|---------|
