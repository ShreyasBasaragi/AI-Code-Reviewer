import json

from app.console.jobs import Runs
from mcp_server import knowledge, review_context


def test_chroma_ranks_compatibility_policy_and_removes_deleted_section(tmp_path, monkeypatch):
    monkeypatch.setenv("CRITIQUE_KNOWLEDGE_DB", str(tmp_path / "catalog.sqlite3"))
    repo = "acme/tasklite"
    knowledge.ingest(repo, "compatibility.md", b"Preserve existing callers when renaming public methods.")
    knowledge.ingest(repo, "tags.md", b"Match task tags case-insensitively.")
    query = "public API backward compatibility and method renames"
    matches = knowledge.retrieve(repo, query)
    assert matches[0].rule_identifier.startswith("compatibility.md")
    assert matches[0].distance is not None
    assert knowledge.retrieve("acme/other", query) == []
    digest = next(row["digest"] for row in knowledge.documents(repo) if row["name"] == "compatibility.md")
    knowledge.remove(repo, digest)
    assert all(not item.rule_identifier.startswith("compatibility.md") for item in knowledge.retrieve(repo, query))


def test_public_method_rename_uses_base_and_preserved_body():
    base = "class Service:\n    def old(self, tag):\n        return tag.strip()\n"
    head = base.replace("def old", "def new")
    findings = review_context.public_method_renames(base, head)
    assert [(finding.line, finding.rule) for finding in findings] == [(2, "API_RENAME")]
    assert "Service.old" in findings[0].message
    assert review_context.public_method_renames(base, head + "    def old(self, tag):\n        return self.new(tag)\n") == []
    assert review_context.public_method_renames(base, head.replace("strip()", "lower()")) == []


def test_only_added_lines_select_diagnostics_and_new_errors_block():
    original = "import os\nvalue = missing\n"
    file = review_context.PythonFile(original)
    changed = review_context.added_lines("@@ -1 +1,2 @@\n import os\n+value = missing", 1)
    assert changed == {2}
    finding = file.focus(changed)
    assert finding.rule == "F821"
    assert file.check(original, finding) == "diagnostic_unresolved"
    assert file.check("import os\nvalue = other\n", finding) == "new_lint_error"
    assert file.check("import os\nvalue = 1\n", finding) is None


def test_context_for_fragment_and_empty_input():
    file = review_context.PythonFile(
        "def average(scores):\n    total = sum(scores)\n    return total / len(scores)\n"
    )
    assert file.focus({3}).rule == "empty-input"
    assert file.focus({2}) is None
    context = file.context(3, 3, 3, "scores", False)[0].text
    assert "def average" in context and "return total" not in context


def test_document_snapshot_expires_at_run_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("CRITIQUE_KNOWLEDGE_DB", str(tmp_path / "test.db"))
    knowledge.ingest("acme/a", "policy.md", b"Billing decimal rounding")
    cache = {}
    assert knowledge.retrieve("acme/a", "billing", cache=cache)
    assert not knowledge.retrieve("acme/b", "billing", cache=cache)
    knowledge.ingest("acme/a", "policy.md", b"Database migrations")
    assert not knowledge.retrieve("acme/a", "billing", cache={})


def test_history_requires_same_repository_and_all_gates(tmp_path):
    store = Runs(tmp_path / "runs.db")
    gates = {f"G{i}": {"passed": True} for i in range(1, 7)}
    record = {"gate_results": gates, "file_path": "billing.py", "proposed_code": "price = Decimal(value)"}
    with store._connection() as db:
        db.execute("INSERT INTO runs(id,repo,finished) VALUES('one','acme/a',1)")
        for passed in (True, False):
            gates["G5"]["passed"] = passed
            db.execute("INSERT INTO hunks(run,action,data) VALUES('one','committed',?)", (json.dumps(record),))
    assert not list(store.verified_examples("acme/b"))
    examples = list(store.verified_examples("acme/a"))
    assert len(examples) == 1
    assert review_context.similar_fix(examples, "price Decimal", "prices.py")
    assert not review_context.similar_fix(examples, "database", "storage.py")
