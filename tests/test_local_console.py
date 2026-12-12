import threading
import time
from difflib import unified_diff
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.console import api
from app.console.jobs import Worker
from mcp_server import hunk_review, knowledge, routing
from mcp_server.github_pr import GitHubPRException
from start_critique import check_host

TOKEN = "ghp_exampleSecret123456"
BASE = "/api/repos/acme/demo"
PATH = BASE + "/pulls/2"
REV = {"base": "a" * 40, "head": "b" * 40}


@pytest.fixture
def console(monkeypatch, tmp_path):
    monkeypatch.setenv("CRITIQUE_KNOWLEDGE_DB", str(tmp_path / "docs.sqlite3"))
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("CRITIQUE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GITHUB_ACTION_POLICY_PATH", str(tmp_path / "policy"))
    gh = Mock()
    gh.get_authenticated_user.return_value = {"login": "alice", "scopes": "repo"}
    gh.list_accessible_repositories.return_value = [{"full_name": "acme/demo"}]
    gh.get_pull.return_value = {
        "number": 2,
        "state": "open",
        "title": "Billing " + TOKEN,
        "head": {
            "sha": REV["head"],
            "ref": "topic",
            "repo": {"full_name": "acme/demo"},
        },
        "base": {"sha": REV["base"]},
        "changed_files": 1,
    }
    gh._get.return_value = (
        [
            {
                "number": 2,
                "title": "Billing",
                "user": {"login": "alice"},
                "updated_at": "now",
            }
        ],
        {},
    )
    for module in (api, hunk_review):
        monkeypatch.setattr(module, "GitHubRESTClient", lambda token: gh)
    app = api.create_app(tmp_path / "test.db", start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["X-CSRF-Token"] = client.get("/api/session").json()["csrf"]
        yield client, app.state.store, gh


def connect(client):
    r = client.put("/api/connection", json={"value": TOKEN})
    assert r.status_code == 200 and TOKEN not in r.text
    assert r.json()["suffix"] == TOKEN[-4:]


def test_host_csrf_and_origin(console, capsys):
    client, _, _ = console
    check_host("localhost", False)
    with pytest.raises(SystemExit):
        check_host("0.0.0.0", False)
    check_host("0.0.0.0", True)
    assert "no authentication" in capsys.readouterr().out
    for headers in (
        {"Host": "evil.test"},
        {"Origin": "https://evil.test"},
        {"X-CSRF-Token": "wrong"},
    ):
        assert client.delete("/api/connection", headers=headers).status_code == 403
    del client.headers["X-CSRF-Token"]
    assert client.delete("/api/connection").status_code == 403
    assert (
        "frame-ancestors"
        in client.get("/api/session").headers["Content-Security-Policy"]
    )


def test_validation_and_encryption(console, monkeypatch):
    client, store, gh = console
    connect(client)
    assert store.token() == TOKEN and TOKEN.encode() not in store.path.read_bytes()
    assert TOKEN not in client.get("/api/session").text
    gh.get_authenticated_user.side_effect = GitHubPRException("invalid", 401, "bad")
    r = client.put("/api/connection", json={"value": TOKEN + "bad"})
    assert r.status_code == 401 and TOKEN not in r.text and store.token() == TOKEN
    monkeypatch.delenv("CRITIQUE_ENCRYPTION_KEY")
    assert client.put("/api/connection", json={"value": TOKEN}).status_code == 409
    assert client.delete("/api/connection").is_success


def test_listing_and_queue(console):
    client, store, _ = console
    connect(client)
    assert client.get("/api/repos").json()[0]["full_name"] == "acme/demo"
    listing = client.get(BASE + "/pulls?q=Bill")
    assert listing.json()["items"][0]["files"] == 1 and TOKEN not in listing.text
    key = client.post(PATH, json=REV).json()["id"]
    assert client.post(PATH, json=REV).status_code == 409
    assert client.post("/api/runs/" + key + "/cancel").is_success
    assert store.claim_next() is None
    assert client.get("/api/activity").json()["events"][0]["status"] == "cancelled"
    assert client.post(PATH, json=REV).status_code == 202


def test_reference_docs_preference_can_change_during_a_review(console):
    client, store, _ = console
    connect(client)
    run_id = client.post(PATH, json=REV).json()["id"]
    options = {"rag": True, "auto": False, "sharing": False}
    response = client.put(BASE + "/options", json=options)
    assert response.status_code == 200
    assert response.json() == options
    assert client.get(BASE).json()["options"]["rag"]
    assert not store.rows("SELECT rag FROM runs WHERE id=?", run_id)[0]["rag"]
    assert client.put(BASE + "/options", json={**options, "sharing": True}).status_code == 409


def test_documents(console, monkeypatch):
    client, _, _ = console
    upload = BASE + "/docs?filename="
    for name, content in [
        ("a.exe", b"plain"),
        ("../a.md", b"text"),
        ("a.md", b"\0binary"),
        ("a.pdf", b"fake"),
    ]:
        assert client.put(upload + name, content=content).status_code == 422
    data = b"Billing totals use Decimal"
    assert client.put(upload + "billing.rst", content=data).is_success
    digest = client.get(BASE).json()["documents"][0]["digest"]
    evidence, = knowledge.retrieve("acme/demo", "billing")
    section_path = "/sections/" + evidence.evidence_id
    assert client.get(BASE + section_path).json() == {"name": "billing.rst", "text": data.decode()}
    assert client.get("/api/repos/acme/other" + section_path).status_code == 404
    assert not knowledge.retrieve("acme/other", "billing")
    assert client.get(BASE + "/docs/" + digest).content == data
    assert client.get("/api/repos/acme/other/docs/" + digest).status_code == 404
    client.delete(BASE + "/docs/" + digest)
    assert client.get(BASE + section_path).status_code == 404
    assert not knowledge.retrieve("acme/demo", "billing")
    monkeypatch.setattr(knowledge, "MAX_UPLOAD", 5)
    assert client.put(upload + "a.txt", content=data).status_code == 413


def test_local_historical_console_can_read_review_totals(console):
    client, _, _ = console
    response = client.get("/api/stats")
    assert response.status_code == 200
    assert response.json()["hunks"] == 0


@pytest.mark.parametrize("rag", [False, True])
def test_run_pipeline(console, monkeypatch, tmp_path, rag):
    client, store, gh = console
    connect(client)
    assert not client.get(BASE).json()["options"]["rag"]
    assert client.put(
        BASE + "/options", json={"auto": False, "sharing": True, "rag": rag}
    ).is_success
    knowledge.ingest("acme/demo", "billing.md", b"Billing total rule")
    gh.get_files.return_value = (
        [{"filename": "billing.py", "patch": "@@ -1 +1 @@\n-total = False\n+total = bool == None"}],
        False,
        1,
        None,
    )
    gh.get_file.return_value = "total = bool == None\n"
    model = Mock()
    model.detect_file.return_value = '{"findings":[{"line":1,"rule":"E711"}]}'
    model.retry_replacement.return_value = "total = bool is None"
    monkeypatch.setattr(hunk_review, "get_provider", lambda name: model)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(routing, "classify_with_groq", lambda *a: "easy")
    post = Mock(return_value=True)
    monkeypatch.setattr(routing, "post_suggestion_comment", post)
    key = client.post(PATH, json=REV).json()["id"]
    Worker(store)._process(store.claim_next())
    response = client.get("/api/runs/" + key)
    row = response.json()
    assert (
        TOKEN not in response.text and TOKEN not in (tmp_path / "log.jsonl").read_text()
    )
    assert row["status"] == "done" and bool(row["rag"]) == rag
    assert bool(row["hunks"][0]["raw"].get("references")) == rag
    assert row["hunks"][0]["action"] == "suggested"
    raw = row["hunks"][0]["raw"]
    assert (raw["label"], raw["diagnosis_line"], raw["diagnosis_source"]) == ("hard", 1, "qwen_base")
    post.assert_called_once()
    assert [e["status"] for e in row["events"]] == [
        "queued",
        "fetching diff",
        "reviewing hunks 1 of 1",
        "labelling",
        "generating fix",
        "applying",
        "done",
    ]
    assert client.get("/api/runs?action=suggested").json()["items"][0]["suggested"] == 1
    events = client.get("/api/activity").json()
    assert events["unread"] == 3
    client.post("/api/read/" + str(events["events"][0]["id"]))
    assert client.get("/api/activity").json()["unread"] == 0


@pytest.mark.parametrize("adapter_output", ["unrelated model output", "verified block"])
def test_csv_context_manager_repairs_verified_ruff_line_after_invalid_detection(console, monkeypatch, adapter_output):
    client, store, gh = console
    connect(client)
    before = "import csv\n\n\ndef export(destination, rows):\n    return len(rows)\n"
    opening = '    handle = open(destination, "w", encoding="utf-8", newline="")\n'
    writing = "    csv.writer(handle).writerows(rows)\n"
    closing = "    handle.close()\n"
    source = before.replace("    return", opening + writing + closing + "    return")
    expected = opening.replace("handle = ", "with ").rstrip() + " as handle:\n    " + writing
    patch = "\n".join(list(unified_diff(before.splitlines(), source.splitlines(), lineterm=""))[2:])
    gh.get_files.return_value = ([{"filename": "export.py", "patch": patch}], False, 1, None)
    gh.get_file.return_value = source.replace("\n", "\r\n")
    model = Mock()
    model.detect_file.return_value = '{"findings":[{"line":1,"rule":"SIM115"}]}'
    model.retry_replacement.return_value = expected if adapter_output == "verified block" else adapter_output
    monkeypatch.setattr(hunk_review, "get_provider", lambda name: model)
    post = Mock(return_value=True)
    monkeypatch.setattr(routing, "post_suggestion_comment", post)

    run = client.post(PATH, json=REV)
    assert run.status_code == 202
    Worker(store)._process(store.claim_next())
    detail = client.get("/api/runs/" + run.json()["id"]).json()
    assert detail["status"] == "done"
    assert len(detail["hunks"]) == 1 and detail["hunks"][0]["action"] == "suggested"
    raw = detail["hunks"][0]["raw"]
    assert (raw["label"], raw["diagnosis_line"], raw["diagnosis_source"]) == ("hard", 5, "ruff")
    assert raw["repair_source"] == ("qwen_adapter" if adapter_output == "verified block" else "python_context_manager")
    assert raw["original_code"] == (opening + writing + closing).replace("\n", "\r\n")
    assert model.retry_replacement.call_args.args[0] == (opening + writing + closing).rstrip()
    post.assert_called_once()
    assert post.call_args.kwargs["proposed_code"] == expected.rstrip()
    assert (post.call_args.kwargs["line_start"], post.call_args.kwargs["line_end"]) == (5, 7)


def test_serial_worker_and_checkpoint(console):
    client, store, gh = console
    connect(client)
    started, release, done = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def review(event, token, db):
        calls.append(event["number"])
        if len(calls) == 1:
            started.set()
            release.wait(5)
            assert not event["checkpoint"](2, 2)
            return {"completion_status": "cancelled"}
        done.set()
        return {}

    key = client.post(PATH, json=REV).json()["id"]
    store.enqueue("acme/demo", {**gh.get_pull.return_value, "number": 3}, TOKEN)
    worker = Worker(store, review)
    worker.poll_seconds = 0.02
    worker.start()
    try:
        assert started.wait(5)
        worker.start()
        time.sleep(0.08)
        assert calls == [2]
        client.post("/api/runs/" + key + "/cancel")
        release.set()
        assert done.wait(5) and calls == [2, 3]
        assert client.get("/api/runs/" + key).json()["status"] == "cancelled"
    finally:
        release.set()
        worker.stop()


def test_fifty_documents_per_repository(console):
    client, _, _ = console
    for i in range(50):
        knowledge.ingest(
            "acme/demo", f"{i}.md", f"Policy number {i}".encode(), console=True
        )
    assert (
        client.put(BASE + "/docs?filename=extra.txt", content=b"new").status_code == 422
    )
    assert client.put(BASE + "/docs?filename=0.md", content=b"replaced").is_success
    assert len(knowledge.documents("acme/demo")) == 50
    assert client.put(
        "/api/repos/other/demo/docs?filename=extra.txt", content=b"new"
    ).is_success


def test_failed_job_safe_reason_and_redaction(console):
    client, store, _ = console
    connect(client)
    key = client.post(PATH, json=REV).json()["id"]

    def fail(*args):
        raise RuntimeError(TOKEN)

    Worker(store, fail)._process(store.claim_next())
    with store._connection() as db:
        db.execute(
            "UPDATE runs SET title=? WHERE id=?",
            ("Authorization: Bearer " + TOKEN, key),
        )
    for url in ("/api/activity", "/api/runs", "/api/runs/" + key):
        response = client.get(url)
        assert TOKEN not in response.text and "RuntimeError" not in response.text
    assert response.json()["status"] == "failed"
    assert response.json()["reason"]
