# Thesis Evidence Agents

An agentic workflow (GitHub Copilot custom agents + skills) that tests a thesis against primary sources and produces a 5th-grade-English report with cropped evidence images inline. Requirements: [Requirements.md](Requirements.md).

```
thesis -> thesis-analyst -> researcher <-> librarian -> evidence-expert -> image-cropper -> writer -> reviewer
                                ^                                                        |
                                +------------- reject + gaps (max_rounds) --------------+
                                                      pass -> complete/<run_id>/
```

## Setup
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
sudo apt-get install tesseract-ocr        # needed to verify crops
.venv/bin/python -m pytest -q             # tooling tests
```

## Run
Agents live in `.github/agents/`, skills in `.github/skills/`, shared rules in `.github/copilot-instructions.md`. Start the orchestrator in Copilot CLI (or select the `orchestrator` agent in VS Code):
```bash
copilot --agent orchestrator -p "Thesis: <your claim>"
```
Optionally say "max 2 rounds, 15 sources per round".

## Layout
| Path | Purpose |
|---|---|
| `tools/wf.py` | deterministic CLI: init, validate, crop, check-report, finish |
| `tools/library.py` | library CLI: search, fetch (with linked PDFs), add, text, list, reindex, classes |
| `tools/manager.py` | manager CLI: general task list (`TASKS.md`), diagram freshness check |
| `docs/sequence-diagram.md` | Mermaid sequence diagram of the agents (kept current by the manager) |
| `TASKS.md` | improvement tasks from user complaints, with status and evidence |
| `config/source_registry.json` | source classes and domains (FOIA rooms, agencies, White House, Congress, courts, news) + query hints |
| `library/` | shared document store with SQLite FTS5 page index (git-ignored contents; rebuild with `reindex`) |
| `schemas/` | JSON schema per artifact |
| `runs/<run_id>/` | working files per run (git-ignored) |
| `complete/<run_id>/` | reviewer-approved reports only |
| `incomplete/<run_id>/` | round limit reached; contains outstanding gaps |

Design choices: the model does judgment (searching, reading, writing, reviewing); code does everything checkable (schemas, hashes, OCR verification of every image, citation/section checks, reading level, round limits, filing). The reviewer cannot pass a report that fails the automated checks.

## The library
The researcher decides what to look for; the librarian searches the library, downloads and catalogs what is missing (OCR for scanned FOIA PDFs, press releases plus their linked documents), and returns doc ids with page-level snippets.
```bash
python tools/library.py search '"improper payments" contractors' --source-class executive_agency
python tools/library.py fetch https://example.house.gov/press/123 --with-linked 10
python tools/library.py text L1a2b3c4d5e6f --page 4
```
News is accepted only for named, on-the-record quotes or reproduced documents; `wf.py validate sources` rejects news with anonymous-source wording or without `attributed_to`.
