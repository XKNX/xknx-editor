# Localization

**Localization**: gettext catalogs per domain under `<plugin>/locales/<lang>/LC_MESSAGES/<domain>.po` (every language of `xknxeditor.app.languages`; adding: see "UI Texts" in the root `AGENTS.md`).

Git has no `.mo` files, because it cannot merge them. `xknxeditor.app.translation_files` compiles them with Babel for everyone: the build hooks of the packages (`hatch_build.py`), the desktop app's spec, `docker/Dockerfile`, the root `conftest.py` and an editor started from a checkout. Babel is only a development dependency: what users install brings the compiled files, which `scripts/check_packages.py` checks in CI. They hold a fixed date, so the same texts always give the same file.

UI language: the one chosen in Settings > General (persisted in `app.locale`, switchable at runtime), else that of the program that started the editor (`--language`), else the OS locale.

Device parameter/tab labels are localized from the `.knxprod`'s own translations (`xknxeditor.prod.translate.apply_translations`, language threaded through `catalog.get_application`), in the product language (`languages.product_language`): the UI language until another one is chosen. A product without it shows its own default language, not the UI language.
