# Agent sequence diagram

Documentation of how the agents cooperate on one run. Maintained by the `manager` agent (`python tools/manager.py diagram-check` verifies it lists every agent in `.github/agents/`).

```mermaid
sequenceDiagram
    actor user
    participant orchestrator
    participant thesis-analyst
    participant researcher
    participant librarian
    participant evidence-expert
    participant image-cropper
    participant writer
    participant reviewer
    participant manager
    participant wf as wf (tools/wf.py)
    participant library as library (tools/library.py)

    user->>orchestrator: thesis (+ optional max_rounds, max_sources)
    orchestrator->>wf: init -> runs/run_id, state.json
    orchestrator->>thesis-analyst: run_id
    thesis-analyst-->>orchestrator: thesis.json (validated by wf)

    loop each round until pass or max_rounds
        orchestrator->>researcher: run_id, round (+ review.json gaps if round >= 2)
        researcher->>librarian: FIND query
        librarian->>library: search
        library-->>librarian: pages, snippets
        librarian-->>researcher: found / not_in_library
        opt documents missing
            researcher->>librarian: ACQUIRE / ACQUIRE-LINKED / LOCATE url
            librarian->>library: fetch (robots-aware, OCR, dedupe, index)
            library-->>librarian: library_id, path, pages
            librarian-->>researcher: acquired / failed
        end
        researcher-->>orchestrator: sources.json
        orchestrator->>wf: validate sources

        orchestrator->>evidence-expert: run_id
        evidence-expert->>library: text / search --doc
        evidence-expert-->>orchestrator: evidence.json
        orchestrator->>wf: validate evidence

        orchestrator->>image-cropper: run_id
        image-cropper->>wf: crop (find quote, crop, OCR-verify)
        wf-->>image-cropper: images/, images.json
        opt crop_failed
            orchestrator->>evidence-expert: fix locators for failed ids
            evidence-expert-->>orchestrator: evidence.json (updated)
            orchestrator->>image-cropper: re-crop
        end

        orchestrator->>writer: run_id
        writer->>wf: check-report (sections, citations, images, reading level)
        writer-->>orchestrator: report.md

        orchestrator->>reviewer: run_id, round
        reviewer->>wf: check-report
        reviewer-->>orchestrator: review.json (rubric, spot checks, gaps)

        orchestrator->>wf: finish run_id
        alt pass and automated checks pass
            wf-->>orchestrator: complete/run_id
        else reject and rounds remain
            wf-->>orchestrator: next_round + gaps
        else reject and round limit reached
            wf-->>orchestrator: incomplete/run_id
        end
    end

    orchestrator-->>user: outcome, report path, limitations
    orchestrator->>manager: run filed
    manager->>wf: runs idle? (tasks ready)
    manager->>manager: implement open tasks, update this diagram, mark tasks done
    user->>manager: complaint (any time)
    manager-->>user: general task recorded in TASKS.md
```

Legend: solid arrow = request, dashed = result. `wf` and `library` are deterministic tools, not agents.

<!-- agents-hash: a90eff0b39b40f92 -->
