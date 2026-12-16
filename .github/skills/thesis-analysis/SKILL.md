---
name: thesis-analysis
description: Convert a raw claim into a single falsifiable thesis, research questions, and acceptance criteria. Use at the start of a run.
---

# Thesis analysis

1. Split compound claims ("X and Y") - pick the core claim, put the rest in `assumptions` or as extra research questions.
2. Make it falsifiable: name who/what, where, when, and how much, when the user's text implies it. If a number or period is missing, state the assumption you used.
3. Wording must be neutral (no "obviously", "proves"). Keep the user's `original` untouched.
4. Research questions (2-6, ids `RQ1..`): what would show it is true, what would show it is false, and what conditions limit it. At least one must be answerable "no".
5. Acceptance criteria: observable checks, e.g. "Cites at least one primary source for each research question, or states none was found", "Presents the strongest evidence against the claim".
