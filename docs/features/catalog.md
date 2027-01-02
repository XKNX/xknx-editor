# Catalog

**Catalog** (`catalog/`):

- **Online catalog** (onlinecatalog.knx.org) — the search looks only in the saved index of all manufacturers (`catalog_refresh_online_index` over MCP; six fetched at the same time) and never uses the network, while the list of one manufacturer is fetched each time (MCP `catalog_online_items` with and without `search`). The filters by market and product language (`filters.py`) are stored; the languages products are downloaded in follow the product language and the editor's, and one set over MCP lasts for the session only.
- A damaged catalog is kept as `catalog.xknxcatalog.damaged` (with a number when there is one already), and the new one is filled from the stored `.knxprod` files in the background (`CatalogService.tend`).

## Search Results

Every user interface:

- Search results must distinguish file and application variants directly in the table: show filename, program number/version, mask version, size and update date alongside name, manufacturer and order numbers. Expose all remaining metadata in selectable details.
- Text search ranks manufacturer matches before incidental matches in hexadecimal application IDs; never let normalization match across adjacent metadata fields.

The table of the built-in interface:

- The columns start with a header-width manufacturer column, then name, order number, a header-width "Version" column, filename, followed by the remaining metadata. Give columns explicit initial widths and change the table ID when an incompatible column layout would otherwise restore unusable saved widths.
- Program versions come as hexadecimal bytes: display them through `application_version_text(int(value, 16))`, keeping the raw value in metadata.
- Reset the table scroll position when the search changes. Size the manufacturer column to its header, not its longest cell.
- Render only visible rows instead of limiting the results; keep clipped table rows a uniform height.
