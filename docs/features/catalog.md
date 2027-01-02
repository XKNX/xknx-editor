# Catalog

**Catalog** (`catalog/`):

- **Online catalog** (onlinecatalog.knx.org) — the search looks only in the saved index of all manufacturers (`catalog_refresh_online_index` over MCP; six fetched at the same time) and never uses the network, while the list of one manufacturer is fetched each time (MCP `catalog_online_items` with and without `search`). The filters by market and product language (`filters.py`) are stored; the languages products are downloaded in follow the product language and the editor's, and one set over MCP lasts for the session only.
- A damaged catalog is kept as `catalog.xknxcatalog.damaged` (with a number when there is one already), and the new one is filled from the stored `.knxprod` files in the background (`CatalogService.tend`).
