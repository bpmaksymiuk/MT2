---
name: run-management
description: How to create, validate, resume, and file a thesis-evidence run using tools/wf.py. Use when starting, resuming, or finishing a run.
---

# Run management

All state lives in `runs/<run_id>/`. Commands (`python tools/wf.py ...`):

| Command | Purpose |
|---|---|
| `init "<thesis>" [--max-rounds N] [--max-sources N]` | create workspace + `state.json` |
| `status <run_id>` | round and which artifacts exist (use to resume) |
| `validate <run_id> thesis\|sources\|evidence\|images\|review` | JSON schema + cross-reference checks (hashes, ids, files) |
| `fetch <run_id> S# <url>` | librarian helper: fetch into the library, print sources.json fields |
| `crop <run_id>` | crop + OCR-verify images |
| `check-report <run_id>` | sections, citations, images, reading level |
| `finish <run_id>` | apply review: `complete/`, next round, or `incomplete/` |
| `log <run_id> <stage> <agent> <status> --note` | append to `run_log.jsonl` |

Documents live in the shared `library/` (see `library-search` skill), not in the run folder.
Resume: `status`, then restart at the first missing artifact in the order thesis, sources, evidence, images, report, review.
Rule: only `finish` writes to `complete/` or `incomplete/`, and it will downgrade a "pass" if the automated report check fails.
