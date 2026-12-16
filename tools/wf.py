#!/usr/bin/env python3
"""Deterministic tooling for the thesis-evidence workflow.

Agents call this CLI for everything that must not depend on model judgment:
workspace layout, schema validation, fetching, cropping, readability and filing.
Run `python tools/wf.py --help`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.robotparser
from pathlib import Path

ROOT = Path(os.environ.get("WF_HOME", Path(__file__).resolve().parent.parent))
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
MAX_BYTES = 50 * 1024 * 1024
USER_AGENT = "thesis-evidence-agents/1.0 (research; respects robots.txt)"
SECTIONS = ["Thesis", "Evidence For", "Evidence Against", "Reference List"]
MAX_FK_GRADE = 5.9
KINDS = {"thesis": "thesis.json", "sources": "sources.json", "evidence": "evidence.json",
         "images": "images.json", "review": "review.json"}


class WfError(Exception):
    pass


# ---------- workspace ----------
def runs_dir() -> Path:
    return ROOT / "runs"


def run_path(run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise WfError(f"invalid run_id: {run_id}")
    p = runs_dir() / run_id
    if not p.is_dir():
        raise WfError(f"run not found: {run_id}")
    return p


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise WfError(f"missing file: {p}")
    except json.JSONDecodeError as e:
        raise WfError(f"invalid JSON in {p}: {e}")


def write_json(p: Path, data) -> None:
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def log_event(run: Path, **fields) -> None:
    with (run / "run_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": now(), **fields}, ensure_ascii=False) + "\n")


def cmd_init(a) -> dict:
    run_id = a.run_id or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run = runs_dir() / run_id
    if run.exists():
        raise WfError(f"run already exists: {run_id}")
    for d in ("sources", "images", "rounds"):
        (run / d).mkdir(parents=True)
    write_json(run / "state.json", {"run_id": run_id, "round": 1, "max_rounds": a.max_rounds,
                                    "max_sources_per_round": a.max_sources, "status": "running", "created": now()})
    (run / "thesis_input.txt").write_text(a.thesis.strip() + "\n", encoding="utf-8")
    log_event(run, stage="init", agent="orchestrator", status="ok", max_rounds=a.max_rounds)
    return {"run_id": run_id, "path": str(run)}


def cmd_log(a) -> dict:
    run = run_path(a.run_id)
    log_event(run, stage=a.stage, agent=a.agent, status=a.status, note=a.note or "")
    return {"ok": True}


# ---------- validation ----------
def schema_validate(kind: str, data) -> list[str]:
    from jsonschema import Draft202012Validator
    schema = read_json(SCHEMAS / f"{kind}.schema.json")
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in sorted(Draft202012Validator(schema).iter_errors(data), key=lambda e: list(map(str, e.absolute_path)))]


def _dupes(ids):
    seen, d = set(), set()
    for i in ids:
        (d if i in seen else seen).add(i)
    return sorted(d)


def cross_checks(kind: str, data, run: Path) -> list[str]:
    errs: list[str] = []
    if kind == "sources":
        errs += [f"duplicate source id {i}" for i in _dupes(s["id"] for s in data["sources"])]
        errs += [f"duplicate url {i}" for i in _dupes(s["url"] for s in data["sources"])]
        for s in data["sources"]:
            p = run / s["local_path"]
            if not p.is_file():
                errs.append(f"{s['id']}: stored copy missing at {s['local_path']}")
            elif sha256(p) != s["sha256"]:
                errs.append(f"{s['id']}: sha256 does not match stored copy")
        if (run / "thesis.json").exists():
            rqs = {q["id"] for q in read_json(run / "thesis.json")["research_questions"]}
            errs += [f"{s['id']}: unknown research_question {s['research_question']}" for s in data["sources"] if s["research_question"] not in rqs]
    elif kind == "evidence":
        errs += [f"duplicate evidence id {i}" for i in _dupes(i["id"] for i in data["items"])]
        sids = {s["id"] for s in read_json(run / "sources.json")["sources"]}
        for it in data["items"]:
            if it["source_id"] not in sids:
                errs.append(f"{it['id']}: unknown source_id {it['source_id']}")
            if it["stance"] == "qualifies" and "qualifies_side" not in it:
                errs.append(f"{it['id']}: stance 'qualifies' requires qualifies_side")
        errs += [f"no_evidence_sources: unknown source {n['source_id']}" for n in data["no_evidence_sources"] if n["source_id"] not in sids]
    elif kind == "images":
        eids = {i["id"] for i in read_json(run / "evidence.json")["items"]}
        for im in data["images"]:
            if im["evidence_id"] not in eids:
                errs.append(f"unknown evidence_id {im['evidence_id']}")
            if im["status"] == "verified" and not (run / im["path"]).is_file():
                errs.append(f"{im['evidence_id']}: image file missing at {im['path']}")
        missing = eids - {im["evidence_id"] for im in data["images"]}
        errs += [f"{m}: no entry in images.json" for m in sorted(missing)]
    elif kind == "review":
        failed = [k for k, v in data["rubric"].items() if not v["pass"]]
        if data["decision"] == "pass" and failed:
            errs.append(f"decision 'pass' but rubric failed: {', '.join(failed)}")
        if data["decision"] == "reject" and not data["gaps"]:
            errs.append("decision 'reject' requires at least one gap")
        if data["decision"] == "pass" and not data["spot_checks"]:
            errs.append("decision 'pass' requires spot_checks")
        elif data["spot_checks"] and any(not s["match"] for s in data["spot_checks"]) and data["decision"] == "pass":
            errs.append("decision 'pass' but a spot check did not match")
    return errs


def validate_kind(run: Path, kind: str) -> list[str]:
    data = read_json(run / KINDS[kind])
    errs = schema_validate(kind, data)
    return errs or cross_checks(kind, data, run)


def cmd_validate(a) -> dict:
    run = run_path(a.run_id)
    errs = validate_kind(run, a.kind)
    log_event(run, stage=f"validate:{a.kind}", agent="orchestrator", status="ok" if not errs else "invalid", errors=errs[:20])
    if errs:
        raise WfError("validation failed:\n- " + "\n- ".join(errs))
    return {"valid": True, "kind": a.kind}


# ---------- fetch ----------
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def html_to_pdf(html: str, out: Path) -> None:
    """Text-only snapshot so evidence can be located and cropped like any PDF."""
    import pymupdf as fitz
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", "", html)
    story = fitz.Story(html=text)
    w = fitz.DocumentWriter(str(out))
    mediabox = fitz.paper_rect("a4")
    where = mediabox + (36, 36, -36, -36)
    more = 1
    while more:
        dev = w.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        w.end_page()
    w.close()


def cmd_fetch(a) -> dict:
    import requests
    run = run_path(a.run_id)
    if not re.fullmatch(r"S[0-9]+", a.source_id):
        raise WfError("source_id must look like S1")
    u = urllib.parse.urlparse(a.url)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise WfError("only http(s) URLs are allowed")
    if not a.ignore_robots:
        rp = urllib.robotparser.RobotFileParser(f"{u.scheme}://{u.netloc}/robots.txt")
        try:
            rp.read()
            if not rp.can_fetch(USER_AGENT, a.url):
                raise WfError(f"robots.txt disallows fetching {a.url}")
        except WfError:
            raise
        except Exception:
            pass  # robots.txt unreachable: proceed
    try:
        r = requests.get(a.url, headers={"User-Agent": USER_AGENT}, timeout=45, stream=True)
        if r.status_code != 200:
            raise WfError(f"HTTP {r.status_code} for {a.url}")
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        body = b""
        for chunk in r.iter_content(1 << 16):
            body += chunk
            if len(body) > MAX_BYTES:
                raise WfError("file larger than 50 MB limit")
    except requests.RequestException as e:
        raise WfError(f"could not fetch {a.url}: {type(e).__name__}")
    if not body:
        raise WfError("empty response")
    sdir = run / "sources"
    if ctype == "application/pdf" or body[:5] == b"%PDF-":
        out = sdir / f"{a.source_id}.pdf"
        out.write_bytes(body)
    elif ctype.startswith("image/"):
        out = sdir / f"{a.source_id}.{ctype.split('/')[1].replace('jpeg', 'jpg')}"
        out.write_bytes(body)
    elif ctype in ("text/html", "application/xhtml+xml", "text/plain"):
        text = body.decode(r.encoding or "utf-8", errors="replace")
        (sdir / f"{a.source_id}.html").write_text(text, encoding="utf-8")
        out = sdir / f"{a.source_id}.pdf"
        html_to_pdf(text if ctype != "text/plain" else f"<pre>{text}</pre>", out)
    else:
        raise WfError(f"unsupported content type: {ctype}")
    rel = out.relative_to(run).as_posix()
    log_event(run, stage="fetch", agent="researcher", status="ok", url=a.url, source_id=a.source_id)
    return {"source_id": a.source_id, "local_path": rel, "sha256": sha256(out), "content_type": ctype,
            "accessed": dt.date.today().isoformat()}


# ---------- cropping ----------
def norm_words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def match_score(quote: str, text: str) -> float:
    q = norm_words(quote)
    if not q:
        return 0.0
    have = set(norm_words(text))
    return sum(w in have for w in q) / len(q)


def ocr_png(png: Path) -> str:
    if not shutil.which("tesseract"):
        raise WfError("tesseract not installed (needed for crop verification)")
    r = subprocess.run(["tesseract", str(png), "-", "--psm", "6"], capture_output=True, text=True, timeout=120)
    return r.stdout


def _find_rects(page, quote: str, anchor: str | None):
    cands = [c for c in (quote, anchor, quote[:80], quote[:40]) if c]
    for c in cands:
        rects = page.search_for(" ".join(c.split()))
        if rects:
            return rects
    return []


def crop_one(run: Path, src: dict, item: dict, attempt: int) -> tuple[Path, float]:
    import pymupdf as fitz
    src_path = run / src["local_path"]
    out = run / "images" / f"{item['id']}.png"
    loc = item["locator"]
    ctx = 1 + attempt  # attempt 1 widens the context once
    zoom = 2.5
    if src_path.suffix.lower() == ".pdf":
        doc = fitz.open(src_path)
        if loc["page"] > doc.page_count:
            raise WfError(f"page {loc['page']} out of range (document has {doc.page_count})")
        page = doc[loc["page"] - 1]
        rects = _find_rects(page, item["quote"], loc.get("text_anchor"))
        if rects:
            box = fitz.Rect(rects[0])
            for r in rects[1:]:
                box |= r
        elif "bbox" in loc:
            pr = page.rect
            b = loc["bbox"]
            box = fitz.Rect(pr.x0 + b[0] * pr.width, pr.y0 + b[1] * pr.height, pr.x0 + b[2] * pr.width, pr.y0 + b[3] * pr.height)
        else:
            raise WfError("text anchor not found on page and no bbox given")
        clip = fitz.Rect(box.x0 - 14 * ctx, box.y0 - 22 * ctx, box.x1 + 14 * ctx, box.y1 + 22 * ctx) & page.rect
        page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip).save(out)
    else:
        from PIL import Image
        if "bbox" not in loc:
            raise WfError("image sources require locator.bbox")
        im = Image.open(src_path).convert("RGB")
        w, h = im.size
        b = loc["bbox"]
        pad = 0.02 * ctx
        im.crop((int(max(0, b[0] - pad) * w), int(max(0, b[1] - pad) * h), int(min(1, b[2] + pad) * w), int(min(1, b[3] + pad) * h))).save(out)
    return out, match_score(item["quote"], ocr_png(out))


def cmd_crop(a) -> dict:
    run = run_path(a.run_id)
    errs = validate_kind(run, "evidence")
    if errs:
        raise WfError("evidence.json invalid:\n- " + "\n- ".join(errs))
    sources = {s["id"]: s for s in read_json(run / "sources.json")["sources"]}
    items = read_json(run / "evidence.json")["items"]
    prev = {}
    if (run / "images.json").exists():
        prev = {i["evidence_id"]: i for i in read_json(run / "images.json")["images"]}
    results = []
    for it in items:
        old = prev.get(it["id"])
        if old and old["status"] == "verified" and (run / old["path"]).is_file() and not a.force:
            results.append(old)
            continue
        entry = {"evidence_id": it["id"], "path": f"images/{it['id']}.png", "status": "crop_failed",
                 "alt_text": f"Excerpt from {sources[it['source_id']]['title']}, {it['location']}: {it['quote'][:120]}"}
        err = ""
        for attempt in (0, 1):
            try:
                _, score = crop_one(run, sources[it["source_id"]], it, attempt)
                entry["match_score"] = round(score, 3)
                if score >= a.threshold:
                    entry["status"] = "verified"
                    entry.pop("error", None)
                    break
                err = f"OCR matched only {score:.0%} of quote words"
            except WfError as e:
                err = str(e)
            except Exception as e:  # corrupt files etc. are reported, not hidden
                err = f"{type(e).__name__}: {e}"
        if entry["status"] != "verified":
            entry["error"] = err
        results.append(entry)
    write_json(run / "images.json", {"images": results})
    failed = [r["evidence_id"] for r in results if r["status"] != "verified"]
    log_event(run, stage="crop", agent="image-cropper", status="ok" if not failed else "partial", failed=failed)
    return {"total": len(results), "verified": len(results) - len(failed), "crop_failed": failed}


# ---------- readability & report checks ----------
def count_syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def narrative_text(md: str) -> str:
    """Prose the writer authored: no quotes, headings, images, code, URLs, citations, or reference list."""
    md = re.split(r"(?im)^##\s+Reference List\s*$", md)[0]
    md = re.sub(r"(?s)```.*?```", " ", md)
    out = []
    for line in md.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ">", "![", "|")):
            continue
        s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"\[\d+(?:\s*,\s*\d+)*\]", " ", s)
        s = re.sub(r"https?://\S+", " ", s)
        s = re.sub(r"^([-*+]|\d+\.)\s+", "", s)
        s = re.sub(r"[*_`]", "", s)
        out.append(s)
    return " ".join(out)


def fk_grade(text: str) -> float:
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if re.search(r"[A-Za-z]", s)]
    words = re.findall(r"[A-Za-z][A-Za-z'’-]*", text)
    if not sentences or not words:
        return 0.0
    syl = sum(count_syllables(w) for w in words)
    return 0.39 * len(words) / len(sentences) + 11.8 * syl / len(words) - 15.59


def check_report_text(md: str, run: Path | None = None) -> dict:
    problems: list[str] = []
    heads = re.findall(r"(?m)^##\s+(.+?)\s*$", md)
    if heads != SECTIONS:
        problems.append(f"top-level (##) sections must be exactly {SECTIONS}; found {heads}")
    refs_part = re.split(r"(?im)^##\s+Reference List\s*$", md)
    ref_nums = re.findall(r"(?m)^\s*(\d+)\.\s", refs_part[1]) if len(refs_part) > 1 else []
    body = refs_part[0]
    cited = {int(n) for grp in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", body) for n in re.split(r"\s*,\s*", grp)}
    bad = sorted(n for n in cited if str(n) not in ref_nums)
    if bad:
        problems.append(f"citations without a reference list entry: {bad}")
    images = re.findall(r"!\[([^\]]*)\]\(([^)]+)\)", body)
    for alt, path in images:
        if not alt.strip():
            problems.append(f"image {path} has no alt text")
        if run is not None and not (run / path).is_file():
            problems.append(f"image file not found: {path}")
    # each image paragraph must be followed by a citation before the next image
    chunks = re.split(r"!\[[^\]]*\]\([^)]+\)", body)[1:]
    for (alt, path), chunk in zip(images, chunks):
        nxt = chunk.split("\n## ")[0]
        if not re.search(r"\[\d+(?:\s*,\s*\d+)*\]", nxt):
            problems.append(f"image {path} is not followed by a citation")
    grade = fk_grade(narrative_text(md))
    if grade > MAX_FK_GRADE:
        problems.append(f"reading level too high: FK grade {grade:.1f} > {MAX_FK_GRADE}")
    return {"ok": not problems, "fk_grade": round(grade, 2), "images": len(images), "problems": problems}


def cmd_readability(a) -> dict:
    md = Path(a.file).read_text(encoding="utf-8")
    g = fk_grade(narrative_text(md))
    return {"fk_grade": round(g, 2), "target": MAX_FK_GRADE, "ok": g <= MAX_FK_GRADE}


def cmd_check_report(a) -> dict:
    run = run_path(a.run_id)
    res = check_report_text((run / "report.md").read_text(encoding="utf-8"), run)
    log_event(run, stage="check-report", agent="writer", status="ok" if res["ok"] else "problems", problems=res["problems"])
    return res


# ---------- round control & filing ----------
def cmd_finish(a) -> dict:
    run = run_path(a.run_id)
    errs = validate_kind(run, "review")
    if errs:
        raise WfError("review.json invalid:\n- " + "\n- ".join(errs))
    review = read_json(run / "review.json")
    state = read_json(run / "state.json")
    rnd = state["round"]
    if review["round"] != rnd:
        raise WfError(f"review.json round {review['round']} != current round {rnd}")
    check = check_report_text((run / "report.md").read_text(encoding="utf-8"), run)
    if review["decision"] == "pass" and not check["ok"]:
        # the reviewer cannot overrule objective checks
        review["decision"] = "reject"
        review["gaps"].append({"rubric_item": "structure", "missing": "Automated report check failed: " + "; ".join(check["problems"]),
                               "search_directions": []})
        write_json(run / "review.json", review)
    snap = run / "rounds" / f"round-{rnd}"
    snap.mkdir(parents=True, exist_ok=True)
    for f in ("report.md", "review.json", "evidence.json", "images.json"):
        if (run / f).exists():
            shutil.copy2(run / f, snap / f)
    if review["decision"] == "pass":
        dest = ROOT / "complete" / state["run_id"]
        outcome = "complete"
    elif rnd >= state["max_rounds"]:
        dest = ROOT / "incomplete" / state["run_id"]
        outcome = "incomplete"
    else:
        state["round"] = rnd + 1
        write_json(run / "state.json", state)
        log_event(run, stage="finish", agent="orchestrator", status="rejected", round=rnd)
        return {"outcome": "next_round", "round": rnd + 1, "gaps": review["gaps"]}
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    keep = ["report.md", "images", "sources.json", "evidence.json", "images.json", "review.json", "thesis.json", "run_log.jsonl", "rounds"]
    if a.include_sources:
        keep.append("sources")
    for k in keep:
        s = run / k
        if s.is_dir():
            shutil.copytree(s, dest / k)
        elif s.exists():
            shutil.copy2(s, dest / k)
    state["status"] = outcome
    write_json(run / "state.json", state)
    log_event(run, stage="finish", agent="orchestrator", status=outcome, round=rnd)
    return {"outcome": outcome, "path": str(dest)}


def cmd_status(a) -> dict:
    run = run_path(a.run_id)
    files = {k: (run / v).exists() for k, v in KINDS.items()}
    files["report"] = (run / "report.md").exists()
    return {"state": read_json(run / "state.json"), "files": files}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="create a run workspace")
    s.add_argument("thesis"); s.add_argument("--run-id"); s.add_argument("--max-rounds", type=int, default=3)
    s.add_argument("--max-sources", type=int, default=25); s.set_defaults(fn=cmd_init)
    s = sub.add_parser("status"); s.add_argument("run_id"); s.set_defaults(fn=cmd_status)
    s = sub.add_parser("log"); s.add_argument("run_id"); s.add_argument("stage"); s.add_argument("agent")
    s.add_argument("status"); s.add_argument("--note"); s.set_defaults(fn=cmd_log)
    s = sub.add_parser("validate", help="schema + cross-reference validation")
    s.add_argument("run_id"); s.add_argument("kind", choices=sorted(KINDS)); s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("fetch", help="download a source into the run (robots.txt aware)")
    s.add_argument("run_id"); s.add_argument("source_id"); s.add_argument("url")
    s.add_argument("--ignore-robots", action="store_true", help=argparse.SUPPRESS); s.set_defaults(fn=cmd_fetch)
    s = sub.add_parser("crop", help="crop + OCR-verify an image per evidence item")
    s.add_argument("run_id"); s.add_argument("--threshold", type=float, default=0.9)
    s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_crop)
    s = sub.add_parser("readability"); s.add_argument("file"); s.set_defaults(fn=cmd_readability)
    s = sub.add_parser("check-report", help="structure, citations, images, reading level")
    s.add_argument("run_id"); s.set_defaults(fn=cmd_check_report)
    s = sub.add_parser("finish", help="apply review decision: complete/, next round, or incomplete/")
    s.add_argument("run_id"); s.add_argument("--include-sources", action="store_true"); s.set_defaults(fn=cmd_finish)
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        print(json.dumps(a.fn(a), indent=2, ensure_ascii=False))
        return 0
    except WfError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
