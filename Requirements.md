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
| Primary source | An original document: legislation, court filings, government/agency data, original datasets, official statements, contemporaneous records, original research papers, archival material. Encyclopedias and blogs are leads only. News counts only for on-the-record, named quotes or reproduced/linked documents (FR-2.4). |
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
- FR-2.1 MUST search for primary sources and deliberately run queries aimed at **disconfirming** evidence as well as confirming evidence, per research question.
- FR-2.2 MUST cover these source classes (registry: `config/source_registry.json`): FOIA reading rooms (CIA, NSA, FBI Vault, State, etc.); executive agencies (FBI, CIA, NSA, USAID, ...); the White House; congressional committees; House and Senate Republican press releases that link to documents; federal court cases that apply to the thesis.
- FR-2.3 A press release is a source for what was said. The documents it links to MUST be acquired and listed as separate sources; facts MUST be evidenced by those documents.
- FR-2.4 News (Fox News, Just the News, other outlets) MAY be used only when the article contains named, on-the-record quotes or reproduces/links a document. Anonymous, unnamed, or unsourced reporting MUST NOT be used (enforced by `validate`: wording checks, required `attributed_to`).
- FR-2.5 For each source MUST record: id, title, issuer, date, URL, access date, type, source_class, why relevant, research question, stance guess, `library_id`, library path, SHA-256.
- FR-2.6 MUST NOT list a source that is not in the library, or invent URLs/citations. Unretrievable URLs go in `unretrieved` with the reason.
- FR-2.7 On rounds >= 2, MUST read the reviewer's `gaps`, search the library first, then the web, and MUST NOT re-add collected sources.
- FR-2.8 The researcher MUST work through the Librarian (FR-2L) for all library search and retrieval.
- Output: `sources.json`.

### FR-2L Librarian
- FR-2L.1 MUST be the only writer of the **library** (`library/`): a persistent store shared by all runs, with each document kept as received plus a searchable PDF, a catalog record, and a page-level full-text index.
- FR-2L.2 Identical content MUST be stored once (content-hash id `L<hash>`); re-adding is a no-op that reports `duplicate`.
- FR-2L.3 Search MUST be full-text over every page, ranked, with page numbers and snippets, filterable by source class, issuer, date range, and document; scanned pages MUST be OCR'd so they are searchable.
- FR-2L.4 MUST support requests FIND (library only), ACQUIRE (url), ACQUIRE-LINKED (press release plus linked PDFs), and LOCATE (find a described document); MUST reply with found/acquired/failed/not_in_library and log every call to the run (`librarian_log.jsonl`).
- FR-2L.5 MUST respect robots.txt, never bypass paywalls/logins, store only HTTP(S) content up to 50 MB, and never invent metadata.
- FR-2L.6 The index MUST be rebuildable from the stored files (`reindex`).
- FR-2L.7 Other agents (evidence expert, cropper) read documents from the library.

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

### FR-7 Manager
- FR-7.1 MUST maintain `docs/sequence-diagram.md`: a Mermaid sequence diagram of all agents, deterministic tools, artifacts, the researcher-librarian exchange, the round loop and pass/reject outcomes. It MUST list every agent in `.github/agents/` and be refreshed whenever an agent or handoff changes (`manager.py diagram-check`).
- FR-7.2 MUST record each user complaint as a **general** task (capability/behavior for all future runs, not a specific thesis, run or source) in `docs/tasks.json`/`TASKS.md`, keeping the user's words as the complaint; near-duplicates merge. The tool rejects ids and thesis wording.
- FR-7.3 MUST implement open tasks only between runs (no run `running`), oldest first, with tests/docs/diagram updated, and mark a task complete only with verification evidence.
- FR-7.4 The orchestrator MUST invoke the manager after a run is filed; the user MAY invoke it at any time.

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
| Researcher | FR-2 | web search, file write, librarian agent, library read/search | `primary-source-search`, `library-search` |
| Manager | FR-7 | file read/write, task-list CLI, test runner | `project-management` |
| Librarian | FR-2L | web search/fetch, library CLI (search/fetch/add), file read | `library-search` |
| Evidence Expert | FR-3 | file read, PDF/text extraction, OCR | `evidence-extraction` |
| Image Cropper | FR-4 | file read, PDF/page renderer, image crop, OCR | `evidence-cropping` |
| Writer | FR-5 | file read/write, readability checker | `plain-language-writing` |
| Reviewer | FR-6 | file read, OCR, readability checker, file write (review only) | `report-review` |

Each agent has an instruction file in `.github/agents/<name>.agent.md` (role, inputs, outputs, schema, do/don't, failure behavior) and each skill in `.github/skills/<name>/SKILL.md` with any helper scripts. Shared rules (honesty, injection resistance, file contracts) live in `.github/copilot-instructions.md`.

## 7. Data Contracts and Workspace Layout

```
library/               # shared, persistent: docs/<doc_id>/{original.*,document.pdf,meta.json}, index.sqlite (FTS5)
runs/<run_id>/
  thesis.json  sources.json  evidence.json  images.json  review.json  run_log.jsonl
  images/  report.md  librarian_log.jsonl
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
