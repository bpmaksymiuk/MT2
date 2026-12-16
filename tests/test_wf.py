"""End-to-end tests of the deterministic tooling with a synthetic PDF source."""
import json
import shutil
from pathlib import Path

import pymupdf as fitz
import pytest

import tools.library as lib
import tools.wf as wf

QUOTE = "The committee found that the bridge was closed on March 3 for repairs."


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", tmp_path)
    r = wf.cmd_init(type("A", (), {"run_id": "t1", "thesis": "The bridge was closed.", "max_rounds": 2, "max_sources": 25}))
    run = Path(r["path"])
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Official Report", fontsize=20)
    page.insert_text((72, 160), QUOTE, fontsize=14)
    page.insert_text((72, 200), "Other unrelated text sits down here.", fontsize=14)
    pdf = tmp_path / "report.pdf"
    doc.save(pdf)
    meta = lib.add_file(tmp_path, pdf, url="https://example.gov/r.pdf", title="Official Report", issuer="City", date="2020-01-01",
                        source_class="executive_agency")
    wf.write_json(run / "thesis.json", {"original": "o", "restated": "r", "research_questions": [
        {"id": "RQ1", "text": "a"}, {"id": "RQ2", "text": "b"}], "acceptance_criteria": ["x"], "assumptions": []})
    wf.write_json(run / "sources.json", {"sources": [{
        "id": "S1", "title": "Official Report", "issuer": "City", "date": "2020-01-01", "url": "https://example.gov/r.pdf",
        "accessed": "2026-01-01", "type": "government-data", "relevance": "r", "research_question": "RQ1",
        "stance_guess": "supports", "local_path": meta["path"], "sha256": wf.sha256(tmp_path / meta["path"]),
        "library_id": meta["id"], "source_class": "executive_agency"}], "unretrieved": []})
    wf.write_json(run / "evidence.json", {"items": [{
        "id": "E1", "source_id": "S1", "location": "page 1", "quote": QUOTE, "stance": "supports", "research_question": "RQ1",
        "strength": "strong", "strength_reason": "official", "locator": {"page": 1, "text_anchor": "bridge was closed on March 3"},
        "limits": ""}], "no_evidence_sources": []})
    return run


def ns(**kw):
    return type("A", (), kw)


def test_validation_catches_bad_hash_and_ids(env):
    wf.cmd_validate(ns(run_id="t1", kind="sources"))
    s = json.loads((env / "sources.json").read_text())
    s["sources"][0]["sha256"] = "0" * 64
    wf.write_json(env / "sources.json", s)
    with pytest.raises(wf.WfError, match="sha256"):
        wf.cmd_validate(ns(run_id="t1", kind="sources"))


def test_crop_verifies_quote_by_ocr(env):
    if not shutil.which("tesseract"):
        pytest.skip("tesseract missing")
    res = wf.cmd_crop(ns(run_id="t1", threshold=0.9, force=False))
    assert res["verified"] == 1, json.loads((env / "images.json").read_text())
    assert (env / "images" / "E1.png").stat().st_size > 0


def test_crop_failure_is_reported_not_hidden(env):
    e = json.loads((env / "evidence.json").read_text())
    e["items"][0]["locator"] = {"page": 1, "text_anchor": "nonexistent phrase"}
    e["items"][0]["quote"] = "completely different words appear nowhere here"
    wf.write_json(env / "evidence.json", e)
    res = wf.cmd_crop(ns(run_id="t1", threshold=0.9, force=True))
    assert res["crop_failed"] == ["E1"]


GOOD = """# Report

## Thesis

The bridge was closed. We check this.

## Evidence For

![Report page](images/E1.png)

The city says the bridge was shut. It was shut for repairs [1].

## Evidence Against

We found no proof against this claim. We searched city and court sites.

## Reference List

1. Official Report. City. 2020. https://example.gov/r.pdf. Accessed 2026-01-01.
"""


def test_report_checks(env):
    (env / "images" / "E1.png").write_bytes(b"x")
    assert wf.check_report_text(GOOD, env)["ok"], wf.check_report_text(GOOD, env)
    bad = GOOD.replace("## Evidence Against", "## Extra\n\n## Evidence Against").replace("[1]", "[2]")
    probs = wf.check_report_text(bad, env)["problems"]
    assert any("sections" in p for p in probs) and any("[2]" in p for p in probs)


def test_readability_flags_hard_text():
    hard = "Notwithstanding considerable methodological heterogeneity, the aforementioned investigators demonstrated substantial epidemiological correlations."
    assert wf.fk_grade(hard) > 12
    assert wf.fk_grade("The cat sat on the mat. It was a big cat.") < 3


def review(decision, rnd=1, ok=True):
    keys = ["thesis_fair", "questions_answered", "both_sides", "claims_have_images", "sources_primary_and_listed", "structure", "reading_level", "no_unsupported_claims"]
    return {"round": rnd, "decision": decision, "rubric": {k: {"pass": ok, "reason": "r"} for k in keys},
            "spot_checks": [{"evidence_id": "E1", "match": True}],
            "gaps": [] if decision == "pass" else [{"rubric_item": "both_sides", "missing": "m", "search_directions": ["s"]}]}


def test_finish_pass_reject_and_limit(env, tmp_path):
    (env / "images" / "E1.png").write_bytes(b"x")
    (env / "report.md").write_text(GOOD)
    wf.write_json(env / "review.json", review("reject", 1, ok=False))
    out = wf.cmd_finish(ns(run_id="t1", include_sources=False))
    assert out["outcome"] == "next_round" and out["round"] == 2
    wf.write_json(env / "review.json", review("reject", 2, ok=False))
    assert wf.cmd_finish(ns(run_id="t1", include_sources=False))["outcome"] == "incomplete"
    assert not (tmp_path / "complete").exists()


def test_finish_pass_goes_to_complete_only_if_checks_pass(env, tmp_path):
    (env / "images" / "E1.png").write_bytes(b"x")
    (env / "report.md").write_text(GOOD.replace("[1]", ""))  # uncited image
    wf.write_json(env / "review.json", review("pass"))
    assert wf.cmd_finish(ns(run_id="t1", include_sources=False))["outcome"] == "next_round"
    (env / "report.md").write_text(GOOD)
    wf.write_json(env / "review.json", review("pass", 2))
    assert wf.cmd_finish(ns(run_id="t1", include_sources=False))["outcome"] == "complete"
    assert (tmp_path / "complete" / "t1" / "report.md").exists()


def test_inconsistent_review_rejected(env):
    wf.write_json(env / "review.json", review("pass", ok=False))
    with pytest.raises(wf.WfError, match="rubric failed"):
        wf.cmd_validate(ns(run_id="t1", kind="review"))


def test_fetch_rejects_non_http(env):
    with pytest.raises(wf.WfError):
        wf.cmd_fetch(ns(run_id="t1", source_id="S2", url="file:///etc/passwd", ignore_robots=False))


def test_fetch_html_and_failure(env, tmp_path):
    import functools, http.server, threading
    site = tmp_path / "site"
    site.mkdir()
    (site / "p.html").write_text("<html><body><h1>Notice</h1><p>The bridge reopened on April 1.</p></body></html>")
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        out = wf.cmd_fetch(ns(run_id="t1", source_id="S2", url=f"{base}/p.html", ignore_robots=False))
        assert out["local_path"].startswith("library/docs/L") and out["library_id"].startswith("L")
        assert "reopened" in fitz.open(tmp_path / out["local_path"])[0].get_text()
        with pytest.raises(wf.WfError, match="404"):
            wf.cmd_fetch(ns(run_id="t1", source_id="S3", url=f"{base}/nope.pdf", ignore_robots=False))
    finally:
        srv.shutdown()
    with pytest.raises(wf.WfError, match="could not fetch"):
        wf.cmd_fetch(ns(run_id="t1", source_id="S4", url="http://nonexistent.invalid/x", ignore_robots=False))
