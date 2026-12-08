# Custom Modules

One documentation file per custom Drupal module, using `_template.md` as the starting structure.

A module's documentation splits from a single `docs/modules/<module>.md` file into a
`docs/modules/<module>/README.md` index plus topic files once the single file would exceed about
500 lines or span more than 6 distinct `##` topic areas beyond the standing sections.

| Module | Summary |
|--------|---------|
| [acme_event](acme_event.md) | The `event` node bundle code: bundle class, event type enum, the public events listing route and its cache invalidation. |
