# Product Data

**Product data in the project** (`ProjectService._sync_product_data` / `_import_product_data`, core `proj.core.product_data`): the project carries the product data of every device:

- `projects.imported_product_members` (what an imported `.knxproj` brought, kept byte-exact, never rewritten: it can be 1 GB unpacked).
- The table `product_data`, one row per hardware program the imported data does not declare (its subset of the product file as a small ZIP plus the products it has), so adding one never repacks the others.

## Completing It

After each structural change (`_bump`) the missing programs (`missing_programs`, also a row lacking a product a device uses) and their catalog sources are found under the lock (`_product_job`, `program_sources`).

- A background thread reads the files and builds the rows (`read_manufacturer_bundle` + `product_rows`).
- The main thread stores them every frame (`take_product_data`, next to `take_rechecked_devices`; the session is not thread-safe).
- Teardown completes a pending sync inline.

## Opening, Exporting and Removing

Opening a project imports its product data into the catalog when devices use programs the catalog lacks (core `product_archives`: the imported ZIP with `knx_master.xml` appended, the rows merged; the project's or the app's master; `CatalogService.import_project_archive`, project mode).

The `.knxproj` export takes the rows as a source before the catalog's files.

Removed devices keep their data (undo) until Compact Project, which deletes unused rows and prunes the imported data.

## Compact Project

**Compact Project** (File menu, `app/compact.py::_start_compact_analysis`): background analysis, confirm modal (counts, sizes, warning), then removes stored product data no device uses and VACUUMs the file with step progress; not undoable.

Core: `xknxeditor.proj.core.product_prune` + `compact`; export option "Remove unused product data" (persisted, `app.export_remove_unused_products`); MCP `project_compact`.

## KNX Master Data

**KNX master data**: the global mask-version load/unload procedures + manufacturers + DPTs.

NOT bundled (proprietary KNX content); `packages/editor-app/src/xknxeditor/app/master_data.py::load_master` fetches the signed `knx_master.xml` for project/23 from `update.knx.org` on first use and caches it per-user under `config_dir()` (`settings.config_dir()`, platformdirs), reading the cache on later launches.

It is injected into `ConnectionService.master` and threaded to `download`/`preflight` (required for an UNLOAD scope and default/merged procedure styles); `master_xml_bytes()` returns the same bytes to wrap OpenKNX/monolithic product XML on import.

Version + date show in the status bar footer (`STATUS_MASTER_DATA`).

Startup already degrades gracefully when the fetch fails and no cache exists (master unset; UNLOAD download and OpenKNX-URL import report a clear error instead of crashing).
