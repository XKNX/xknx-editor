# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Catalog tools: local product browsing/import and the KNX online catalog.

Local reads touch the catalog SQLAlchemy session and run via ``ctx.run_on_ui``. The online (HTTP)
fetches and the imports (see :mod:`editor_mcp.product_import`) run on the MCP request thread, so a slow
network call or a large product does not freeze the UI frame.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import re
import threading
from dataclasses import asdict
from functools import partial
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote_plus, urlparse

from fastmcp.exceptions import ToolError

from editor_mcp.context import HostPath, McpContext, make_tool
from editor_mcp.parts import check_part, list_part
from editor_mcp.product_import import (
    import_product_files,
    import_products,
    others_may_import,
)
from xknxeditor.app.cache import docs_cache_dir
from xknxeditor.app.doc_links import (
    MANUFACTURER_DOC_DOMAINS as _MANUFACTURER_DOC_DOMAINS,
)
from xknxeditor.app.doc_links import MANUFACTURER_DOMAINS as _MANUFACTURER_DOMAINS
from xknxeditor.app.doc_links import domain_for as _domain_for
from xknxeditor.app.doc_links import open_pdf
from xknxeditor.app.doc_links import resolve_manual_url as _resolve_manual_url
from xknxeditor.app.kept_products import kept_and_shared
from xknxeditor.app.plugins.catalog.search_words import (
    having_words,
    product_search_text,
)
from xknxeditor.prod.vd import is_vd_file
from xknxeditor.proj.core.whole_file import write_whole, write_whole_text

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogItem
    from xknxeditor.catalog import DifferingProgram, ProductSummary
    from xknxeditor.prod.vd import LeftOut

_LOG = logging.getLogger(__name__)

_SLOW = 300.0
# Hits of a search in the online catalog when the client names no limit: a common word finds
# thousands, more than many clients take in one answer.
_ONLINE_SEARCH_LIMIT = 100
_MAX_DOC_BYTES = (
    40 * 1024 * 1024
)  # refuse to pull absurdly large files into the process
# Cap for an inline (base64) .knxprod upload. A single-device knxprod is usually < 1 MB; only large
# manufacturer bundles approach this. Keeps a remote client from streaming an unbounded blob into RAM.
_MAX_PRODUCT_BYTES = 25 * 1024 * 1024
# Documentation file extensions we read as plain text/markdown (besides PDF), e.g. OpenKNX
# Applikationsbeschreibungen hosted as .md in the GitHub module repos.
_TEXT_EXTS = (".md", ".markdown", ".txt")

# _MANUFACTURER_DOMAINS and _domain_for live in xknxeditor.app.doc_links (single source of truth, also
# used by the project "Download PDF manual" button); imported above. _DOC_HOSTS (below) is built from
# the map values plus the extra hosts catalog_docs_fetch is allowed to download from.


def added_products(products: list[ProductSummary]) -> dict[str, Any]:
    """The import result: product refs and each new product version."""
    return {
        "added_refs": sorted({p.product_ref_id for p in products}),
        "added_versions": [
            {
                "product_ref_id": p.product_ref_id,
                "hardware2program_ref_id": p.hardware2program_ref_id,
                "application_id": p.application_id,
                "application_version": p.application_version,
            }
            for p in products
        ],
    }


def _imported(
    added: list[ProductSummary],
    parts: list[LeftOut],
    skipped: list[dict[str, Any]],
    differing: list[DifferingProgram],
) -> dict[str, Any]:
    """The result of an import tool; ``skipped``: the files inside a ZIP not imported."""
    result = with_left_out(added_products(added), parts)
    if skipped:
        result["not_imported"] = skipped
    return with_differing(result, differing)


def with_left_out(result: dict[str, Any], parts: list[LeftOut]) -> dict[str, Any]:
    """``result`` of an import with what the conversion of a product database left out, if
    anything."""
    if parts:
        result["left_out"] = [asdict(part) for part in parts]
    return result


def with_differing(
    result: dict[str, Any], programs: list[DifferingProgram]
) -> dict[str, Any]:
    """``result`` of an import with the hardware programs the catalog has from a project with
    other product data than the file, if any (see :func:`kept_and_shared`)."""
    kept, shared = kept_and_shared(programs)
    if kept:
        result["differs_from_project"] = kept
    if shared:
        result["application_differs_from_project"] = shared
    return result


def _search_url(terms: str, *, site: str | None = None) -> str:
    # DuckDuckGo over Google: no cookie-consent wall (so the link opens straight to results, and an
    # automated client is less likely to be blocked) and it honours the ``site:`` operator, which
    # reliably surfaces the exact KNX device page / manufacturer product page.
    q = f"site:{site} {terms}" if site else terms
    return f"https://duckduckgo.com/?q={quote_plus(q)}"


# Extra documentation hosts beyond the primary manufacturer domains: some makers host manuals under a
# different TLD/portal than their main site, and KNX distributors host application descriptions for
# makers who do not publish direct PDFs themselves. (Subdomains of a listed domain are covered by
# _host_allowed, so e.g. partner.gira.com is already allowed via gira.com.) Verified 2026-09.
_EXTRA_DOC_HOSTS: frozenset[str] = frozenset(
    {
        # manufacturer alternate / documentation domains (subdomains of a map domain, e.g.
        # downloads.jung.de, assets.hager.com, *.feller.ch, *.zennio.com, are already covered)
        # KNX distributor documentation portals
        "futurasmus-knxgroup.org",
        "futurasmus-knxgroup.com",
        "futurasmus-knxgroup.de",
        "futurasmus-knxgroup.es",
        "siblik.com",  # hosts MDT and other application descriptions
        "nevalux.swiss",  # hosts STEINEL and other application descriptions
        "interra-rus.com",  # Interra datasheets/manuals
    }
)

# Hosts of documents the tool itself resolved via catalog_docs (resolve_manual_url). Whatever our own
# best-effort resolver produced is trusted to be fetchable, so catalog_docs_fetch can read it without
# us having to hardcode every manufacturer's alternate/reseller domain. It is NOT an open proxy: only
# hosts the resolver actually returned this session are added (never arbitrary LLM-supplied URLs).
_RESOLVED_DOC_HOSTS: set[str] = set()

# Hosts catalog_docs_fetch may download from: knx.org, the known manufacturer domains, GitHub
# (OpenKNX), and the extra documentation hosts above. An allowlist keeps the server-side fetch a
# documentation tool, not an open SSRF proxy.
_DOC_HOSTS: frozenset[str] = frozenset(
    {"knx.org", "github.com", "raw.githubusercontent.com"}
    | _EXTRA_DOC_HOSTS
    | set(_MANUFACTURER_DOMAINS.values())
    | {domain for domains in _MANUFACTURER_DOC_DOMAINS.values() for domain in domains}
)


def _host_allowed(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in _RESOLVED_DOC_HOSTS:  # a host our own resolver produced this session
        return True
    return any(host == d or host.endswith("." + d) for d in _DOC_HOSTS)


def _normalize_doc_url(url: str) -> str:
    """Rewrite a GitHub ``blob`` (HTML view) URL to its raw-file URL so we fetch the document itself.

    github.com/<owner>/<repo>/blob/<ref>/<path> -> raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>.
    Other URLs are returned unchanged."""
    parsed = urlparse(url)
    if parsed.hostname and parsed.hostname.lower() in ("github.com", "www.github.com"):
        parts = parsed.path.split("/")  # ['', owner, repo, 'blob', ref, ...path]
        if len(parts) >= 6 and parts[3] == "blob":
            raw_path = "/".join([parts[1], parts[2], *parts[4:]])
            return f"https://raw.githubusercontent.com/{raw_path}"
    return url


def _is_text_url(url: str) -> bool:
    """True if the URL points at a markdown/text document (read as text, not parsed as PDF)."""
    return urlparse(url).path.lower().endswith(_TEXT_EXTS)


# Redirects are followed by hand so every hop can be re-checked against the allowlist. Following
# them automatically would make the allowlist a check on the URL we *asked* for rather than the host
# we actually fetch from: any allowlisted site (or one that has been taken over, or simply an open
# redirector) could bounce us to an intranet address or a cloud metadata endpoint, and the body would
# come back to the model as if it were a manufacturer's manual.
_MAX_REDIRECTS = 5


def _http_get(url: str) -> bytes:
    import httpx

    try:
        with httpx.Client(follow_redirects=False, timeout=30.0) as client:
            for _ in range(_MAX_REDIRECTS):
                resp = client.get(url, headers={"User-Agent": "xknx-editor"})
                if resp.next_request is None:
                    resp.raise_for_status()
                    return resp.content
                url = str(
                    resp.next_request.url
                )  # resolved against the current URL by httpx
                if not _host_allowed(url):
                    raise ToolError(
                        f"refusing to follow a redirect to a host that is not allowlisted: {url}"
                    )
            raise ToolError(f"too many redirects while downloading {url}")
    except httpx.HTTPError as exc:
        raise ToolError(f"could not download {url}: {exc}") from exc


# Persistent, on-disk cache of documentation PDFs. Device manuals are a small, stable set of
# important facts, so we keep ALL fetched PDFs (not an LRU): once downloaded, later reads are instant
# and work offline. A per-process byte cache sits on top for hot reuse (outline → find → page).
_MEM_CACHE: dict[str, bytes] = {}
# Two manuals fetched at the same time both change the list of the cached ones.
_index_lock = threading.Lock()


def _docs_cache_dir() -> Path:
    d = docs_cache_dir()
    # Without the folder nothing is kept, which is told when a manual is written.
    with contextlib.suppress(OSError):
        d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_path(url: str) -> Path:
    # Human-recognisable filename (so it can be found by device/manual name) + short hash for
    # uniqueness across hosts/versions.
    base = re.sub(r"[^A-Za-z0-9._-]", "_", url.rsplit("/", 1)[-1]) or "document"
    digest = hashlib.sha1(url.encode()).hexdigest()[:10]
    return _docs_cache_dir() / f"{digest}_{base}"


def _index_path() -> Path:
    return _docs_cache_dir() / "index.json"


def _read_index() -> dict[str, str]:
    """The URL of each cached file by its name; empty when the list is missing or damaged. Raises
    ``OSError`` when it is there and cannot be read."""
    try:
        stored: object = json.loads(_index_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(stored, dict):
        return {}
    entries = cast("dict[str, object]", stored)
    return {name: url for name, url in entries.items() if isinstance(url, str)}


def _list_doc(path: Path, url: str) -> None:
    """Note in the list of the cached files that ``path`` came from ``url``. A list that cannot be
    read or written stays as it is; the file is listed when it is read from the cache again."""
    try:
        with _index_lock:
            index = _read_index()
            if index.get(path.name) == url:
                return
            index[path.name] = url
            write_whole_text(_index_path(), json.dumps(index, indent=2, sort_keys=True))
    except OSError as exc:
        _LOG.warning("The manual %s is not in the list of cached ones: %s", url, exc)


def _download_doc(url: str, refresh: bool = False) -> bytes:
    """Return a documentation file's bytes, cached on disk (allowlisted hosts, size-capped).

    Accepts PDF manuals and markdown/text docs (e.g. OpenKNX Applikationsbeschreibungen on GitHub).
    Downloaded once and kept; ``refresh=True`` forces a re-download (e.g. after a doc update). One
    that cannot be kept (a full disk) is returned all the same."""
    if not _host_allowed(url):
        raise ToolError(
            "url host not allowed; catalog_docs_fetch only downloads from knx.org, known "
            "manufacturer sites or github. Use catalog_docs to get a valid documentation link."
        )
    if not refresh and url in _MEM_CACHE:
        return _MEM_CACHE[url]
    path = _cache_path(url)
    kept = True
    if not refresh and path.exists():
        data = path.read_bytes()
    else:
        data = _http_get(url)
        if len(data) > _MAX_DOC_BYTES:
            raise ToolError(
                f"document is larger than {_MAX_DOC_BYTES // (1024 * 1024)} MB"
            )
        if not (data[:5].startswith(b"%PDF") or _is_text_url(url)):
            raise ToolError(
                "the URL did not return a PDF or a markdown/text document (it may be an HTML page). "
                "Use catalog_docs to find the actual document link, or open the page yourself."
            )
        try:
            write_whole(path, data)
        except OSError as exc:
            _LOG.warning("The manual %s could not be kept: %s", url, exc)
            kept = False
    if kept:
        # Also one that was cached already: the list may have been damaged since.
        _list_doc(path, url)
    _MEM_CACHE[url] = data
    return data


def _pdf_outline(reader: Any) -> list[dict[str, Any]]:
    """Flatten a PDF's bookmark outline into ``{title, page}`` entries (empty if none)."""
    entries: list[dict[str, Any]] = []

    def _walk(items: Any) -> None:
        for item in items:
            if isinstance(item, list):
                _walk(item)
                continue
            try:
                page = reader.get_destination_page_number(item) + 1
                entries.append({"title": str(item.title), "page": page})
            except Exception:
                continue

    try:
        _walk(reader.outline)
    except Exception:
        return []
    return entries


def _markdown_outline(text: str) -> list[dict[str, Any]]:
    """Markdown headings as ``{level, title, line}`` entries — a table of contents for a text doc."""
    entries: list[dict[str, Any]] = []
    for i, line in enumerate(text.splitlines(), start=1):
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            entries.append(
                {"level": len(m.group(1)), "title": m.group(2).strip(), "line": i}
            )
    return entries


def _read_text_doc(
    url: str, data: bytes, find: str | None, max_chars: int
) -> dict[str, Any]:
    """Read a markdown/text doc: heading outline + capped text, or ``find`` line matches."""
    content = data.decode("utf-8", errors="replace")
    result: dict[str, Any] = {
        "url": url,
        "content_type": "text",
        "total_chars": len(content),
    }
    if find:
        needle = find.lower()
        matches = [
            {"line": i, "text": line.strip()[:200]}
            for i, line in enumerate(content.splitlines(), start=1)
            if needle in line.lower()
        ]
        return result | {
            "find": find,
            "match_count": len(matches),
            "matches": matches[:50],
        }
    return result | {
        "outline": _markdown_outline(content),
        "text": content[:max_chars],
        "truncated": len(content) > max_chars,
        "hint": "Text/markdown doc (no pages): use find='term' to locate a keyword, or read the returned text.",
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    catalog = ctx.api.catalog

    @tool("read")
    def catalog_list_products(
        name_contains: str | None = None, manufacturer_contains: str | None = None
    ) -> dict[str, Any]:
        """List local catalog product versions. name_contains searches as the catalog window does:
        each of its words, in any order, has to be in the name, main name, order number, version
        (as "V1.2") or manufacturer of a product, whatever the spaces in those; "mdt akd" finds
        MDT's AKD devices. manufacturer_contains matches a part of the manufacturer name. Both
        filters are case-insensitive. Products that came with an imported project are listed too, when the
        project brought their application program or they need none (a power supply; application_id
        is null then); without a catalog in the project, each product of a hardware is listed with
        each such program of it.
        Returns {items, count}; each item has {product_ref_id, hardware2program_ref_id, name,
        main_name, order_number, application_id, application_version, manufacturer_id,
        manufacturer_name}. name is the one the window shows: in the product language where the
        product file has it, else the main name. main_name is the manufacturer's own, often English,
        whatever the product language is.
        Pass product_ref_id and optional hardware2program_ref_id to project_add_device; pass
        application_id to catalog_get_application. Filter large catalogs to limit the response."""

        mfr = (manufacturer_contains or "").lower()

        def _found() -> list[ProductSummary]:
            listed = catalog.get_products()
            if name_contains:
                listed = having_words(
                    ((product_search_text(p), p) for p in listed), name_contains
                )
            return [p for p in listed if mfr in (p.manufacturer_name or "").lower()]

        products = ctx.run_locked(
            lambda: [
                {
                    "product_ref_id": p.product_ref_id,
                    "hardware2program_ref_id": p.hardware2program_ref_id,
                    "name": p.name,
                    "main_name": p.main_name,
                    "order_number": p.order_number,
                    "application_id": p.application_id,
                    "application_version": p.application_version,
                    "manufacturer_id": p.manufacturer_id,
                    "manufacturer_name": p.manufacturer_name,
                }
                for p in _found()
            ]
        )
        return {"items": products, "count": len(products)}

    @tool("read")
    def catalog_get_application(application_id: str) -> dict[str, Any]:
        """Resolve a catalog application by `application_id` (from a catalog_list_products item's
        `application_id`). Returns {id, name}."""

        def _read() -> dict[str, Any]:
            app = catalog.get_application(application_id)
            if app is None:
                raise KeyError(f"application {application_id!r} not found")
            return {"id": app.id, "name": app.name}

        return ctx.run_locked(_read)

    @tool("read", open_world=True)
    def catalog_docs(
        query: str,
        product_ref_id: str | None = None,
        manufacturer: str | None = None,
    ) -> dict[str, Any]:
        """Find device documentation for a topic such as "dimming curve". Supply product_ref_id
        from catalog_list_products to resolve product details, or pass manufacturer directly.
        Returns {query, manufacturer, order_number, document_url, references, note}; each reference
        has {title, kind, url} and optionally hint.

        document_url is a product-matched documentation link and is null when no match is found.
        Try it with catalog_docs_fetch and check the document's scope and application version;
        use references for manual selection when no document was resolved.
        Read only relevant sections (manuals are often large PDFs). The references are ordered
        best-source-first and are fallbacks for each other (manufacturer site / KNX device database /
        web search); if none is fetchable, ask the user to open a link and paste the relevant section
        rather than guessing. For configuration IDs and allowed values, use
        project_list_parameters/project_list_com_objects."""
        resolved_mfr = manufacturer
        order_number: str | None = None
        product_name: str | None = None
        manufacturer_id: str | None = None
        if product_ref_id:

            def _lookup() -> tuple[str | None, str | None, str | None, str]:
                product = next(
                    (
                        p
                        for p in catalog.get_products()
                        if p.product_ref_id == product_ref_id
                    ),
                    None,
                )
                if product is None:
                    raise ToolError(
                        f"no catalog product {product_ref_id!r}; call catalog_list_products"
                    )
                return (
                    product.manufacturer_name,
                    product.order_number,
                    product.main_name or product.name,
                    product.manufacturer_id,
                )

            resolved_mfr, order_number, product_name, manufacturer_id = ctx.run_locked(
                _lookup
            )

        # Use the GUI resolver on the request thread, outside the project lock.
        document_url = (
            _resolve_manual_url(
                resolved_mfr,
                order_number,
                product_name,
                manufacturer_id=manufacturer_id,
            )
            if (order_number or product_name)
            else None
        )
        if document_url:
            # trust our own resolution so catalog_docs_fetch can read it, whatever host it landed on
            host = urlparse(document_url).hostname
            if host:
                _RESOLVED_DOC_HOSTS.add(host.lower())

        knx_terms = " ".join(t for t in (resolved_mfr, order_number, query) if t)
        web_terms = knx_terms
        domain = _domain_for(resolved_mfr)
        is_openknx = "openknx" in f"{resolved_mfr or ''} {query}".lower()
        references: list[dict[str, str]] = [
            {
                # The KNX device page carries the official DE/EN technical-documentation PDF. We link a
                # search (not the direct PDF): the PDF URL needs the device's catalog-item ref and exact
                # program version, which the catalog's hardware2program_ref_id does not fully carry, so a
                # constructed direct link would risk 404s. The device page is one click from the PDF.
                "title": "KNX device database (official documentation)",
                "kind": "knx_database",
                "url": _search_url(knx_terms, site="knx.org/de/gerate"),
                "hint": "Open the device page: it has the official DE/EN documentation PDF only if the manufacturer uploaded it; if it just links the manufacturer website, use the manufacturer result below.",
            }
        ]
        if domain:
            references.append(
                {
                    "title": f"{resolved_mfr} website",
                    "kind": "manufacturer_site",
                    "url": _search_url(order_number or query, site=domain),
                    "hint": "Product page: Datenblatt (short overview), Funktionsbeschreibung (medium), Technisches Handbuch (large/full). If the exact order number/series is not here, fall back to the KNX device database result above.",
                }
            )
        if domain == "basalte.be":
            references.append(
                {
                    "title": "Basalte World technical documents",
                    "kind": "manufacturer_portal",
                    "url": "https://www.basalte.world/",
                    "hint": "The technical portal requires a partner login. Publicly available PDF links can still be read with catalog_docs_fetch.",
                }
            )
        if is_openknx:
            references.append(
                {
                    "title": "OpenKNX hardware repository",
                    "kind": "openknx",
                    "url": "https://github.com/OpenKNX/OpenKNX/tree/main/Hardware",
                    "hint": "DIY/OpenKNX modules; each hardware folder has its own README/docs.",
                }
            )
            references.append(
                {
                    "title": "OpenKNX org search",
                    "kind": "openknx",
                    "url": f"https://github.com/search?q=org%3AOpenKNX+{quote_plus(query)}&type=code",
                }
            )
        references.append(
            {"title": "Web search", "kind": "web", "url": _search_url(web_terms)}
        )
        return {
            "query": query,
            "manufacturer": resolved_mfr,
            "order_number": order_number,
            "document_url": document_url,
            "references": references,
            "note": (
                "``document_url`` is matched to the product and may be null. Check the document's "
                "scope and application version; it may be a datasheet. Use ``references`` to "
                "select documentation manually when no matching document is available."
            ),
        }

    @tool("write", open_world=True)
    def catalog_docs_fetch(
        url: str,
        page: int | None = None,
        find: str | None = None,
        max_chars: int = 6000,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Read a PDF or text/Markdown manual incrementally using a URL from catalog_docs. Verify
        the device's exact order number and series. GitHub blob URLs become raw-file URLs; downloads
        use allowed documentation hosts. Files are cached on disk; refresh=true downloads again.

        PDF results always include {url, total_pages}, plus:
        - page=N (1-based, takes precedence over find): {page, text, truncated}.
        - find="term": {find, pages}, with matching 1-based page numbers.
        - neither: {outline, hint}; outline entries have {title, page}, or the list is empty.

        Text/Markdown results always include {url, content_type: "text", total_chars}; page is ignored.
        - find="term": adds {find, match_count, matches}; matches has at most 50 {line, text} entries
          with 1-based line numbers and snippets up to 200 characters; match_count counts all matches.
        - no find: adds {outline, text, truncated, hint}; outline entries have {level, title, line}.

        max_chars caps returned page/document text. find is a case-insensitive substring search;
        try German/English terms when needed. Use find when a PDF has no outline. Returns the source
        url for verification; this does not change the project."""
        # max_chars slices the returned text; a negative value would return almost the whole
        # document (Python's text[:negative]). Clamp to a positive value with a hard ceiling.
        max_chars = max(1, min(max_chars, 200_000))
        url = _normalize_doc_url(url)
        data = _download_doc(url, refresh=refresh)
        if not data[:5].startswith(b"%PDF"):
            return _read_text_doc(url, data, find, max_chars)

        with open_pdf(data) as reader:
            total = len(reader.pages)
            result: dict[str, Any] = {"url": url, "total_pages": total}
            if page is not None:
                if not 1 <= page <= total:
                    raise ToolError(f"page {page} out of range (1..{total})")
                text = reader.pages[page - 1].extract_text() or ""
                return result | {
                    "page": page,
                    "text": text[:max_chars],
                    "truncated": len(text) > max_chars,
                }
            if find:
                needle = find.lower()
                pages = [
                    i + 1
                    for i, pg in enumerate(reader.pages)
                    if needle in (pg.extract_text() or "").lower()
                ]
                return result | {"find": find, "pages": pages}
            return result | {
                "outline": _pdf_outline(reader),
                "hint": "Pick a page from the outline and call again with page=N, or find='term' to locate a keyword.",
            }

    @tool("read")
    def catalog_docs_cached() -> dict[str, Any]:
        """List documentation files cached on the editor host. Returns {items, count}; each item has
        {filename, url, size_bytes}. Pass url to catalog_docs_fetch to reuse a PDF or text/Markdown
        file offline without searching or downloading again."""
        try:
            index = _read_index()
        except OSError:
            index = {}
        cache_dir = _docs_cache_dir()
        items: list[dict[str, Any]] = []
        for name, src in sorted(index.items()):
            path = cache_dir / name
            if path.exists():
                items.append(
                    {"filename": name, "url": src, "size_bytes": path.stat().st_size}
                )
        return {"items": items, "count": len(items)}

    @tool("write")
    def catalog_import_product(path: HostPath) -> dict[str, Any]:
        """Import a .knxprod, an older .vd1-.vd5 product database (converted to the same product
        data first; a large database takes minutes), an OpenKNX release ZIP, a KNX product XML, or
        a ZIP with .knxprod and .vd1-.vd5 files inside (as manufacturers hand them out; other files
        in it are ignored), at path on the editor host into the local catalog, keeping existing
        versions. For a file on a remote client, use catalog_import_product_bytes.
        Returns {added_refs, added_versions, left_out?, not_imported?, differs_from_project?,
        application_differs_from_project?}: added_refs lists distinct product refs for added
        versions; each added_versions item has {product_ref_id, hardware2program_ref_id,
        application_id, application_version}. Pass product_ref_id and optional
        hardware2program_ref_id to project_add_device. left_out is only there when parts of a
        product database could not be converted and are missing: each {kind: "program" or "file",
        name, reason, products}; products are those that lack this program, each {product_ref_id,
        name, order_number, manufacturer_name, hardware2program_ref_id}, whose
        hardware2program_ref_id is null when the product was not imported because of it.
        not_imported is only there when files inside a ZIP could not be imported while others were:
        each {name, reason}; it also names an ETS project or another ZIP with products inside,
        which are never unpacked. Nothing imported at all is an error with the reasons.
        differs_from_project is only there when the catalog has products of the file from a
        project with other product data: the list of their hardware2program_ref_id. The catalog
        keeps the data from the project; ask the user whether to use the file's, by
        catalog_delete_product and importing the file again (devices of open and other projects
        then use it).
        application_differs_from_project is only there when products from a project share an
        application program with the file and its content differs: the list of their
        hardware2program_ref_id. Devices with this application program use the version from the
        project or the one from the file; tell the user. Do not delete these products for it: the
        file may not have them, so importing it again would not bring them back. Catalog
        imports are outside project_undo history and do not program devices."""
        source = Path(path)
        differing: list[DifferingProgram] = []
        added, parts, skipped = import_product_files(
            ctx, source, source.name, differing.append
        )
        return _imported(added, parts, skipped, differing)

    @tool("write")
    def catalog_import_product_bytes(filename: str, data_base64: str) -> dict[str, Any]:
        """Import a .knxprod, an older .vd1-.vd5 product database (converted first), an OpenKNX
        release ZIP, or a ZIP with .knxprod and .vd1-.vd5 files inside from a remote client: pass its filename and base64 bytes as data_base64 (decoded size at most 25 MB).
        Prefer catalog_import_product for files on the editor host.
        Returns {added_refs, added_versions, filename, size_bytes, left_out?, not_imported?,
        differs_from_project?, application_differs_from_project?}; filename is sanitized and size_bytes is the decoded size. left_out lists what of a product
        database could not be converted and not_imported the files inside a ZIP that were not
        imported, and differs_from_project and application_differs_from_project the products from
        a project with other product data, as catalog_import_product does. added_refs lists distinct product refs for added versions;
        each added_versions item has {product_ref_id, hardware2program_ref_id, application_id,
        application_version}. Pass product_ref_id and optional hardware2program_ref_id to
        project_add_device. This changes the local catalog, outside project_undo history."""
        try:
            raw = base64.b64decode(data_base64, validate=True)
        except ValueError as exc:
            raise ToolError(f"data_base64 is not valid base64: {exc}") from exc
        if not raw:
            raise ToolError("data_base64 is empty")
        if len(raw) > _MAX_PRODUCT_BYTES:
            raise ToolError(
                f"the product file is larger than {_MAX_PRODUCT_BYTES // (1024 * 1024)} MB"
            )
        if raw[:2] != b"PK":  # .knxprod and .vd1-.vd5 are ZIP archives too
            raise ToolError(
                "data is not a .knxprod or .vd1-.vd5 archive or another ZIP (ZIP signature missing)"
            )
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename.rsplit("/", 1)[-1]) or "upload"
        if not safe.lower().endswith((".knxprod", ".zip")) and not is_vd_file(safe):
            safe += ".knxprod"
        differing: list[DifferingProgram] = []
        added, parts, skipped = import_product_files(ctx, raw, safe, differing.append)
        return {
            **_imported(added, parts, skipped, differing),
            "filename": safe,
            "size_bytes": len(raw),
        }

    @tool("destructive")
    def catalog_delete_product(product_ref_id: str) -> dict[str, Any]:
        """Delete all versions of a local catalog product using product_ref_id from
        catalog_list_products. Other products stay, also ones that share its hardware program.
        Also removes exclusively used programs, hardware, applications, sections, manufacturers
        and stored archives. This is irreversible with project_undo. A product that came with an
        imported project without a catalog leaves the list, but its programs stay while a device of
        the open project uses them; removed_programs then lacks them.
        Returns {product_ref_id, removed_programs, removed_applications, removed_hardware,
        removed_sections, removed_manufacturers, removed_files, affected_devices}. The removed lists
        contain IDs, except removed_files contains filenames. affected_devices counts open-project
        devices that cannot be loaded until the product is reimported; hardware is unchanged."""
        project = ctx.api.project

        def _delete() -> dict[str, Any]:
            needed = project.product_data_in_use()
            plan = catalog.plan_delete_product(product_ref_id, needed=needed)
            if plan is None:
                raise ToolError(
                    f"product {product_ref_id!r} is not in the local catalog"
                )
            affected = project.count_devices_losing_product(plan)
            deletion = catalog.delete_product(product_ref_id, needed=needed)
            if deletion is None:
                raise ToolError(
                    f"product {product_ref_id!r} is not in the local catalog"
                )
            project.forget_deleted_product(deletion)
            return {
                "product_ref_id": product_ref_id,
                "removed_programs": deletion.removed_programs,
                "removed_applications": deletion.removed_applications,
                "removed_hardware": deletion.removed_hardware,
                "removed_sections": deletion.removed_sections,
                "removed_manufacturers": deletion.removed_manufacturers,
                "removed_files": [Path(f).name for f in deletion.removed_files],
                "affected_devices": affected,
            }

        return ctx.run_locked(_delete, timeout=_SLOW)

    @tool("read")
    def catalog_get_product_details(hardware2program_ref_id: str) -> dict[str, Any]:
        """The technical facts of a local catalog product version, using hardware2program_ref_id
        from catalog_list_products. They belong to the hardware program, so they are the same for
        every product that shares it. Returns {hardware2program_ref_id, mask_version, is_secure,
        registration_number, registration_date, mediums}; registration_date is ISO 8601, a value
        the product does not state is null."""

        def _read() -> dict[str, Any]:
            facts = catalog.product_facts(hardware2program_ref_id)
            if facts is None:
                raise ToolError(
                    f"product version {hardware2program_ref_id!r} is not in the local catalog"
                )
            return {
                "hardware2program_ref_id": hardware2program_ref_id,
                "mask_version": facts.mask_version,
                "is_secure": facts.is_secure,
                "registration_number": facts.registration_number,
                "registration_date": (
                    facts.registration_date.isoformat()
                    if facts.registration_date is not None
                    else None
                ),
                "mediums": list(facts.mediums),
            }

        return ctx.run_locked(_read)

    @tool("destructive")
    def catalog_export_knxprod(
        hardware2program_ref_id: str, dest: HostPath, product_ref_id: str | None = None
    ) -> dict[str, Any]:
        """Save a local catalog product version as a .knxprod to the file ``dest`` (a path on the
        editor's machine), using hardware2program_ref_id and product_ref_id from the same
        catalog_list_products item. The archive is the product file the catalog has the product
        from, with only the manufacturer of the product and that of its application program (a
        product imported from a project comes without the project), so it can hold other products
        too.

        Several products can share a hardware program (e.g. the colours of a push button), each
        from a product file of its own. Without product_ref_id, every product the catalog lists for
        the program is exported; when no product file holds them all, they are joined in one, with
        the application program the catalog uses. A product whose file is missing is refused and
        nothing is written; without product_ref_id the error names those that can be exported.
        Product data from a project without a Catalog.xml cannot be exported: the error then says
        so, as the editor does.

        Returns {hardware2program_ref_id, product_ref_id, dest, products}; product_ref_id is the
        one passed, or null. products lists every product version in the written file, each
        {product_ref_id, hardware2program_ref_id, name}; name is null when the local catalog does
        not list that version."""
        from xknxeditor.app.plugins.catalog.export import ExportRefused, export_products
        from xknxeditor.prod.errors import ArchiveError

        program = hardware2program_ref_id

        def _export() -> tuple[bytes, list[dict[str, str | None]]]:
            products = catalog.get_products()
            asked = [
                p
                for p in products
                if p.hardware2program_ref_id == program
                and product_ref_id in (None, p.product_ref_id)
            ]
            if product_ref_id is not None and not asked:
                raise ToolError(
                    f"no catalog product {product_ref_id!r} with product version {program!r}; "
                    "call catalog_list_products"
                )
            if catalog.get_program_source(program) is None:
                raise ToolError(
                    f"no stored .knxprod archive for product version {program!r}"
                )
            try:
                export = export_products(catalog, program, asked)
            except ExportRefused as exc:
                # Only what can be asked for: a file may also hold a product deleted since.
                held = [
                    p.product_ref_id
                    for p in asked
                    if (p.product_ref_id, program) in exc.held
                ]
                if product_ref_id is None and held:
                    raise ToolError(
                        f"{exc}. The stored files of {program!r} hold {', '.join(held)}; pass "
                        "product_ref_id to export one of them"
                    ) from exc
                raise ToolError(str(exc)) from exc
            names = {
                (p.product_ref_id, p.hardware2program_ref_id): p.name for p in products
            }
            return export.data, [
                {
                    "product_ref_id": version[0],
                    "hardware2program_ref_id": version[1],
                    "name": names.get(version),
                }
                for version in sorted(export.versions)
            ]

        try:
            data, held = ctx.run_locked(_export)
        except (OSError, ArchiveError) as exc:
            raise ToolError(
                f"cannot export product version {program!r}: {exc}"
            ) from exc
        try:
            write_whole(dest, data)
        except OSError as exc:
            raise ToolError(f"cannot save {dest!r}: {exc}") from exc
        return {
            "hardware2program_ref_id": program,
            "product_ref_id": product_ref_id,
            "dest": dest,
            "products": held,
        }

    # --- online catalog ---------------------------------------------------

    @tool("read")
    def catalog_online_language() -> dict[str, Any]:
        """Return {language, languages}: the languages online products are downloaded in, the
        editor's language first (e.g. "de-DE"), then its other languages."""
        return {
            "language": catalog.online_language,
            "languages": catalog.online_languages,
        }

    @tool("write")
    def catalog_set_online_language(code: str) -> dict[str, str]:
        """Download online products in code only (such as "de-DE") for the rest of the session,
        instead of the editor's languages. Returns {language}, containing code. This setting is
        outside project_undo history."""
        catalog.set_online_language(code)
        return {"language": code}

    @tool("read", open_world=True)
    def catalog_refresh_online_manufacturers() -> dict[str, Any]:
        """Refresh the online manufacturer list over the network. Returns {items, count}; each item
        has {id, name}. Pass id as manufacturer_id to catalog_online_items."""
        items = [
            {"id": m.id, "name": m.name} for m in catalog.refresh_online_manufacturers()
        ]
        return {"items": items, "count": len(items)}

    def online_index_status() -> dict[str, Any]:
        status = catalog.online_index_status()
        running = catalog.online_index_progress()
        return {
            "manufacturers": status.manufacturers,
            "products": status.products,
            "fetched_at": status.fetched_at,
            "remaining": status.remaining,
            "fetching": None
            if running is None
            else {"done": running[0], "total": running[1]},
        }

    @tool("read")
    def catalog_online_index_status() -> dict[str, Any]:
        """Tell how old and how complete the editor's product index of the online catalog is,
        which the search in the Online tab and the search of catalog_online_items use. Never uses
        the network. Returns {manufacturers, products, fetched_at, remaining, fetching}:
        fetched_at is when its oldest part was fetched (ISO 8601, UTC; null when unknown or never
        fetched), remaining how many manufacturers catalog_refresh_online_index goes on with after
        an unfinished fetch (0 when it was finished), fetching is {done, total} in manufacturers
        while a fetch runs, started here or in the window (0 of 0 while it starts), else null."""
        return online_index_status()

    @tool("write", open_world=True)
    def catalog_refresh_online_index(max_seconds: float = 50.0) -> dict[str, Any]:
        """Fetch the online catalog's manufacturer list and product index, as "Fetch Online
        Catalog" does. A finished index is fetched anew for all manufacturers (about 62 MB, half a
        minute on a fast connection); an unfinished one goes on with the remaining manufacturers.
        Stops after about max_seconds and keeps what was fetched: call again while finished is
        false. While another fetch runs, waits for that one. Returns the values of
        catalog_online_index_status plus {finished, failed}: failed counts the manufacturers that
        could not be fetched, whose old products are kept. This does not change the project."""
        if not max_seconds > 0:
            raise ToolError("max_seconds must be more than 0")
        end = monotonic() + max_seconds
        catalog.refresh_online_manufacturers()
        failed = catalog.build_online_index(
            should_cancel=lambda: monotonic() >= end
        ).failed
        result = online_index_status()
        finished = not result["remaining"] and result["fetching"] is None
        return {**result, "finished": finished, "failed": failed}

    def online_item(item: OnlineCatalogItem) -> dict[str, Any]:
        return {
            "id": item.id,
            "name": item.name,
            "order_number": item.order_number,
            "downloadable": item.downloadable,
            "download_block_reason": item.download_block_reason,
            "application_manufacturer_id": item.application_manufacturer_id,
            "application_number": item.application_number,
            "application_version": item.application_version,
        }

    def online_hit(item: OnlineCatalogItem) -> dict[str, Any]:
        return {
            **online_item(item),
            "manufacturer_id": item.manufacturer_id,
            "manufacturer_name": item.manufacturer_name,
        }

    def missing_in_index(manufacturer_id: int | None) -> str | None:
        """Why a search can lack products the online catalog has, and what to do about it."""
        status = catalog.online_index_status()
        if not status.products:
            return (
                "nothing was searched: the product index of the online catalog was not fetched "
                "yet; fetch it with catalog_refresh_online_index and search again"
            )
        if manufacturer_id is not None and manufacturer_id not in (
            catalog.online_index() or {}
        ):
            return (
                f"the product index does not have manufacturer {manufacturer_id}; check the id "
                "with catalog_refresh_online_manufacturers, or fetch the index with "
                "catalog_refresh_online_index"
            )
        if status.remaining:
            return (
                "the product index is unfinished, so products can be missing or out of date "
                f"(manufacturers still to be fetched: {status.remaining}); go on with "
                "catalog_refresh_online_index"
            )
        return None

    @tool("read", open_world=True)
    def catalog_online_items(
        manufacturer_id: int | None = None,
        search: str | None = None,
        include_hidden: bool = False,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Find products in the online catalog: search over all manufacturers, or list those of
        one. Pass search, manufacturer_id (an id from catalog_refresh_online_manufacturers), or
        both to search only among that manufacturer's products.

        With search the network is never used: it looks in the product index saved by
        catalog_refresh_online_index, as the search of the editor's Online tab does. Each word, in
        any order, has to be in the order number, name (translated ones too), application program
        name or manufacturer name, whatever the case and spaces; "mdt akd" finds MDT's AKD
        devices. The best hits come first. Without search, the manufacturer's current list is
        fetched over the network on every call, also for each part of it.

        Returns {items, count, total}; total counts all products found, count those returned.
        Read a long list in parts with offset and limit; without a limit a search returns at most
        100 products and the list of a manufacturer all of them. Each item has {id, name,
        order_number, downloadable, download_block_reason, application_manufacturer_id,
        application_number, application_version}, with search also manufacturer_id and
        manufacturer_name. download_block_reason is why an item is not downloadable ("requires
        external software", "not offered in any market"), else "". Application fields are
        integers, or null when unknown; version is the raw byte (0x10 = 1.0). Collect id values
        from downloadable items into catalog_item_ids for catalog_download_online_products.

        A search leaves out what the market and language filters of the Online tab hide, and also
        returns hidden: {market, language, both}, how many more hits only the market filter, only
        the language filter, or each of them hides. include_hidden=true returns those hits too and
        leaves the filters as they are. The list of a manufacturer without search always has the
        products of every market and language. note is only there when a search can lack products
        because the index is missing or unfinished, and says what to do."""
        check_part(offset, limit)
        if search is None or not search.strip():
            if manufacturer_id is None:
                raise ToolError(
                    "pass search (words to find in all manufacturers' products), "
                    "manufacturer_id, or both"
                )
            return list_part(
                catalog.online_catalog_items(manufacturer_id),
                offset,
                limit,
                online_item,
            )
        # Before the search: a fetch that ends meanwhile would leave the reason out.
        note = missing_in_index(manufacturer_id)
        hits = catalog.search_online_products(
            search, None, include_hidden, manufacturer_id=manufacturer_id
        )
        result = {
            **list_part(
                hits.items,
                offset,
                _ONLINE_SEARCH_LIMIT if limit is None else limit,
                online_hit,
            ),
            "hidden": asdict(hits.hidden),
        }
        return result if note is None else {**result, "note": note}

    @tool("write", open_world=True)
    def catalog_download_online_products(
        catalog_item_ids: list[str], language_ids: list[str] | None = None
    ) -> dict[str, Any]:
        """Download and import online products into the local catalog. catalog_item_ids must be a
        nonempty list of id values from downloadable catalog_online_items entries. Omitted or empty
        language_ids uses the languages of catalog_online_language; otherwise use codes such as
        "de-DE".
        Returns {added_refs, added_versions, failed?, differs_from_project?,
        application_differs_from_project?}; added_refs lists distinct product refs for added
        versions;
        each added_versions item has {product_ref_id, hardware2program_ref_id, application_id,
        application_version}. Pass product_ref_id and optional hardware2program_ref_id to
        project_add_device. ``failed`` lists the products that could not be downloaded or imported
        while others were, each {catalog_item_id, error}; when none could be, the call fails, with
        the reason per product if they were downloaded one by one. differs_from_project and
        application_differs_from_project list the products from a project with other product data,
        as catalog_import_product does.
        The import is outside project_undo history and does not program devices."""
        if not catalog_item_ids:
            raise ToolError("catalog_item_ids must not be empty")
        from xknxeditor.app.plugins.catalog.online_catalog import (
            OnlineCatalogError,
            OnlineCatalogHTTPError,
        )

        def reason(exc: Exception) -> str:
            if isinstance(exc, OnlineCatalogHTTPError) and exc.not_offered:
                return (
                    "the online catalog offers this product for download in no market "
                    "(NotInAnyMarket); import the manufacturer's .knxprod with "
                    "catalog_import_product instead"
                )
            if isinstance(exc, OnlineCatalogError):
                return str(exc)
            return f"{type(exc).__name__}: {exc}"

        failed: list[dict[str, str]] = []
        differing: list[DifferingProgram] = []

        def on_failure(item_id: str, exc: Exception) -> None:
            failed.append({"catalog_item_id": item_id, "error": reason(exc)})

        try:
            added = import_products(
                ctx,
                lambda: catalog.download_online_products(
                    catalog_item_ids,
                    language_ids or None,
                    on_failure=on_failure,
                    requesting=partial(others_may_import, ctx),
                    differing=differing.append,
                ),
            )
        except Exception as exc:
            # Not when the call timed out or failed after some of the products arrived.
            if len(failed) == len(catalog_item_ids):
                raise ToolError(
                    "none of the products could be downloaded:\n"
                    + "\n".join(f"{f['catalog_item_id']}: {f['error']}" for f in failed)
                ) from exc
            if isinstance(exc, OnlineCatalogError):
                raise ToolError(reason(exc)) from exc
            raise
        result = added_products(added)
        if failed:
            result["failed"] = failed
        return with_differing(result, differing)
