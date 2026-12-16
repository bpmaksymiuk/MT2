#!/usr/bin/env python3
"""Manager tooling: the improvement task list (docs/tasks.json -> TASKS.md) and sequence-diagram freshness check.

  tasks add "<general title>" --goal "<general goal>" [--complaint "<user's words>"]
  tasks list [--status pending]      tasks ready      tasks start T3      tasks done T3 --evidence "..."
  diagram-check                      compare docs/sequence-diagram.md with .github/agents/*.agent.md
  diagram-stamp                      mark the diagram as reviewed against the current agent files
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(os.environ.get("WF_HOME", Path(__file__).resolve().parent.parent))
STATUSES = ["pending", "in_progress", "done", "wont_do"]


class ManagerError(Exception):
    pass


def tasks_path(root: Path) -> Path:
    return root / "docs" / "tasks.json"


def load(root: Path) -> dict:
    p = tasks_path(root)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"tasks": []}


def save(root: Path, data: dict) -> None:
    p = tasks_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    render(root, data)


def today() -> str:
    return dt.date.today().isoformat()


def render(root: Path, data: dict) -> None:
    mark = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]", "wont_do": "[-]"}
    lines = ["# Improvement tasks", "",
             "Maintained by the `manager` agent (`python tools/manager.py tasks ...`). Tasks are general: each states the goal behind a user complaint, never a single thesis.",
             "", "| | ID | Task | Goal | Complaints | Status | Result |", "|---|---|---|---|---|---|---|"]
    for t in data["tasks"]:
        res = t.get("evidence", "") or ""
        lines.append(f"| {mark[t['status']]} | {t['id']} | {t['title']} | {t['goal']} | {len(t['complaints'])} | {t['status']} | {res.replace('|', '/')} |")
    (root / "TASKS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def thesis_phrases(root: Path) -> set[str]:
    """4-word phrases from every thesis ever run; tasks must not contain them (tasks stay general)."""
    out: set[str] = set()
    for f in (root / "runs").glob("*/thesis_input.txt"):
        w = re.findall(r"[a-z0-9']+", f.read_text(encoding="utf-8").lower())
        out |= {" ".join(w[i:i + 4]) for i in range(len(w) - 3)}
    return out


def check_general(root: Path, title: str, goal: str) -> None:
    text = f"{title} {goal}"
    if re.search(r"\b\d{8}-\d{6}\b|\bruns/|\bcomplete/[\w-]+|\bS\d+\b|\bE\d+\b|\bL[0-9a-f]{12}\b", text):
        raise ManagerError("task mentions a run/source/evidence/library id; rewrite it generally (what capability or behavior should change for every run?)")
    w = re.findall(r"[a-z0-9']+", text.lower())
    grams = {" ".join(w[i:i + 4]) for i in range(len(w) - 3)}
    hit = grams & thesis_phrases(root)
    if hit:
        raise ManagerError(f"task repeats thesis wording ('{sorted(hit)[0]}'); state the general goal instead")
    if len(goal.strip()) < 20:
        raise ManagerError("--goal must state the general outcome the complaint is really after (>= 20 chars)")


def find(data: dict, tid: str) -> dict:
    for t in data["tasks"]:
        if t["id"] == tid:
            return t
    raise ManagerError(f"no such task: {tid}")


def running_runs(root: Path) -> list[str]:
    out = []
    for s in (root / "runs").glob("*/state.json"):
        try:
            if json.loads(s.read_text(encoding="utf-8")).get("status") == "running":
                out.append(s.parent.name)
        except json.JSONDecodeError:
            pass
    return out


def add(root: Path, title: str, goal: str, complaint: str = "") -> dict:
    check_general(root, title, goal)
    data = load(root)
    entry = {"date": today(), "text": complaint.strip()} if complaint.strip() else None
    for t in data["tasks"]:
        if t["status"] in ("pending", "in_progress") and difflib.SequenceMatcher(None, t["title"].lower(), title.lower()).ratio() >= 0.8:
            if entry:
                t["complaints"].append(entry)
            save(root, data)
            return {"merged_into": t["id"], "complaints": len(t["complaints"])}
    tid = f"T{max([int(t['id'][1:]) for t in data['tasks']] or [0]) + 1}"
    data["tasks"].append({"id": tid, "title": title.strip(), "goal": goal.strip(), "complaints": [entry] if entry else [],
                          "status": "pending", "created": today(), "started": "", "completed": "", "evidence": ""})
    save(root, data)
    return {"created": tid}


def ready(root: Path) -> dict:
    data = load(root)
    pend = [t for t in data["tasks"] if t["status"] in ("pending", "in_progress")]
    busy = running_runs(root)
    return {"safe_to_implement": not busy, "running_runs": busy, "open_tasks": [
        {"id": t["id"], "title": t["title"], "goal": t["goal"], "status": t["status"], "complaints": len(t["complaints"])} for t in pend]}


def start(root: Path, tid: str, force: bool = False) -> dict:
    busy = running_runs(root)
    if busy and not force:
        raise ManagerError(f"runs in progress {busy}: implement task changes between runs, not during one")
    data = load(root)
    t = find(data, tid)
    if t["status"] == "done":
        raise ManagerError(f"{tid} is already done")
    t["status"], t["started"] = "in_progress", today()
    save(root, data)
    return {"id": tid, "status": t["status"]}


def done(root: Path, tid: str, evidence: str, wont_do: bool = False) -> dict:
    if len(evidence.strip()) < 15:
        raise ManagerError("--evidence must say what changed and how it was verified (e.g. files + test command/result)")
    data = load(root)
    t = find(data, tid)
    if t["status"] != "in_progress":
        raise ManagerError(f"{tid} is {t['status']}; run `tasks start {tid}` before completing it")
    t["status"] = "wont_do" if wont_do else "done"
    t["completed"], t["evidence"] = today(), evidence.strip()
    save(root, data)
    return {"id": tid, "status": t["status"]}


# ---------- diagram ----------
def agent_names(root: Path) -> list[str]:
    return sorted(p.name.removesuffix(".agent.md") for p in (root / ".github" / "agents").glob("*.agent.md"))


def agents_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted((root / ".github" / "agents").glob("*.agent.md")):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:16]


def diagram_stamp(root: Path) -> dict:
    """Record that the diagram was reviewed against the current agent files (only after diagram-check structure passes)."""
    p = root / "docs" / "sequence-diagram.md"
    res = diagram_check(root)
    structural = [x for x in res["problems"] if "stamped" not in x]
    if structural:
        raise ManagerError("fix the diagram first: " + "; ".join(structural))
    text = re.sub(r"<!-- agents-hash: [0-9a-f]+ -->\n?", "", p.read_text(encoding="utf-8"))
    p.write_text(text.rstrip("\n") + f"\n\n<!-- agents-hash: {agents_hash(root)} -->\n", encoding="utf-8")
    return {"stamped": agents_hash(root)}


def diagram_check(root: Path) -> dict:
    p = root / "docs" / "sequence-diagram.md"
    if not p.exists():
        return {"ok": False, "problems": ["docs/sequence-diagram.md does not exist"], "agents": agent_names(root)}
    text = p.read_text(encoding="utf-8")
    block = re.search(r"```mermaid\n(.*?)```", text, re.S)
    if not block or not block.group(1).lstrip().startswith("sequenceDiagram"):
        return {"ok": False, "problems": ["no ```mermaid sequenceDiagram block found"], "agents": agent_names(root)}
    body = block.group(1)
    declared = set(re.findall(r"^\s*(?:participant|actor)\s+(\S+)", body, re.M))
    agents = set(agent_names(root))
    problems = [f"agent '{a}' is missing as a participant" for a in sorted(agents - declared)]
    used_msgs = set(re.findall(r"^\s*(\S+?)\s*[-=]+>>?[+-]?\s*(\S+?):", body, re.M))
    flat = {x for pair in used_msgs for x in pair}
    problems += [f"participant '{a}' never sends or receives a message" for a in sorted(declared - flat)]
    undefined = sorted(x for x in flat if x not in declared)
    problems += [f"message uses undeclared participant '{x}'" for x in undefined]
    m = re.search(r"<!-- agents-hash: ([0-9a-f]+) -->", text)
    if not m or m.group(1) != agents_hash(root):
        problems.append("agent files changed since the diagram was last stamped; re-read them, update the diagram, then run `diagram-stamp`")
    return {"ok": not problems, "problems": problems, "agents": sorted(agents), "participants": sorted(declared)}


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tasks").add_subparsers(dest="tcmd", required=True)
    s = t.add_parser("add"); s.add_argument("title"); s.add_argument("--goal", required=True); s.add_argument("--complaint", default="")
    s = t.add_parser("list"); s.add_argument("--status", choices=STATUSES)
    t.add_parser("ready")
    s = t.add_parser("start"); s.add_argument("id"); s.add_argument("--force", action="store_true")
    s = t.add_parser("done"); s.add_argument("id"); s.add_argument("--evidence", required=True); s.add_argument("--wont-do", action="store_true")
    sub.add_parser("agents"); sub.add_parser("diagram-check"); sub.add_parser("diagram-stamp")
    return p


def main(argv=None, root: Path | None = None) -> int:
    a = build_parser().parse_args(argv)
    root = Path(root or ROOT)
    try:
        if a.cmd == "agents":
            out = agent_names(root)
        elif a.cmd == "diagram-check":
            out = diagram_check(root)
        elif a.cmd == "diagram-stamp":
            out = diagram_stamp(root)
        elif a.tcmd == "add":
            out = add(root, a.title, a.goal, a.complaint)
        elif a.tcmd == "list":
            out = [t for t in load(root)["tasks"] if not a.status or t["status"] == a.status]
        elif a.tcmd == "ready":
            out = ready(root)
        elif a.tcmd == "start":
            out = start(root, a.id, a.force)
        else:
            out = done(root, a.id, a.evidence, a.wont_do)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if not (a.cmd == "diagram-check" and not out["ok"]) else 2
    except ManagerError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
