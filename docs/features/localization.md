# Localization

**Localization**: gettext catalogs per plugin domain under `<plugin>/locales/<lang>/LC_MESSAGES/<domain>.mo` (every language of `xknxeditor.app.languages`; adding and compiling: see "UI Texts" in the root `AGENTS.md`).

UI language auto-detected from OS locale, overridable in Settings > General (persisted in `app.locale`), runtime-switchable.

Device parameter/tab labels are localized from the `.knxprod`'s own translations (`xknxeditor.prod.translate.apply_translations`, language threaded through `catalog.get_application`).
