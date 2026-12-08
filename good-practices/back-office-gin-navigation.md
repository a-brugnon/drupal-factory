# Back-office UX: Gin admin theme and the core Navigation module

Reference for whoever designs or improves an edit page (the `drupal-backoffice-designer` agent reads it
before every design brief). It states how the back office is laid out so a proposal uses what the theme
already does instead of fighting it. Behaviour differs between Gin and Drupal core versions: read the
installed versions (`composer.lock`: `drupal/gin`, `drupal/core`) and the project's theme settings
before relying on a detail below, and treat anything you cannot confirm as "to verify live".

## Gin, the admin theme

- Gin is a contributed admin theme built on Claro. Edit pages are rendered by Drupal's form API; Gin
  restyles them. A design change is a form-display, widget, help-text or small CSS/JS change, never a
  template rewrite.
- Layout of a content edit page: the main column holds the form display's fields; a sticky action bar
  (Save, Preview, Delete) stays reachable while scrolling; a secondary sidebar holds the "meta"
  elements (publication status, authoring information, revision log, URL alias, promotion options)
  for entity types that have them. Do not propose moving a field into that sidebar: its content is
  decided by Gin and core, not by field order.
- Field groups render as horizontal or vertical tabs and collapsible sections. Their structure is
  frozen by the form review loop; design around them.
- Gin themes the standard widgets consistently (text, select, checkbox, autocomplete, date, media
  library, entity browser). Prefer a standard widget with a clear label and help text over a custom
  one; a custom widget is a last resort because it escapes Gin's styling, spacing and dark mode.
- Help text appears under the label or the input depending on the widget; keep it to one or two
  sentences. A long explanation belongs in a field description with a concrete example, not in a
  paragraph.
- Gin has a dark mode, an accent colour and two densities (default and compact), set per user or site.
  Colour is never the only carrier of meaning, and any custom CSS must use Gin's CSS custom properties
  so it follows dark mode and the accent colour; hard-coded colours break them.
- Required fields carry Gin's required marker; do not duplicate it in the label ("(required)").
- Multi-value fields (paragraphs, entity references, links) use the widget's own add/remove/reorder
  controls; Gin styles them as a table or a card list. Check the empty state and the "add" button
  label, which are the first things a novice meets.
- Messages (status, error) show in a banner at the top of the page; validation errors also mark the
  field. Write error text a contributor can act on.

## The core Navigation module

- Navigation is the core module that replaces the classic top toolbar with a vertical sidebar. With it
  enabled, administration links, content shortcuts and the user menu are in that sidebar, and it can
  be collapsed. Gin's own toolbar variants apply only when Navigation is not used; check which one the
  project runs.
- Consequences for an edit page: the sidebar takes horizontal space, so a narrow window loses room for
  multi-column field rows. Design for a 1440 px wide window with the sidebar expanded, and make sure a
  row of several fields on one line still reads at that width.
- The edit page is reached from the content listing or from a shortcut in the sidebar: wording a
  content type's label, and the label of the "add" action, is part of what a novice finds first.
  Propose it as a remark, not as a navigation restructuring.
- Menu structure of the sidebar (what is shown, in what order) is configuration of the administration
  menus, outside an edit page's form display. A designer notes a navigation problem the contributor
  met, in a separate "outside this ticket" list, and does not fold it into the page's changes.

## What this means for a design brief

- Prefer, in order: label, help text, standard widget, field order inside its group, several fields on
  one line, inline creation of a referenced entity, then custom widget or CSS/JS.
- Never propose a change that depends on a Gin version feature you have not confirmed in the installed
  version; write "verify on the live page" next to it.
- Keep custom CSS minimal, scoped to the form, and based on Gin's CSS custom properties.
- Anything that belongs to the theme, the sidebar or the menus goes in the "outside this ticket" list.
