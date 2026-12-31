# Catalog

**Catalog** (`catalog/`):

- Local `.knxprod` import.
- Browse tree with search.
- Add device to project.
- **Online catalog** (onlinecatalog.knx.org) — manufacturer list, per-manufacturer product browse + `.knxprod` download+import, search over the index of all manufacturers (six fetched at the same time; MCP `catalog_online_items` with `search`), country/language combo (persisted).
- A damaged catalog is kept as `catalog.xknxcatalog.damaged`, and the new one is filled from the stored `.knxprod` files in the background (`CatalogService.tend`).
