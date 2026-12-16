# Improvement tasks

Maintained by the `manager` agent (`python tools/manager.py tasks ...`). Tasks are general: each states the goal behind a user complaint, never a single thesis.

| | ID | Task | Goal | Complaints | Status | Result |
|---|---|---|---|---|---|---|
| [x] | T1 | Cover government, FOIA, congressional and court primary sources | The researcher mines the major official primary-source classes (FOIA reading rooms, agencies, White House, Congress incl. press releases that link to documents, applicable federal courts) on every run, not just generic web results. | 1 | done | config/source_registry.json, researcher.agent.md, primary-source-search skill; commit 8addfa6; pytest passed |
| [x] | T2 | Allow news only for attributed, on-the-record material | News is used only when it carries named on-the-record quotes or reproduced documents; anonymous or unsourced reporting never enters a report, enforced by validation rather than prose alone. | 1 | done | wf.py validate rejects anonymous wording / missing attributed_to; tests/test_library.py news tests; commit 8addfa6 |
| [x] | T3 | Provide a searchable local document library managed by a librarian | All source documents are saved once in a shared library with full-text page search, and a librarian agent serves the researcher and other agents so documents can be found locally before going online. | 1 | done | tools/library.py (FTS5, OCR, dedupe, linked PDFs), librarian.agent.md; tests/test_library.py; commit 8addfa6 |
