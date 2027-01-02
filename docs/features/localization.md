# Localization

**Localization**: gettext catalogs per domain under `<plugin>/locales/<lang>/LC_MESSAGES/<domain>.mo` (every language of `xknxeditor.app.languages`; adding and compiling: see "UI Texts" in the root `AGENTS.md`).

UI language: the one chosen in Settings > General (persisted in `app.locale`, switchable at runtime), else that of the program that started the editor (`--language`), else the OS locale.

Device parameter/tab labels are localized from the `.knxprod`'s own translations (`xknxeditor.prod.translate.apply_translations`, language threaded through `catalog.get_application`), in the product language (`languages.product_language`): the UI language until another one is chosen. A product without it shows its own default language, not the UI language.
