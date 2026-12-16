"""Tests for the library (full-text search, dedupe, fetch, classification, news rules)."""
import functools
import http.server
import json
import shutil
import threading
from pathlib import Path

import pymupdf
import pytest

import tools.library as lib
import tools.wf as wf


def make_pdf(path: Path, *lines: str):
    doc = pymupdf.open()
    for ln in lines:
        doc.new_page().insert_text((72, 100), ln, fontsize=14)
    doc.save(path)
    return path


@pytest.fixture
def root(tmp_path):
    return tmp_path


def test_add_search_filters_and_dedupe(root, tmp_path):
    a = make_pdf(tmp_path / "a.pdf", "Cover page", "The inspector general found improper payments to contractors in 2019.")
    m = lib.add_file(root, a, url="https://www.usaid.gov/oig/r1.pdf", issuer="USAID OIG", date="2020-05-01")
    assert m["source_class"] == "executive_agency" and m["pages"] == 2 and not m["duplicate"]
    again = lib.add_file(root, a)
    assert again["duplicate"] and again["id"] == m["id"]
    b = make_pdf(tmp_path / "b.pdf", "A court opinion about contractors and payments.")
    lib.add_file(root, b, url="https://www.courtlistener.com/opinion/1/x/", issuer="D.D.C.", date="2021-02-02")

    res = lib.search(root, "improper payments contractors")
    top = res["results"][0]
    assert top["doc_id"] == m["id"] and top["page"] == 2 and "[" in top["snippet"]
    assert lib.search(root, "contractors", source_class="federal_court")["count"] == 1
    assert lib.search(root, "contractors", after="2021-01-01")["count"] == 1
    assert lib.search(root, "contractors", doc=m["id"])["count"] == 1
    assert lib.search(root, '"improper payments"')["count"] == 1
    # AND finds nothing -> falls back to OR so the researcher still gets leads
    fallback = lib.search(root, "improper zebra")
    assert fallback["match"] == "or" and fallback["count"] == 1
    assert "improper payments" in lib.page_text(root, m["id"], 2)
    assert lib.stats(root)["documents"] == 2


def test_search_is_safe_with_special_characters(root, tmp_path):
    lib.add_file(root, make_pdf(tmp_path / "a.pdf", "Hello world text"))
    assert lib.search(root, 'hello (world) AND OR * "-"')["count"] >= 0
    with pytest.raises(lib.LibraryError):
        lib.search(root, "!!!")


def test_scanned_page_is_ocrd_and_searchable(root, tmp_path):
    if not shutil.which("tesseract"):
        pytest.skip("tesseract missing")
    src = make_pdf(tmp_path / "t.pdf", "Memorandum regarding procurement irregularities in Kabul")
    pix = pymupdf.open(src)[0].get_pixmap(matrix=pymupdf.Matrix(3, 3))
    img = tmp_path / "scan.png"
    pix.save(img)
    m = lib.add_file(root, img)
    assert m["ocr_pages"] == 1
    assert lib.search(root, "procurement irregularities Kabul")["count"] == 1


def test_reindex_rebuilds_from_files(root, tmp_path):
    m = lib.add_file(root, make_pdf(tmp_path / "a.pdf", "Findings about wheat exports"))
    (root / "library" / "index.sqlite").unlink()
    assert lib.reindex(root)["reindexed"] == 1
    assert lib.search(root, "wheat")["results"][0]["doc_id"] == m["id"]


def test_classification_longest_match():
    assert lib.classify("https://www.cia.gov/readingroom/docs/x.pdf") == "foia_reading_room"
    assert lib.classify("https://www.cia.gov/stories/") == "executive_agency"
    assert lib.classify("https://vault.fbi.gov/x") == "foia_reading_room"
    assert lib.classify("https://oversight.house.gov/report") == "congress_committee"
    assert lib.classify("https://smith.house.gov/news/1") == "congress_press_release"
    assert lib.classify("https://www.foxnews.com/politics/x") == "news_attributed"
    assert lib.classify("https://www.justthenews.com/a") == "news_attributed"
    assert lib.classify("https://www.whitehouse.gov/briefing") == "white_house"
    assert lib.classify("https://www.usaid.gov/x") == "executive_agency"
    assert lib.classify("https://random.example/") is None


def test_news_anonymous_wording_detected():
    assert lib.news_problems("Officials, speaking on condition of anonymity, said") != []
    assert lib.news_problems("Sen. Jane Roe said in a statement: 'We reviewed the audit.'") == []


@pytest.fixture
def site(tmp_path):
    d = tmp_path / "site"
    d.mkdir()
    make_pdf(d / "audit.pdf", "Audit of program funds shows spending of 4 million dollars.")
    (d / "release.html").write_text(
        '<html><head><title>Rep. Smith releases audit</title></head><body><p>Rep. Smith said the audit shows waste.</p>'
        '<a href="audit.pdf">Read the audit</a><a href="/missing.pdf">gone</a><a href="x.html">not a pdf</a></body></html>')
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(d))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_fetch_press_release_with_linked_documents(root, site):
    r = lib.fetch_url(root, f"{site}/release.html", with_linked=5, issuer="Rep. Smith")
    assert r["title"] == "Rep. Smith releases audit"
    ok = [x for x in r["linked"] if "id" in x]
    bad = [x for x in r["linked"] if "error" in x]
    assert len(ok) == 1 and len(bad) == 1 and "404" in bad[0]["error"]
    child = lib.get_meta(root, ok[0]["id"])
    assert child["linked_from"] == r["id"]
    assert lib.search(root, "audit program funds")["results"][0]["doc_id"] == ok[0]["id"]
    cached = lib.fetch_url(root, f"{site}/release.html")
    assert cached["cached"]


def test_cli_search_logs_to_run(root, tmp_path, capsys):
    (root / "runs" / "r1").mkdir(parents=True)
    lib.add_file(root, make_pdf(tmp_path / "a.pdf", "Treaty text about fisheries"))
    assert lib.main(["search", "fisheries", "--run", "r1"], root=root) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["count"] == 1
    assert (root / "runs" / "r1" / "librarian_log.jsonl").read_text().count("search") == 1


def test_sources_validation_enforces_news_rules(root, tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", root)
    wf.cmd_init(type("A", (), {"run_id": "n1", "thesis": "t", "max_rounds": 2, "max_sources": 25}))
    run = root / "runs" / "n1"
    wf.write_json(run / "thesis.json", {"original": "o", "restated": "r", "research_questions": [
        {"id": "RQ1", "text": "a"}, {"id": "RQ2", "text": "b"}], "acceptance_criteria": ["x"], "assumptions": []})
    m = lib.add_file(root, make_pdf(tmp_path / "n.pdf", "Officials, speaking on condition of anonymity, said funds moved."),
                     url="https://www.foxnews.com/politics/x", source_class="news_attributed")

    def src(**kw):
        d = {"id": "S1", "title": "t", "issuer": "Fox News", "date": "2024-01-01", "url": "https://www.foxnews.com/politics/x",
             "accessed": "2026-01-01", "type": "news-attributed-quote", "relevance": "r", "research_question": "RQ1",
             "stance_guess": "unknown", "local_path": m["path"], "sha256": m["sha256"], "library_id": m["id"],
             "source_class": "news_attributed", "attributed_to": "Sen. Roe"}
        d.update(kw)
        return {"sources": [d], "unretrieved": []}
    wf.write_json(run / "sources.json", src())
    with pytest.raises(wf.WfError, match="anonymous"):
        wf.cmd_validate(type("A", (), {"run_id": "n1", "kind": "sources"}))
    wf.write_json(run / "sources.json", src(source_class="executive_agency"))
    with pytest.raises(wf.WfError, match="news domain"):
        wf.cmd_validate(type("A", (), {"run_id": "n1", "kind": "sources"}))
    bad = src()
    del bad["sources"][0]["attributed_to"]
    wf.write_json(run / "sources.json", bad)
    with pytest.raises(wf.WfError, match="attributed_to"):
        wf.cmd_validate(type("A", (), {"run_id": "n1", "kind": "sources"}))
