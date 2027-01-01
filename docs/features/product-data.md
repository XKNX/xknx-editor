# Product Data

**Product data in the project** (`ProjectService._sync_product_data` / `_import_product_data`, core `proj.core.product_data`): the project carries the product data of every device:

- `projects.imported_product_members` (what an imported `.knxproj` brought, kept byte-exact, as it can be 1 GB unpacked). Only Compact Project rewrites it, and an export that leaves out manufacturers the ETS version cannot read, that one in its copy of the project (`leave_out_manufacturers`).
- The table `product_data`, one row per hardware program the imported data does not declare, or declares without a product a device uses (its subset of the product file as a small ZIP plus the products it has), so adding one never repacks the others.

## Completing It

After each structural change (`_bump`) the missing programs (`missing_programs`, also a row lacking a product a device uses) and their catalog sources are found under the lock (`_product_job`, `program_sources`, and `product_sources` for a product the catalog has from another file than its program).

- A background thread reads the files and builds the rows (`read_manufacturer_bundle` + `product_rows`).
- The main thread stores them every frame (`take_product_data`, next to `take_rechecked_devices`; the session is not thread-safe).
- Closing the project and Save As complete a pending sync inline (`_finish_product_data`).

## Opening, Exporting and Removing

Opening a project imports its product data into the catalog when devices use programs or products (e.g. another color) the catalog lacks, or whose product file is gone (core `product_archives`: the imported ZIP with `knx_master.xml` appended, the rows merged; the project's or the app's master; `CatalogService.import_project_archive`, project mode).

The `.knxproj` export takes the rows as a source before the catalog's files.

Removed devices keep their data (undo) until Compact Project, which deletes unused rows and prunes the imported data.

## Compact Project

**Compact Project** (File menu, `apps/editor-gui/src/editor_gui/app/compact.py`) analyses in the background, asks, then removes stored product data no device uses and VACUUMs the file; not undoable. When an edit made since the question would remove more than it named, nothing is removed and it asks again (`CompactChanged`). It can be cancelled until it starts writing.

Core: `xknxeditor.proj.core.product_prune` + `compact`; export option "Remove unused product data" (persisted, `app.export_remove_unused_products`); MCP `project_compact` (only analyses unless `dry_run` is false).

## KNX Master Data

**KNX master data**: the global mask-version load/unload procedures + manufacturers + DPTs.

NOT bundled (proprietary KNX content); `packages/editor-app/src/xknxeditor/app/master_data.py::load_master` fetches the signed `knx_master.xml` for project/23 from `update.knx.org` on first use and caches it per user under `settings.config_dir()`. Later starts read the cache. One older than a week (`MASTER_MAX_AGE_SECONDS`) is fetched again, and kept when that fails.

It is injected into `ConnectionService.master` and threaded to `download`/`preflight` (required for an UNLOAD scope and default/merged procedure styles); `master_xml_bytes()` returns the same bytes for product files that come without it (OpenKNX, monolithic product XML, `.vd1`-`.vd5`).

The date in the status bar is that of the cache file, so when it was fetched, not one from the master data.

When the fetch fails and there is no cache, the editor starts without it. What needs it reports a clear error, and `MasterDataLoader` tries again while the editor runs: a few times on its own, when the cache file appears, and when a download needs it.
