# Good practices — prefer the Drupal API over hand-written HTML tags

Coding conventions for producing markup from PHP and Twig. See `README.md` of this directory for
the full index and when to read this file.

## No raw HTML `<form>` tag, every form is built through the Form API

A form is never written as a `<form>` tag, in a Twig template or in a markup string. Every form is
a Drupal form: a class extending `Drupal\Core\Form\FormBase` (or `ConfigFormBase` for a config
form), whose `buildForm()` returns a render array, obtained through the form builder
(`FormBuilderInterface::getForm()`, with the builder injected) and placed in the page's render
array. This holds for a GET form as well as a POST form.

**Why**: the Form API owns what a hand-written tag would have to reimplement or silently drop: the
method and action, the form ID, validation and submission handling, the states of each element,
and the cache metadata of the rendered form. A hand-written `<form>` also bypasses the alter hooks
other modules rely on to extend a form, and puts request-handling logic in a template.

**How to apply**: model the fields as form elements (`select`, `textfield`, `checkboxes`, …) with
`#type`, group them with `container`, `details` or `fieldset`, and end with an `actions` element
holding the `submit` and any reset `link`. For a filter form read from the query string, set
`#method` to `get` on the form. Incorrect: a `<form method="get">` written in a `.html.twig`
template with hand-written `<select>` tags. Correct: a filters form as a `FormBase` subclass,
embedded by the controller through the form builder and passed to the theme hook as a render array.

## Prefer a Drupal API over a hand-written HTML tag wherever one exists for the element

Wherever a Drupal API exists for the element, use it rather than writing the tag by hand. This
means the render element (`#type`) or the theme hook that produces the element, the Form API for
form controls, `Link`/`Url` for links and URLs, `Html` for identifiers and escaping, and core
libraries (`#attached`) for scripts and styles. In PHP, do not use `#type => 'html_tag'` and do not
build markup strings with `#markup`; in Twig, do not hand-write a tag for an element that a render
array or a theme hook already provides.

**Why**: a Drupal API element carries what a string cannot: escaping and XSS filtering, cache
metadata, translation, attribute handling, theme-hook and alter-hook overridability, and
accessibility markup maintained by core (and by the Gin admin theme for back-office pages). A
hand-written tag is fixed markup that none of those layers can reach, and it drifts from core's
markup over time.

**How to apply**: pick the element from the render element list before writing markup. A collapsible
section is `#type => 'details'` with `#open` set, not a `<details>` tag or a `<div>` with custom
toggle script. A group of elements is `#type => 'container'`. A link is `#type => 'link'` with a
`Url` (or a `Link` object), not a string containing an anchor tag. A script or stylesheet is a
library declared in `MODULE.libraries.yml` and attached with `#attached`, not a `<script>` or
`<link>` tag. Incorrect: a `#markup` string holding a `<details>` element and its `<select>`.
Correct: a `details` element whose children are `select` elements.

When the Drupal API genuinely cannot express the element (no render element, theme hook or helper
produces it), the hand-written tag is allowed, and the ticket's `design.md` records that case and
why the API cannot cover it.

## Mark a select for a JS enhancement through the shared helper

Any select that must get a JS enhancement library (a styled multi-select, for example) is marked
through the project's one shared helper for that enhancement, which lives in the shared UI module
(`<prefix>_ui`), never by hand-writing the class name or the library name. The helper offers one
method for a single element, one for a whole element tree with an exclusion list, and one that
attaches the library. If none exists yet, create it in the shared UI module; never re-implement it
per form.

**Why**: the class and library names live in one place, and the tree walk and the exclusion list are
not reimplemented per form.

**How to apply**: for a content-entity form, add a `bundle_form` plugin that registers an
`#after_build` callback calling the helper, so it sees the final element tree. When the form builds
the select element itself, call the helper directly on the element and attach the library through it.
The helper's contract is documented in the shared UI module's file under `DOCS_MODULES_DIR`.
