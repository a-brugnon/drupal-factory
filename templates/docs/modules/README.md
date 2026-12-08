# Custom Modules

One documentation file per custom Drupal module, using `_template.md` as the starting structure.

A module's documentation splits from a single `docs/modules/<module>.md` file into a
`docs/modules/<module>/README.md` index plus `docs/modules/<module>/<topic>.md` detail files once
**either** the single file would exceed about 500 lines, **or** the module's content spans more than
6 distinct top-level (`##`) topic areas beyond the standing `_template.md` sections. A module under
that threshold stays a single file; a module over it splits by topic (never chronologically by
ticket or fix round).

Every row of the table below links to `<module>.md`. For a split module that file is a short
root-level pointer into `<module>/README.md`.

| Module | Summary |
|--------|---------|
