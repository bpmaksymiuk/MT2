---
name: evidence-cropping
description: Produce verified cropped images of evidence from stored sources and fix failed crops. Use when creating evidence images.
---

# Evidence cropping

`python tools/wf.py crop <run_id>` does the work: finds the quote on the page (full quote, then anchor, then a quote prefix, then `bbox`), crops with context, renders at 2.5x, OCRs it and requires >= 90% of the quote's words (`--threshold`). It retries once with wider margins.

Fixing `crop_failed` (see `error` in `images.json`):
- "text anchor not found": the quote or page is wrong or text is an image -> Evidence Expert gives a corrected `page`/`text_anchor` or a `bbox`.
- "OCR matched only N%": crop is too tight/short or the quote spans a column break -> shorten the quote to one block or provide a `bbox`.
Never edit pixels or mark failures as verified. Alt text: one plain sentence ("A city report page saying the bridge closed on March 3.").
Requires `tesseract` on PATH.
