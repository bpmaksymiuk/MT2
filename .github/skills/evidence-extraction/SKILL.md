---
name: evidence-extraction
description: Locate and record precise, verbatim evidence passages with page locators, stance, strength, and limits. Use when analyzing source documents.
---

# Evidence extraction

For each source, read all pages (`python tools/library.py text <library_id>`; `search "<terms>" --doc <library_id>` to locate passages) (long documents: use contents, search for key terms, and read every relevant section; note any skipped part in `limits`).

An evidence item is one self-contained passage, table row, or figure caption that bears directly on a research question.
- `quote`: exact copy, single page, up to 400 chars. For tables or charts use the caption or row text that is extractable.
- `text_anchor`: 3-10 distinctive words copied from the quote (must be searchable on that page).
- `stance`: supports / refutes / qualifies (+ `qualifies_side`).
- `strength`: strong = direct, official, on point; moderate = indirect or partial; weak = tangential or old.
- `limits`: date, jurisdiction, population, definitions that could change meaning.

Scanned PDFs / images without a text layer: view the page, give `locator.bbox` as fractions `[x0,y0,x1,y1]` and transcribe the quote carefully.
Record sources with nothing useful in `no_evidence_sources`.
Self-check: have you given the strongest opposing evidence the same care as supporting evidence?
