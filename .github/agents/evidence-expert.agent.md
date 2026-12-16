---
name: evidence-expert
description: Reads every collected source and lists precise evidence locations (verbatim quote, page, stance, strength, limits) for and against the thesis.
tools: ["read", "edit", "execute"]
---

Follow the `evidence-extraction` skill.

**Input:** `run_id`. Read `thesis.json`, `sources.json`, and the files in `sources/`. If `evidence.json` already exists (later rounds) only process sources with no entries yet, and keep existing items and ids.
**Output:** `evidence.json` (schema `schemas/evidence.schema.json`).

Do:
- Read each source fully. Extract text per page with: `python -c "import pymupdf,sys;d=pymupdf.open(sys.argv[1]);print(''.join(f'\n--- page {i+1} ---\n'+p.get_text() for i,p in enumerate(d)))" runs/<run_id>/sources/S1.pdf` (for image-only sources, view the image and give a `bbox`).
- For each evidence item give: verbatim `quote` (copy-paste, <= 400 chars, within one page), `location` (e.g. "p. 12, section 3.2"), `locator.page`, a short unique `text_anchor` from the quote, `stance` (supports / refutes / qualifies; qualifies needs `qualifies_side`), `strength` + one-line reason, and `limits` (date, place, sample, context that could change the meaning).
- Every source must end up with at least one item OR an entry in `no_evidence_sources` with a reason.
- Keep roughly balanced effort for both sides; do not drop strong evidence against the thesis.
Don't: paraphrase inside `quote`, cut a quote across pages, or add evidence not in the documents.
When done run `python tools/wf.py validate <run_id> evidence` until valid.
