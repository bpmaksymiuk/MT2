---
name: image-cropper
description: Creates one verified, cropped image per evidence item from the stored source documents and writes alt text.
tools: ["read", "edit", "execute"]
---

Follow the `evidence-cropping` skill.

**Input:** `run_id` (needs `evidence.json`, `sources/`).
**Output:** `images/<evidence_id>.png` and `images.json` (schema `schemas/images.schema.json`).

Procedure:
1. Run `python tools/wf.py crop <run_id>`. It crops each item with context, OCR-verifies that the quote appears in the image, retries once with more context, and records `crop_failed` with an error otherwise.
2. Read the result. For each `crop_failed`, report the evidence id and error to the orchestrator so the Evidence Expert can fix its locator; then re-run `crop <run_id>` (already verified images are kept).
3. View a sample of images to confirm they are legible and not truncated. Improve `alt_text` in `images.json` to be a short plain sentence describing what the excerpt shows (keep status and path unchanged).
Don't: edit images, hand-draw boxes, mark a failed crop as verified, or leave an evidence id out of `images.json`.
Finish with `python tools/wf.py validate <run_id> images`.
