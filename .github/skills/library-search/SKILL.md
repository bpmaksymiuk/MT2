---
name: library-search
description: Operate and search the document library (full-text index over every page of every stored source) with tools/library.py. Use when finding, acquiring, cataloging, or reading source documents.
---

# Library search

All commands print JSON (except `text`). Add `--run <run_id>` to `search`, `fetch`, `add` so the call is logged to `runs/<run_id>/librarian_log.jsonl`.

| Task | Command |
|---|---|
| Search all pages | `python tools/library.py search "improper payments contractors" --limit 10` |
| Exact phrase | `search '"stand down" Benghazi'` |
| Filter | `--source-class federal_court`, `--issuer FBI`, `--after 2019-01-01`, `--before 2021-12-31`, `--doc L123...` |
| Fetch a URL | `fetch <url> [--source-class C --issuer I --date D --title T]` |
| Press release + linked PDFs | `fetch <url> --with-linked 10` |
| Add a local file | `add <path> --url <origin> --issuer I --date D` |
| Catalog record | `get <doc_id>` |
| Read text | `text <doc_id> [--page N]` |
| Inventory | `list [--source-class C]`, `stats` |
| Repair index | `reindex` (files are the source of truth) |

## How search behaves
- Every page is indexed (stemmed words: "payment" matches "payments"). OCR is run automatically on pages with no text layer (scanned FOIA releases); `ocr_pages` in the record says how many.
- Terms are ANDed. If nothing matches, it falls back to OR and returns `"match": "or"` - treat those results as leads, not confirmation.
- Results are ranked per page with a highlighted snippet in `[brackets]`, so you can open the right page directly.
- Query tips: use distinctive nouns, names, document numbers, and quoted phrases; try synonyms and old terminology; search twice with different wordings before concluding "not in library".

## Cataloging quality
- Documents are stored by content hash (`L<12 hex>`), so re-adding the same file is a no-op (`duplicate: true`).
- Fill `--issuer` and `--date` when you know them; filters depend on them. Never guess.
- `source_class` is auto-set from the domain via `config/source_registry.json`; add new domains to that file's `rules` when you meet an important new site, then set it explicitly for the document in hand.
- HTML pages are stored as a text-only PDF snapshot (`document.pdf`) next to the untouched `original.html`; crops and citations use the PDF.
