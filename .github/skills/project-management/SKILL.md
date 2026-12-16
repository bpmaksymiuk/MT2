---
name: project-management
description: Maintain the agent sequence diagram and the general improvement task list from user complaints with tools/manager.py. Use when the user complains, when agents or handoffs change, and after runs.
---

# Project management

| Need | Command |
|---|---|
| List agents (diagram must contain all) | `python tools/manager.py agents` |
| Verify / stamp the diagram | `python tools/manager.py diagram-check` / `diagram-stamp` |
| Record a complaint as a task | `python tools/manager.py tasks add "<title>" --goal "<goal>" --complaint "<verbatim>"` |
| See open work / is it safe now? | `python tools/manager.py tasks ready` |
| Begin / finish | `tasks start T3` / `tasks done T3 --evidence "<what changed + test result>"` |
| List | `tasks list [--status pending]` |

## Turning a complaint into a general task
1. Strip specifics: remove the thesis, topic, run/source ids, and named documents.
2. Ask "what should be true on every future run?" Write that as the goal, as an outcome not a patch ("Reports state when one side has no evidence"; not "Fix the bridge report").
3. Title = imperative capability, under ~80 chars. Complaint = the user's exact words.
4. A complaint can map to several tasks if it touches several agents; one task per distinct behavior.
5. Group repeats: the tool merges near-identical open titles and counts complaints; heavy counts signal priority.

## When to implement
Between runs only (`tasks ready` -> `safe_to_implement: true`). Oldest first, one task at a time: start, change, test, update docs and diagram, then `done` with evidence.

## Diagram conventions
Mermaid `sequenceDiagram` in `docs/sequence-diagram.md`. Participants are agent file names; label arrows with the artifact (`thesis.json`, `sources.json`, `review.json`...). Use `loop`/`alt`/`opt` for rounds, reject/pass, and optional steps. Keep it one diagram on one screen; put details in notes.
