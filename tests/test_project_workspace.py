"""Offline integration checks from document upload to a queued review."""
import io
import json
import time
import zipfile
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from mcp_server import hunk_review, knowledge, routing, workspace
from mcp_server.admin_auth import AdminAuthStore
from mcp_server.credential_store import CredentialStore
from mcp_server.github_policy import RepositoryActionConfig
from mcp_server.http_api import ReviewFixService, create_app
from mcp_server.state import LifecycleState

ROOT = "/api/admin/github/repositories/acme/demo"
HEAD, BASE = "a" * 40, "b" * 40


def test_unchanged_file_read_retries_only_the_affected_lines(monkeypatch):
    source = ('def load(path):\n    stream = open(path, "r")\n'
              '    result = parse(stream.read())\n    return result\n')
    patch = "@@ -0,0 +1,4 @@\n" + "\n".join("+" + line for line in source.splitlines())
    provider = Mock()
    provider.detect_hunk.return_value = '{"status":"issue","line":2,"issue":"File left open.","instruction":"Use a context manager."}'
    provider.retry_replacement.return_value = (
        '    with open(path, "r") as stream:\n        result = parse(stream.read())'
    )
    monkeypatch.setattr(hunk_review, "get_provider", lambda name: provider)
    route = Mock(return_value={"final_action": "suggestion_posted"})
    monkeypatch.setattr(routing, "route_hunk", route)
    store = Mock()
    store.record_action.return_value = True, "action"
    event = dict(owner="test", repository="repo", head_sha=HEAD, base_sha=BASE,
                 number=1, delivery_id="local", rag=False)
    hunk_review._review_hunk(event, store, "offline", RepositoryActionConfig(), "topic",
                             "sample.py", source, patch, False)
    provider.retry_replacement.assert_called_once()
    assert "return result" not in provider.retry_replacement.call_args.args[0]
    assert route.call_args.kwargs["patched_code"] == (
        "def load(path):\n" + provider.retry_replacement.return_value + "\n    return result\n"
    )
    assert not route.call_args.kwargs["allow_commit"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CRITIQUE_KNOWLEDGE_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("AI_CODE_REVIEWER_WEBHOOK_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "offline-token")
    auth = AdminAuthStore(tmp_path / "auth.db")
    auth.complete_setup(auth.startup(), "local only password")
    session, _ = auth.create_session()
    app = create_app(ReviewFixService(state=LifecycleState()), admin_auth=auth, credentials=CredentialStore())
    with TestClient(app, headers={"Origin": "http://127.0.0.1:5173"}) as browser:
        browser.cookies.set("acr_admin_session", session)
        yield browser


def test_repository_documents(client):
    url = ROOT + "/documents"
    body = b"Always use Decimal for billing totals."
    response = client.put(url, params={"name": "payments.md"}, content=body)
    assert response.status_code == 200
    assert client.put(url, params={"name": "other.txt"}, content=body).status_code == 409
    assert client.put(url, params={"name": "bad.pdf"}, content=b"broken").status_code == 422
    assert client.put(url, params={"name": "big.txt"}, content=b"x"*(knowledge.MAX_UPLOAD+1)).status_code == 413
    assert not knowledge.retrieve("other/demo", "billing")
    assert not knowledge.retrieve("acme/demo", "unrelated")
    assert knowledge.retrieve("Acme/Demo", "billing")[0].rule_identifier.startswith("payments.md")
    reference = knowledge.retrieve("acme/demo", "billing")[0].evidence_id
    assert client.get(f"{url}/{reference}").json()["text"] == body.decode()
    assert client.get(f"{ROOT}/documents/{reference}".replace("acme/demo", "other/demo")).status_code == 404
    items = client.put(url, params={"name": "payments.md"}, content=b"Use integer minutes").json()
    assert client.get(f"{url}/{reference}").status_code == 404
    assert len(items) == 1 and not knowledge.retrieve("acme/demo", "billing")
    assert client.delete(url + "/" + items[0]["digest"]).json() == []
    client.cookies.clear()
    assert client.get(url).status_code == 401


def test_docx(client):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("word/document.xml", '<document xmlns="word"><p><t>Decimal prices</t></p></document>')
    assert client.put(ROOT + "/documents?name=costs.docx", content=data.getvalue()).status_code == 200
    assert knowledge.retrieve("acme/demo", "prices")[0].text == "Decimal prices"


def test_manual_queue_pins_revision_retrieves_and_deduplicates(client, monkeypatch, tmp_path):
    github = Mock()
    github._get.return_value = ([{"name": "release/one"}], {})
    github.get_pull.return_value = {
        "title": "Billing", "state": "open", "head": {"sha": HEAD, "ref": "topic",
                                                     "repo": {"full_name": "acme/demo"}},
        "base": {"sha": BASE},
    }
    github.get_files.return_value = ([{"filename": "billing.py", "status": "modified", "additions": 1,
                                           "deletions": 1, "patch": "@@ -1 +1 @@\n-total = False\n+total = bool == None"}], False, 1, None)
    github.get_file.return_value = "total = bool == None\n"
    for module in (workspace, hunk_review):
        monkeypatch.setattr(module, "GitHubRESTClient", lambda token: github)
    assert client.get(ROOT + "/branches").json()["branches"] == ["release/one"]
    path = ROOT + "/pulls/2"
    preview = client.get(path + "/preview").json()
    assert preview["files"][0]["filename"] == "billing.py"
    revision = {"base": BASE, "head": HEAD}
    monkeypatch.setattr(workspace, "load_repository_action_config", dict)
    assert client.post(path + "/run", json=revision).status_code == 409
    config = {"acme/demo": RepositoryActionConfig(publish_review_comments=True)}
    for module in (workspace, hunk_review):
        monkeypatch.setattr(module, "load_repository_action_config", lambda: config)
    assert client.post(path + "/run", json={"base": BASE, "head": BASE}).status_code == 409
    knowledge.ingest("acme/demo", "style.md", b"Use spaces around billing total assignments")
    model = Mock()
    model.detect_file.return_value = '{"findings":[{"line":1,"rule":"E711"}]}'
    model.retry_replacement.return_value = "total = bool is None"
    monkeypatch.setattr(hunk_review, "get_provider", lambda name: model)
    post = Mock(return_value=True)
    monkeypatch.setattr(routing, "post_suggestion_comment", post)
    first = client.post(path + "/run", json=revision)
    assert first.status_code == 202
    assert client.post(path + "/run", json=revision).json()["duplicate"]
    for _ in range(100):
        job = client.get("/api/admin/webhook/deliveries").json()["deliveries"][0]
        if job["status"] not in ("pending", "running"):
            break
        time.sleep(.02)
    assert job["status"] == "completed"
    assert model.retry_replacement.call_args.kwargs["references"][0].text.startswith("Use spaces")
    post.assert_called_once()
    record = json.loads((tmp_path / "log.jsonl").read_text())
    assert record["references"] == ["style.md · section 1"]
    assert record["final_action"] == "suggestion_posted"
    assert client.get("/api/stats").json()["counts"]["suggested"] == 1


@pytest.mark.parametrize(("replacement", "reason"), [
    ("+import os\n print(1)", "diff_in_replacement"),
    ("print(", "invalid_python_replacement"),
])
def test_bad_model_fix_stops_before_publication(monkeypatch, tmp_path, replacement, reason):
    monkeypatch.setenv("CRITIQUE_KNOWLEDGE_DB", str(tmp_path / "docs.db"))
    provider = Mock()
    provider.detect_hunk.return_value = '{"status":"issue","line":1,"issue":"Unused import.","instruction":"Remove unused import."}'
    provider.retry_replacement.return_value = replacement
    monkeypatch.setattr(hunk_review, "get_provider", lambda name: provider)
    emit = Mock()
    monkeypatch.setattr(routing, "_emit_log", emit)
    store = Mock()
    result = hunk_review._review_hunk(
        {"owner": "acme", "repository": "demo", "head_sha": HEAD},
        store, "offline", None, "topic", "sample.py", "import os\nprint(1)\n",
        "@@ -1 +1,2 @@\n+import os\n print(1)", True)
    assert result == "skipped"
    assert emit.call_args.args[0]["reason"] == reason
    assert emit.call_args.args[0]["model_comment"] == "Unused import. Remove unused import."
    store.record_action.assert_not_called()


def test_signed_in_read_only_review_uses_knowledge_and_saves_history(client, monkeypatch):
    from mcp_server.github_pr import GitHubRESTClient

    knowledge.ingest("acme/demo", "style.md", b"Billing amounts must use Decimal.")
    monkeypatch.setattr(GitHubRESTClient, "get_pull", lambda self, ref: {
        "number": 2, "title": "Billing", "state": "open", "changed_files": 1,
        "base": {"sha": BASE, "repo": {"name": "demo", "owner": {"login": "acme"}}},
        "head": {"sha": HEAD},
    })
    monkeypatch.setattr(GitHubRESTClient, "get_files", lambda *args, **kwargs: ([
        {"filename": "billing.py", "status": "modified", "additions": 1, "deletions": 1,
         "patch": "@@ -1 +1 @@\n-billing = 1\n+billing = 2"}], False, 1, None))
    monkeypatch.setattr(GitHubRESTClient, "get_file", lambda *args, **kwargs: "billing = 2\n")
    provider = Mock()
    provider.model = "local"
    provider.analyze_code.return_value = '{"summary":"Review complete","findings":[]}'
    monkeypatch.setattr(ReviewFixService, "_get_provider", lambda *args: provider)
    monkeypatch.setattr(ReviewFixService, "configured_provider_name", lambda *args: "qwen_local")
    result = client.post("/api/github/pr-reviews", json={"url": "https://github.com/acme/demo/pull/2"})
    assert result.status_code == 200
    assert "Decimal" in str(provider.analyze_code.call_args)
    pr = client.get("/api/prs").json()["items"][0]
    assert pr["counts"]["reviewed"] == 1 and pr["counts"]["suggested"] == 0
    log = client.get(f"/api/prs/{pr['id']}/hunks").json()["items"][0]["raw"]
    assert log["references"] == ["style.md · section 1"]
