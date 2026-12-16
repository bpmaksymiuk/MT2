import json

import pytest

import tools.manager as mg


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".github" / "agents").mkdir(parents=True)
    for n in ("alpha", "beta"):
        (tmp_path / ".github" / "agents" / f"{n}.agent.md").write_text("---\nname: x\n---\n")
    return tmp_path


def test_add_merges_similar_and_renders(root):
    a = mg.add(root, "Reject non-primary sources for factual claims", "Every factual claim rests on a primary source.", "you used a blog")
    b = mg.add(root, "Reject non-primary sources for factual claims.", "Every factual claim rests on a primary source.", "again a blog")
    assert a == {"created": "T1"} and b["merged_into"] == "T1" and b["complaints"] == 2
    assert "T1" in (root / "TASKS.md").read_text()


def test_tasks_must_be_general(root):
    with pytest.raises(mg.ManagerError, match="id"):
        mg.add(root, "Fix run 20260101-120000 report", "Make the report correct for every run.")
    (root / "runs" / "r1").mkdir(parents=True)
    (root / "runs" / "r1" / "thesis_input.txt").write_text("The central bank hid its gold reserves in 2019\n")
    with pytest.raises(mg.ManagerError, match="thesis wording"):
        mg.add(root, "Check that the central bank hid its gold", "General goal that is long enough to pass.")
    with pytest.raises(mg.ManagerError, match="goal"):
        mg.add(root, "Be better", "short")


def test_lifecycle_requires_idle_runs_and_evidence(root):
    mg.add(root, "Add citations to every claim", "All claims carry a numbered citation.")
    (root / "runs" / "r1").mkdir(parents=True)
    (root / "runs" / "r1" / "state.json").write_text(json.dumps({"status": "running"}))
    assert mg.ready(root)["safe_to_implement"] is False
    with pytest.raises(mg.ManagerError, match="in progress"):
        mg.start(root, "T1")
    (root / "runs" / "r1" / "state.json").write_text(json.dumps({"status": "complete"}))
    assert mg.ready(root)["safe_to_implement"] is True
    with pytest.raises(mg.ManagerError, match="start"):
        mg.done(root, "T1", "changed writer.agent.md; pytest 19 passed")
    mg.start(root, "T1")
    with pytest.raises(mg.ManagerError, match="evidence"):
        mg.done(root, "T1", "ok")
    mg.done(root, "T1", "changed writer.agent.md; pytest 19 passed")
    t = mg.load(root)["tasks"][0]
    assert t["status"] == "done" and t["completed"]
    assert mg.ready(root)["open_tasks"] == []


def test_diagram_check_detects_missing_and_stale(root):
    assert not mg.diagram_check(root)["ok"]
    d = root / "docs"
    d.mkdir()
    good = "```mermaid\nsequenceDiagram\n    participant alpha\n    participant beta\n    alpha->>beta: go\n    beta-->>alpha: done\n```\n"
    (d / "sequence-diagram.md").write_text(good)
    assert not mg.diagram_check(root)["ok"]  # unstamped
    mg.diagram_stamp(root)
    assert mg.diagram_check(root)["ok"], mg.diagram_check(root)
    (root / ".github" / "agents" / "beta.agent.md").write_text("changed")
    assert any("stamped" in p for p in mg.diagram_check(root)["problems"])
    mg.diagram_stamp(root)
    (d / "sequence-diagram.md").write_text(good.replace("    participant beta\n", "").replace("beta-->>alpha: done\n", "").replace("alpha->>beta", "alpha->>alpha"))
    probs = mg.diagram_check(root)["problems"]
    assert any("beta" in p and "missing" in p for p in probs)


def test_real_diagram_lists_every_agent():
    from pathlib import Path
    res = mg.diagram_check(Path(__file__).resolve().parent.parent)
    assert res["ok"], res["problems"]
