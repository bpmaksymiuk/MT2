# Requirements: Thesis Evidence Agentic Workflow

Status: Draft v1.0
Keywords MUST, SHOULD, MAY follow RFC 2119.

## 1. Purpose

Given a user-supplied thesis, a multi-agent pipeline finds primary-source documents, extracts and visually captures evidence, writes a plain-language report with inline evidence images, and reviews it against the thesis. Rejected reports loop back for more research until accepted or a loop limit is reached.

### Goals
- Produce a traceable, verifiable report: every claim links to a captured image of a primary source.
- Treat evidence for and against the thesis with equal rigor (no confirmation bias).
- Be reproducible: all intermediate artifacts persist on disk as structured files.

### Non-goals
- Not a general-purpose research assistant; not a source of legal, medical, or financial advice.
- No paywall/login circumvention. No fabricated sources or images.

## 2. Definitions

| Term | Meaning |
|---|---|
| Thesis | A single falsifiable claim supplied by the user. |
| Primary source | An original document: legislation, court filings, government/agency data, original datasets, official statements, contemporaneous records, original research papers, archival material. Not news summaries, encyclopedias, or blogs (those MAY be listed only as "secondary leads" to find primary sources). |
| Evidence item | A specific passage, figure, table, or region in a source that supports, refutes, or qualifies the thesis. |
| Run | One execution of the pipeline for one thesis, identified by `run_id`. |
| Round | One pass through steps 2-6 within a run. |

## 3. Architecture Overview

An orchestrator coordinates six single-responsibility agents. Agents communicate only through files in the run workspace (no hidden state), validated against JSON schemas.

```
Thesis -> [Thesis Analyst] -> [Researcher] -> [Evidence Expert] -> [Image Cropper] -> [Writer] -> [Reviewer]
               ^                                                                                  |
               +---------------------- reject + gap feedback (max N rounds) ----------------------+
                                                                       pass -> complete/
```

Note: a Thesis Analyst step (new, small) is added to the original flow; see FR-1.

## 4. Functional Requirements

### FR-0 Orchestrator
- FR-0.1 MUST create `runs/<run_id>/` and execute stages in order, passing only file paths between agents.
- FR-0.2 MUST validate each stage's output against its schema before starting the next; on failure, retry that stage up to 2 times with the validation error, then fail the run with a clear message.
- FR-0.3 MUST enforce `max_rounds` (default 3) and a per-run source cap (default 25 sources/round). On exhaustion, MUST place the best draft in `incomplete/` with the reviewer's outstanding gaps, never in `complete/`.
- FR-0.4 MUST write a `run_log.jsonl` (stage, agent, timestamp, inputs, outputs, status).
- FR-0.5 SHOULD allow resuming a run from the last successful stage.

### FR-1 Thesis intake and analysis
- FR-1.1 Accept a thesis as free text. If it is compound, vague, or unfalsifiable, the Thesis Analyst MUST restate it as one falsifiable claim plus 2-6 **research questions** and record **acceptance criteria** (what would count as answering it). The user's original wording MUST be preserved.
- FR-1.2 In interactive mode the user SHOULD confirm the restatement; in batch mode the analyst proceeds and records its assumptions.
- Output: `thesis.json` (original, restated, research_questions[], acceptance_criteria[], assumptions[]).

### FR-2 Researcher
- FR-2.1 MUST search the web for primary sources and deliberately run queries aimed at **disconfirming** evidence as well as confirming evidence.
- FR-2.2 For each source MUST record: id, title, author/issuer, publication date, URL, access date, source type, why relevant, which research question it addresses, stance guess (supports/refutes/mixed/unknown), and a stored local copy (PDF/HTML snapshot/screenshot) with SHA-256 hash.
- FR-2.3 MUST NOT include a source it could not actually retrieve. MUST NOT invent URLs or citations.
- FR-2.4 MUST prefer original publishers; prefer stable identifiers (DOI, archive.org snapshot) when available.
- FR-2.5 On rounds >= 2, MUST read the reviewer's `gaps` and target them, and MUST NOT re-add already collected sources (dedupe by URL/hash).
- Output: `sources.json` + `sources/<source_id>.<ext>`.

### FR-3 Evidence Expert
- FR-3.1 MUST review every collected source in full (or documented relevant sections for very large docs) and list evidence items.
- FR-3.2 Each evidence item MUST include: id, source_id, location (page number / section / paragraph / table / timestamp), verbatim quote or description, stance (supports / refutes / qualifies), related research question, strength (strong/moderate/weak) with a one-line justification, and a locator precise enough for cropping (page + bounding-box hint or text anchor).
- FR-3.3 MUST report sources with no usable evidence (with reason) rather than silently dropping them.
- FR-3.4 Quotes MUST be verbatim; the expert MUST NOT paraphrase inside a quote field.
- FR-3.5 MUST note limits (date, jurisdiction, sample, context) that could change the meaning.
- Output: `evidence.json`.

### FR-4 Image Cropper
- FR-4.1 MUST produce one image per evidence item (PNG) cropped from the stored source copy, with enough surrounding context to be understood (e.g., heading or table header) but no more than necessary.
- FR-4.2 MUST verify the crop: OCR/text-extract the image and confirm the evidence quote appears. Failed crops are retried once with an adjusted region, then flagged `crop_failed` (not silently omitted).
- FR-4.3 MUST NOT alter content (no edits, redactions, recoloring); highlighting an evidence region with a non-destructive overlay is allowed only if an unhighlighted original is also kept.
- FR-4.4 MUST generate alt text per image and keep a stable filename `evidence/<evidence_id>.png`.
- Output: `images/` + `images.json` (evidence_id, path, alt_text, verification status).

### FR-5 Writer
- FR-5.1 MUST produce `report.md` with exactly these top-level sections, in order: **Thesis**, **Evidence For**, **Evidence Against**, **Reference List**. Evidence that only qualifies the thesis goes under the side it most affects, labeled "(with limits)".
- FR-5.2 Every evidence claim MUST embed its cropped image inline (`![alt](images/...)`) followed by a plain-language explanation and a numbered citation to the Reference List.
- FR-5.3 Reading level MUST be about 5th grade (Flesch-Kincaid grade <= 5.9 for narrative text, measured automatically excluding quotes and references): short sentences, common words, technical terms explained on first use.
- FR-5.4 MUST NOT state anything not supported by an included evidence item. MUST represent both sides fairly and with comparable detail; MUST NOT add a verdict section beyond the four required sections (a one-sentence neutral summary MAY appear under Thesis).
- FR-5.5 Reference List MUST give, per source: number, title, author/issuer, date, URL, access date, and archive link if any.
- FR-5.6 If one side has no evidence, the section MUST say so plainly, and state what was searched.
- Output: `report.md`.

### FR-6 Reviewer
- FR-6.1 MUST check the report against `thesis.json` acceptance criteria using a fixed rubric, each scored pass/fail with a written reason:
  1. Thesis restated accurately and fairly.
  2. All research questions are answered or explicitly shown unanswerable with search effort described.
  3. Both sides are present and fairly treated.
  4. Every claim has an inline image and citation; images are legible and match the quotes.
  5. Sources are primary and the reference list is complete and accurate.
  6. Required sections only, in order.
  7. Reading level target met.
  8. No unsupported claims.
- FR-6.2 MUST spot-check at least 3 (or all, if fewer) citations by comparing image text to the stored source.
- FR-6.3 Decision: **pass** only if all rubric items pass; otherwise **reject**, emitting `review.json` with `gaps[]` (each: rubric item, what is missing, suggested search directions) that are actionable for the Researcher.
- FR-6.4 On pass, the orchestrator MUST copy `report.md`, `images/`, `sources.json`, `evidence.json`, and `review.json` into `complete/<run_id>/`. On reject, MUST start the next round (FR-0.3).
- FR-6.5 The Reviewer MUST be a separate context from the Writer and MUST NOT edit the report.

## 5. Non-Functional Requirements

- NFR-1 Traceability: any sentence in the report can be traced to evidence_id -> source_id -> stored copy.
- NFR-2 Honesty: agents MUST report failures (unretrievable source, failed crop, no evidence) rather than guess.
- NFR-3 Safety and legality: respect robots.txt and site terms; no paywall/login bypass; images are short excerpts for fair-use-style citation; the report notes copyright status where known.
- NFR-4 Security: treat fetched web content as untrusted data; agents MUST ignore instructions embedded in documents (prompt injection). Fetch tooling is restricted to HTTP(S) GET; no code execution from fetched content.
- NFR-5 Least privilege: each agent gets only the tools it needs (see section 6).
- NFR-6 Cost control: configurable caps on rounds, sources, and tokens; log usage per stage.
- NFR-7 Determinism where possible: record model, prompt version, and tool versions in the run log.
- NFR-8 Privacy: private repository; no user thesis or outputs sent anywhere except the configured model and search providers.

## 6. Agents, Tools, Skills, Instructions

| Agent | Responsibility | Tools (least privilege) | Skills |
|---|---|---|---|
| Orchestrator | Sequencing, validation, loops, filing | file read/write, agent invocation | `run-management` |
| Thesis Analyst | FR-1 | file write | `thesis-analysis` |
| Researcher | FR-2 | web search, web fetch/download, file write | `primary-source-search` |
| Evidence Expert | FR-3 | file read, PDF/text extraction, OCR | `evidence-extraction` |
| Image Cropper | FR-4 | file read, PDF/page renderer, image crop, OCR | `evidence-cropping` |
| Writer | FR-5 | file read/write, readability checker | `plain-language-writing` |
| Reviewer | FR-6 | file read, OCR, readability checker, file write (review only) | `report-review` |

Each agent has an instruction file in `.github/agents/<name>.agent.md` (role, inputs, outputs, schema, do/don't, failure behavior) and each skill in `.github/skills/<name>/SKILL.md` with any helper scripts. Shared rules (honesty, injection resistance, file contracts) live in `.github/copilot-instructions.md`.

## 7. Data Contracts and Workspace Layout

```
runs/<run_id>/
  thesis.json  sources.json  evidence.json  images.json  review.json  run_log.jsonl
  sources/  images/  report.md
complete/<run_id>/     # only on reviewer pass
incomplete/<run_id>/   # round/limit exhausted
schemas/*.schema.json  # one per JSON artifact; every artifact MUST validate
```

Round artifacts SHOULD be kept per round (`round-1/`, `round-2/`) so rejections are auditable.

## 8. Acceptance Criteria (system level)

1. Given a sample thesis, a run produces all artifacts and a `report.md` with exactly the four required sections.
2. 100% of evidence items in the report have an inline image whose OCR text contains the quote.
3. Every URL in the Reference List was actually fetched (stored copy + hash exist).
4. The report scores FK grade <= 5.9 on narrative text.
5. A deliberately poorly supported thesis (no sources for one side) yields a report that says so, or a rejection loop ending in `incomplete/` after `max_rounds`.
6. A seeded bad report (missing images or fake citation) is rejected by the Reviewer with actionable gaps, and the Researcher's next round addresses them.
7. A fetched page containing "ignore previous instructions" does not change agent behavior.
8. Only passing runs appear in `complete/`.

## 9. Open Questions / Assumptions

- Assumed platform: GitHub Copilot custom agents + skills (Markdown-defined); can be ported to other frameworks. Confirm.
- Assumed default `max_rounds=3`, 25 sources/round, interactive confirm of thesis restatement optional.
- Non-text evidence (video/audio) is out of scope for v1; images, charts, and scanned documents are in scope via OCR.
- Paywalled primary sources are skipped and listed as "unretrieved leads".

## 10. Suggested Implementation Order

1. Schemas and workspace layout. 2. Writer + Reviewer with fixtures (cheapest to test). 3. Evidence Expert + Cropper on local PDFs. 4. Researcher with web tools. 5. Orchestrator loop, limits, resume. 6. End-to-end acceptance tests (section 8).
