# Original language of new content

## Every translatable entity creates new content in the editor's interface language

Every `language.content_settings.*` file of a translatable entity type or bundle uses `default_langcode: current_interface`, never `site_default`. The one exception is `language.content_settings.path_alias.path_alias` (`default_langcode: und`): a path alias is not editorial content and carries no original language.

**Why**: the interface language follows the URL prefix (`/en/...`, `/fr/...`), through the `language-url` negotiation, as long as the project adds no other admin-language negotiation. With `site_default`, an entity created at a prefix other than the site default's is saved with the site default langcode, and the translation overview shows the site default language as the source of content the editor wrote in another language. With `current_interface`, the original language of a new entity is the language of the interface it was created in. Without a language prefix the negotiated language is the site default, so the behavior is unchanged there.

**The langcode widget**: on most content types the `langcode` widget is hidden in the form display, so the editor cannot pick the original language and the setting is the only thing deciding it. On taxonomy terms, media and menu links the widget is a visible `language_select`, preselected from the same setting: it preselects the interface language, and the saved langcode follows the selected option. Do not show the widget on a type that hides it to work around a wrong default; fix the setting.

**How to apply**: when a new translatable entity type or bundle gets its `language.content_settings.*` file, set `default_langcode: current_interface` (with `language_alterable` as the type needs). The project keeps a Kernel test as a drift guard: it fails on any translatable content-settings file that does not use `current_interface` (`path_alias` excepted), so a new entity shipped with `site_default` is caught before merge; if none exists yet, create it in the global module's tests. Config is edited and imported through config management as usual, and a configuration export that rewrites langcodes must never be hand-reset.

## Importers that do not run in the editor's interface

A process that is not tied to the editor's interface language sets the langcode explicitly, so that an "Import now" clicked at a prefixed admin URL cannot change the original language of imported content. An importer pins `langcode` to a constant in its process pipeline, or sets it from each source row. The rule above only governs content created in the back office; an importer that has no row-level language and runs in a request must pin one, never rely on the default of the content settings.
