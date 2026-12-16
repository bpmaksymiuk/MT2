#!/usr/bin/env python3
"""The library: a persistent, shared, full-text-searchable store of source documents.

Layout (under <root>/library/):
  docs/<doc_id>/original.<ext>   exactly what was downloaded
  docs/<doc_id>/document.pdf     searchable/croppable PDF (same as original for PDFs; snapshot for HTML)
  docs/<doc_id>/meta.json        catalog record
  index.sqlite                   SQLite FTS5 index over every page (rebuildable: `reindex`)

doc_id = "L" + first 12 hex chars of the SHA-256 of the downloaded bytes, so identical files are never stored twice.
The librarian agent is the only agent that writes here (via this CLI); everyone else reads/searches.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
import urllib.robotparser
from html.parser import HTMLParser
from pathlib import Path

DEFAULT_ROOT = Path(os.environ.get("WF_HOME", Path(__file__).resolve().parent.parent))
REGISTRY = Path(__file__).resolve().parent.parent / "config" / "source_registry.json"
MAX_BYTES = 50 * 1024 * 1024
USER_AGENT = "thesis-evidence-agents/1.0 (research; respects robots.txt)"
SOURCE_CLASSES = ["foia_reading_room", "executive_agency", "white_house", "congress_committee",
                  "congress_press_release", "federal_court", "news_attributed", "other_primary"]


class LibraryError(Exception):
    pass


def lib_dir(root: Path) -> Path:
    return Path(root) / "library"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_registry() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


# ---------- classification ----------
def classify(url: str) -> str | None:
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    path = u.path.lower()
    best, best_score = None, -1
    for r in load_registry()["rules"]:
        d = r["domain"]
        if host == d or host.endswith("." + d):
            if r.get("path") and not path.startswith(r["path"].lower()):
                continue
            score = len(d) + (1000 if r.get("path") else 0)
            if score > best_score:
                best, best_score = r["class"], score
    return best


def news_problems(text: str) -> list[str]:
    """Phrases that signal anonymous/unsourced reporting (not allowed as evidence)."""
    low = text.lower()
    return [p for p in load_registry()["news_rejected_phrases"] if p in low]


# ---------- db ----------
def connect(root: Path) -> sqlite3.Connection:
    d = lib_dir(root)
    (d / "docs").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(d / "index.sqlite")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE IF NOT EXISTS docs(
            id TEXT PRIMARY KEY, title TEXT, issuer TEXT, date TEXT, url TEXT, source_class TEXT,
            doc_type TEXT, sha256 TEXT, pages INTEGER, path TEXT, tags TEXT, added TEXT, linked_from TEXT);
        CREATE INDEX IF NOT EXISTS docs_url ON docs(url);
        CREATE VIRTUAL TABLE IF NOT EXISTS fts_pages USING fts5(
            doc_id UNINDEXED, page UNINDEXED, text, tokenize='porter unicode61');
    """)
    return con


# ---------- text extraction ----------
def ocr_image(png: Path) -> str:
    if not shutil.which("tesseract"):
        return ""
    r = subprocess.run(["tesseract", str(png), "-", "--psm", "6"], capture_output=True, text=True, timeout=180)
    return r.stdout


def extract_pages(pdf: Path) -> tuple[list[str], int]:
    """Text per page; pages with no text layer are OCR'd. Returns (pages, ocr_page_count)."""
    import pymupdf
    out, ocr_n = [], 0
    with pymupdf.open(pdf) as doc:
        for page in doc:
            t = page.get_text()
            if len(t.strip()) < 20:
                tmp = pdf.parent / "_ocr.png"
                page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(tmp)
                t = ocr_image(tmp) or t
                tmp.unlink(missing_ok=True)
                ocr_n += 1
            out.append(t)
    return out, ocr_n


def html_to_pdf(html: str, out: Path) -> None:
    """Text-only snapshot so a web page can be searched, located and cropped like any PDF."""
    import pymupdf
    html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer)[^>]*>.*?</\1>", "", html)
    story = pymupdf.Story(html=html)
    w = pymupdf.DocumentWriter(str(out))
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (36, 36, -36, -36)
    more = 1
    while more:
        dev = w.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        w.end_page()
    w.close()


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []
        self.title = ""
        self._t = False

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
        elif tag == "title":
            self._t = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._t = False

    def handle_data(self, data):
        if self._t:
            self.title += data


def html_info(html: str, base_url: str) -> tuple[str, list[str]]:
    p = _Links()
    p.feed(html)
    seen, out = set(), []
    for h in p.links:
        full = urllib.parse.urljoin(base_url, h).split("#")[0]
        if full.lower().split("?")[0].endswith(".pdf") and full not in seen and full.startswith("http"):
            seen.add(full)
            out.append(full)
    return " ".join(p.title.split()), out


# ---------- add ----------
def _write_index(con, doc_id: str, pages: list[str]) -> None:
    con.execute("DELETE FROM fts_pages WHERE doc_id=?", (doc_id,))
    con.executemany("INSERT INTO fts_pages(doc_id,page,text) VALUES(?,?,?)", [(doc_id, i + 1, t) for i, t in enumerate(pages)])


def add_bytes(root: Path, data: bytes, ext: str, *, url: str = "", title: str = "", issuer: str = "", date: str = "",
              source_class: str | None = None, doc_type: str = "", tags: str = "", linked_from: str = "",
              html_text: str | None = None, pdf_bytes_is_original: bool = False) -> dict:
    """Store + index a document. Returns its meta; meta['duplicate'] is True if it was already present."""
    if not data:
        raise LibraryError("empty document")
    if source_class is not None and source_class not in SOURCE_CLASSES:
        raise LibraryError(f"unknown source_class {source_class}; use one of {SOURCE_CLASSES}")
    doc_id = "L" + sha256_bytes(data)[:12]
    con = connect(root)
    row = con.execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()
    if row:
        meta = dict(row)
        meta["duplicate"] = True
        return meta
    d = lib_dir(root) / "docs" / doc_id
    d.mkdir(parents=True, exist_ok=True)
    original = d / f"original.{ext}"
    original.write_bytes(data)
    searchable = d / "document.pdf"
    if ext == "pdf":
        shutil.copy2(original, searchable)
    elif ext in ("html", "txt"):
        text = html_text if html_text is not None else data.decode("utf-8", errors="replace")
        html_to_pdf(text if ext == "html" else f"<pre>{text}</pre>", searchable)
    elif ext in ("png", "jpg", "gif", "webp", "tiff"):
        import pymupdf
        img = pymupdf.open(original)
        searchable.write_bytes(img.convert_to_pdf())
    else:
        shutil.rmtree(d)
        raise LibraryError(f"unsupported file type: .{ext}")
    try:
        pages, ocr_n = extract_pages(searchable)
    except Exception as e:
        shutil.rmtree(d)
        raise LibraryError(f"could not read document: {type(e).__name__}: {e}")
    if not title:
        import pymupdf
        with pymupdf.open(searchable) as doc:
            title = (doc.metadata or {}).get("title") or ""
        if not title:
            title = next((ln.strip() for ln in pages[0].splitlines() if len(ln.strip()) > 8), original.name)[:200]
    meta = {
        "id": doc_id, "title": title, "issuer": issuer, "date": date, "url": url,
        "source_class": source_class or (classify(url) if url else None) or "other_primary",
        "doc_type": doc_type or ext, "sha256": sha256_bytes(data), "pages": len(pages),
        "path": f"library/docs/{doc_id}/document.pdf", "original_path": f"library/docs/{doc_id}/original.{ext}",
        "tags": tags, "added": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "linked_from": linked_from, "ocr_pages": ocr_n,
    }
    (d / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    con.execute("INSERT INTO docs(id,title,issuer,date,url,source_class,doc_type,sha256,pages,path,tags,added,linked_from) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (doc_id, title, issuer, date, url, meta["source_class"], meta["doc_type"], meta["sha256"], len(pages),
                 meta["path"], tags, meta["added"], linked_from))
    _write_index(con, doc_id, pages)
    con.commit()
    meta["duplicate"] = False
    return meta


def add_file(root: Path, path: Path, **kw) -> dict:
    path = Path(path)
    if not path.is_file():
        raise LibraryError(f"not a file: {path}")
    ext = path.suffix.lower().lstrip(".").replace("jpeg", "jpg").replace("htm", "html")
    return add_bytes(root, path.read_bytes(), ext, **kw)


# ---------- fetch ----------
def download(url: str, ignore_robots: bool = False) -> tuple[bytes, str, str | None]:
    import requests
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise LibraryError("only http(s) URLs are allowed")
    if not ignore_robots:
        rp = urllib.robotparser.RobotFileParser(f"{u.scheme}://{u.netloc}/robots.txt")
        try:
            rp.read()
            allowed = rp.can_fetch(USER_AGENT, url)
        except Exception:
            allowed = True  # robots.txt unreachable
        if not allowed:
            raise LibraryError(f"robots.txt disallows fetching {url}")
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=45, stream=True)
        if r.status_code != 200:
            raise LibraryError(f"HTTP {r.status_code} for {url}")
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        body = b""
        for chunk in r.iter_content(1 << 16):
            body += chunk
            if len(body) > MAX_BYTES:
                raise LibraryError("file larger than 50 MB limit")
    except requests.RequestException as e:
        raise LibraryError(f"could not fetch {url}: {type(e).__name__}")
    return body, ctype, r.encoding


def fetch_url(root: Path, url: str, *, with_linked: int = 0, refresh: bool = False, ignore_robots: bool = False,
              _linked_from: str = "", **meta) -> dict:
    """Fetch a URL into the library. with_linked=N also fetches up to N PDFs linked from an HTML page."""
    con = connect(root)
    if not refresh:
        row = con.execute("SELECT * FROM docs WHERE url=?", (url,)).fetchone()
        if row:
            res = {**dict(row), "duplicate": True, "cached": True}
            if with_linked and res["doc_type"] == "html":
                res["linked"] = _fetch_linked(root, res, with_linked, ignore_robots, meta)
            return res
    body, ctype, enc = download(url, ignore_robots)
    html_text = None
    if ctype == "application/pdf" or body[:5] == b"%PDF-":
        ext = "pdf"
    elif ctype.startswith("image/"):
        ext = ctype.split("/")[1].replace("jpeg", "jpg").replace("svg+xml", "svg")
    elif ctype in ("text/html", "application/xhtml+xml"):
        ext, html_text = "html", body.decode(enc or "utf-8", errors="replace")
    elif ctype == "text/plain":
        ext = "txt"
    else:
        raise LibraryError(f"unsupported content type: {ctype}")
    links: list[str] = []
    if html_text is not None:
        page_title, links = html_info(html_text, url)
        meta.setdefault("title", page_title)
    res = add_bytes(root, body, ext, url=url, linked_from=_linked_from, html_text=html_text,
                    **{k: v for k, v in meta.items() if v})
    res["cached"] = False
    if with_linked and links:
        res["linked"] = _fetch_linked(root, res, with_linked, ignore_robots, meta, links)
    return res


def _fetch_linked(root, parent, limit, ignore_robots, meta, links=None) -> list[dict]:
    if links is None:
        _, links = html_info((lib_dir(root).parent / parent["original_path"]).read_text(encoding="utf-8", errors="replace"), parent["url"])
    out = []
    child_meta = {k: v for k, v in meta.items() if k in ("issuer", "date", "tags")}
    for link in links[:limit]:
        try:
            r = fetch_url(root, link, ignore_robots=ignore_robots, _linked_from=parent["id"], **child_meta)
            out.append({"url": link, "id": r["id"], "title": r["title"], "pages": r["pages"], "duplicate": r["duplicate"]})
        except LibraryError as e:
            out.append({"url": link, "error": str(e)})
    return out


# ---------- search ----------
def fts_query(q: str, mode: str = "and") -> str:
    phrases = re.findall(r'"([^"]+)"', q)
    rest = re.sub(r'"[^"]*"', " ", q)
    terms = ['"' + " ".join(re.findall(r"\w+", p)) + '"' for p in phrases if re.findall(r"\w+", p)]
    terms += [f'"{w}"' for w in re.findall(r"\w+", rest) if w.lower() not in ("and", "or", "not")]
    if not terms:
        raise LibraryError("empty query")
    return (" AND " if mode == "and" else " OR ").join(terms)


def search(root: Path, query: str, *, limit: int = 10, doc: str | None = None, source_class: str | None = None,
           issuer: str | None = None, after: str | None = None, before: str | None = None) -> dict:
    con = connect(root)
    where, args = [], []
    if doc:
        where.append("fts_pages.doc_id = ?"); args.append(doc)
    if source_class:
        where.append("d.source_class = ?"); args.append(source_class)
    if issuer:
        where.append("d.issuer LIKE ?"); args.append(f"%{issuer}%")
    if after:
        where.append("d.date >= ?"); args.append(after)
    if before:
        where.append("d.date <= ?"); args.append(before)
    extra = (" AND " + " AND ".join(where)) if where else ""
    # FTS5 needs the real table name (not an alias) on the left of MATCH
    sql = ("SELECT fts_pages.doc_id, fts_pages.page, d.title, d.issuer, d.date, d.url, d.source_class, "
           "snippet(fts_pages, 2, '[', ']', ' ... ', 24) AS snippet, bm25(fts_pages) AS score "
           "FROM fts_pages JOIN docs d ON d.id = fts_pages.doc_id WHERE fts_pages MATCH ?" + extra + " ORDER BY score LIMIT ?")
    used = "and"
    rows = con.execute(sql, [fts_query(query, "and"), *args, limit]).fetchall()
    if not rows:
        used = "or"
        rows = con.execute(sql, [fts_query(query, "or"), *args, limit]).fetchall()
    return {"query": query, "match": used, "count": len(rows), "results": [
        {"doc_id": r["doc_id"], "page": r["page"], "title": r["title"], "issuer": r["issuer"], "date": r["date"],
         "url": r["url"], "source_class": r["source_class"], "snippet": r["snippet"]} for r in rows]}


def get_meta(root: Path, doc_id: str) -> dict:
    p = lib_dir(root) / "docs" / doc_id / "meta.json"
    if not p.is_file():
        raise LibraryError(f"no such document: {doc_id}")
    return json.loads(p.read_text(encoding="utf-8"))


def page_text(root: Path, doc_id: str, page: int | None = None) -> str:
    con = connect(root)
    get_meta(root, doc_id)
    if page:
        r = con.execute("SELECT text FROM fts_pages WHERE doc_id=? AND page=?", (doc_id, page)).fetchone()
        if not r:
            raise LibraryError(f"page {page} not found in {doc_id}")
        return r["text"]
    rows = con.execute("SELECT page, text FROM fts_pages WHERE doc_id=? ORDER BY CAST(page AS INTEGER)", (doc_id,)).fetchall()
    return "".join(f"\n--- page {r['page']} ---\n{r['text']}" for r in rows)


def list_docs(root: Path, source_class: str | None = None, limit: int = 100) -> list[dict]:
    con = connect(root)
    q, a = "SELECT id,title,issuer,date,url,source_class,pages FROM docs", []
    if source_class:
        q += " WHERE source_class=?"; a.append(source_class)
    return [dict(r) for r in con.execute(q + " ORDER BY added DESC LIMIT ?", [*a, limit])]


def stats(root: Path) -> dict:
    con = connect(root)
    by = {r["source_class"]: r["n"] for r in con.execute("SELECT source_class, COUNT(*) n FROM docs GROUP BY source_class")}
    return {"documents": sum(by.values()), "by_class": by,
            "pages": con.execute("SELECT COUNT(*) FROM fts_pages").fetchone()[0]}


def reindex(root: Path) -> dict:
    """Rebuild the whole index from docs/*/meta.json + document.pdf (the files are the source of truth)."""
    d = lib_dir(root)
    (d / "index.sqlite").unlink(missing_ok=True)
    con = connect(root)
    n = 0
    for mp in sorted((d / "docs").glob("*/meta.json")):
        m = json.loads(mp.read_text(encoding="utf-8"))
        pages, _ = extract_pages(mp.parent / "document.pdf")
        con.execute("INSERT OR REPLACE INTO docs(id,title,issuer,date,url,source_class,doc_type,sha256,pages,path,tags,added,linked_from) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (m["id"], m["title"], m["issuer"], m["date"], m["url"], m["source_class"], m["doc_type"], m["sha256"],
                     len(pages), m["path"], m.get("tags", ""), m["added"], m.get("linked_from", "")))
        _write_index(con, m["id"], pages)
        n += 1
    con.commit()
    return {"reindexed": n}


# ---------- CLI ----------
def log_to_run(root: Path, run_id: str | None, entry: dict) -> None:
    if not run_id:
        return
    run = Path(root) / "runs" / run_id
    if not run.is_dir():
        raise LibraryError(f"run not found: {run_id}")
    with (run / "librarian_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **entry}, ensure_ascii=False) + "\n")


def _meta_args(p):
    p.add_argument("--title", default=""); p.add_argument("--issuer", default=""); p.add_argument("--date", default="")
    p.add_argument("--source-class", choices=SOURCE_CLASSES); p.add_argument("--doc-type", default=""); p.add_argument("--tags", default="")


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="full-text search over every page"); s.add_argument("query")
    s.add_argument("--limit", type=int, default=10); s.add_argument("--doc"); s.add_argument("--source-class", choices=SOURCE_CLASSES)
    s.add_argument("--issuer"); s.add_argument("--after", help="YYYY-MM-DD"); s.add_argument("--before"); s.add_argument("--run")
    s = sub.add_parser("fetch", help="download a URL into the library (robots-aware, deduped)"); s.add_argument("url")
    s.add_argument("--with-linked", type=int, default=0, metavar="N", help="also fetch up to N PDFs linked from an HTML page")
    s.add_argument("--refresh", action="store_true"); s.add_argument("--run"); _meta_args(s)
    s = sub.add_parser("add", help="add a local file"); s.add_argument("path"); s.add_argument("--url", default="")
    s.add_argument("--run"); _meta_args(s)
    s = sub.add_parser("get", help="catalog record"); s.add_argument("doc_id")
    s = sub.add_parser("text", help="print extracted text"); s.add_argument("doc_id"); s.add_argument("--page", type=int)
    s = sub.add_parser("list"); s.add_argument("--source-class", choices=SOURCE_CLASSES); s.add_argument("--limit", type=int, default=100)
    sub.add_parser("stats"); sub.add_parser("reindex")
    sub.add_parser("classes", help="source classes, domains and search hints from config/source_registry.json")
    return p


def main(argv=None, root: Path | None = None) -> int:
    a = build_parser().parse_args(argv)
    root = Path(root or DEFAULT_ROOT)
    meta = {k: getattr(a, k, None) for k in ("title", "issuer", "date", "doc_type", "tags")}
    meta["source_class"] = getattr(a, "source_class", None)
    try:
        if a.cmd == "search":
            out = search(root, a.query, limit=a.limit, doc=a.doc, source_class=a.source_class, issuer=a.issuer, after=a.after, before=a.before)
            log_to_run(root, a.run, {"op": "search", "query": a.query, "count": out["count"]})
        elif a.cmd == "fetch":
            out = fetch_url(root, a.url, with_linked=a.with_linked, refresh=a.refresh, **{k: v for k, v in meta.items() if v})
            log_to_run(root, a.run, {"op": "fetch", "url": a.url, "doc_id": out["id"], "duplicate": out.get("duplicate", False)})
        elif a.cmd == "add":
            out = add_file(root, Path(a.path), url=a.url, **{k: v for k, v in meta.items() if v})
            log_to_run(root, a.run, {"op": "add", "doc_id": out["id"]})
        elif a.cmd == "get":
            out = get_meta(root, a.doc_id)
        elif a.cmd == "text":
            print(page_text(root, a.doc_id, a.page))
            return 0
        elif a.cmd == "list":
            out = list_docs(root, a.source_class, a.limit)
        elif a.cmd == "stats":
            out = stats(root)
        elif a.cmd == "reindex":
            out = reindex(root)
        else:
            reg = load_registry()
            out = {k: {"label": v["label"], "hints": v["hints"],
                       "domains": [r["domain"] + r.get("path", "") for r in reg["rules"] if r["class"] == k]}
                   for k, v in reg["classes"].items()}
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0
    except LibraryError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
