# Thesis Evidence Agents

An agentic workflow (GitHub Copilot custom agents + skills) that tests a thesis against primary sources and produces a 5th-grade-English report with cropped evidence images inline. Requirements: [Requirements.md](Requirements.md).

```
thesis -> thesis-analyst -> researcher -> evidence-expert -> image-cropper -> writer -> reviewer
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
| `tools/wf.py` | deterministic CLI: init, validate, fetch, crop, check-report, finish |
| `schemas/` | JSON schema per artifact |
| `runs/<run_id>/` | working files per run (git-ignored) |
| `complete/<run_id>/` | reviewer-approved reports only |
| `incomplete/<run_id>/` | round limit reached; contains outstanding gaps |

Design choices: the model does judgment (searching, reading, writing, reviewing); code does everything checkable (schemas, hashes, OCR verification of every image, citation/section checks, reading level, round limits, filing). The reviewer cannot pass a report that fails the automated checks.
