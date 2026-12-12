"""Offline tests of the console reader and best-effort pipeline trace."""
import json
import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from mcp_server import console_log, routing
from mcp_server.console_api import create_console


def write(path, *rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf8")


@pytest.fixture
def client(tmp_path):
    log = tmp_path / "reviews"
    scores = tmp_path / "scores"
    base = dict(repo="a/b", pr_number=2, timestamp="2026-01-04T10:00:00Z", groq_label="easy")
    write(log, dict(base, hunk_id="src/a.py:1", final_action="committed"),
          dict(base, hunk_id="two", final_action="downgraded_to_suggestion",
               gate_results={"G3": {"passed": False, "reason": "no improvement"}}),
          dict(base, repo="c/d", timestamp="2026-01-05T10:00:00Z", hunk_id="three",
               groq_label="hard", final_action="suggestion_posted"))
    write(scores, {"task": "fix_recommendation", "metrics": {"exact_match": 0, "edit_similarity": .73}},
          {"review_comment_generation": {"rouge_l": .4, "generic_baseline": .1}},
          {"defect_detection": {"accuracy": .8, "majority_baseline": .5}})
    return TestClient(create_console(path=log, evaluation=scores))


def test_endpoints(client):
    assert client.get("/api/health").json()["status"] == "ready"
    stats = client.get("/api/stats").json()
    assert (stats["prs"], stats["hunks"], stats["downgrades"]) == (2, 3, {"G3": 1})
    assert stats["evaluation"] == dict(exact_match=0, edit_similarity=.73, rouge_l=.4,
                                        generic_baseline=.1, accuracy=.8, majority_baseline=.5)
    pr = client.get("/api/prs").json()["items"][1]
    assert pr["counts"] == {"committed": 1, "suggested": 1, "skipped": 0, "failed": 0}
    items = client.get(f"/api/prs/{pr['id']}/hunks").json()["items"]
    assert client.get("/api/hunks/src/a.py:1").json()["raw"] == items[1]["raw"]
    assert client.get("/api/hunks/missing").status_code == 404
    assert client.post("/api/prs").status_code == 405


def test_filters_and_pages(client):
    page = client.get("/api/prs?size=1&page=2&q=%232").json()
    assert len(page["items"]) == 1 and page["total"] == 2
    key = page["items"][0]["id"]
    assert client.get(f"/api/prs/{key}/hunks?size=1&page=2").json()["items"][0]["action"] == "committed"
    assert client.get("/api/stats?action=suggested&label=easy&repo=A/B").json()["hunks"] == 1
    assert client.get("/api/prs?date_from=2026-01-05").json()["items"][0]["repo"] == "c/d"
    assert client.get("/api/stats?date_to=2026-01-04").json()["hunks"] == 2
    assert client.get("/api/prs?page=0").status_code == 422


def test_missing_partial_legacy_and_redaction(tmp_path):
    path = tmp_path / "log"
    client = TestClient(create_console(path=path, evaluation=tmp_path / "missing"))
    assert client.get("/api/stats").json()["hunks"] == 0
    write(path, dict(hunk_id="old", final_action="skipped", reason="Authorization: Bearer abcdef",
                     model_comment="ghp_fake123", api_key="never-show"), {}, {"hunk_id": "bad"})
    with path.open("ab") as fh:
        fh.write(b'\n\xff\nnot json\n{"hunk_id":"partial"')
    stats = client.get("/api/stats").json()
    assert stats["invalid_lines"] == 6
    assert (stats["prs"], stats["hunks"]) == (0, 1)
    assert client.get("/api/prs").json()["items"][0]["repo"] is None
    for endpoint in ("hunks/old", "prs/unavailable/hunks"):
        body = client.get("/api/" + endpoint).text
        assert "REDACTED" in body
        assert all(word not in body for word in ("abcdef", "ghp_fake123", "never-show", "Authorization"))


def test_write_caps_and_redaction(tmp_path, monkeypatch):
    path = tmp_path / "trace"
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(path))
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "secret-value-123")
    event = dict(owner="a", repository="b", number=1, head_sha="abc")
    with console_log.hunk_context(event, "secret-value-123", "+ghp_fakeToken\n" + "x"*20000, redact_token="opaque-value"):
        console_log.original("api_key = 'private-123'\n" + "x"*20000)
        console_log.capture_response(SimpleNamespace(json=lambda: {"commit": {"sha": "abc", "html_url": "link"}}), "commit")
        console_log.emit(logging.getLogger(), dict(hunk_id="one", final_action="committed",
                                                 model_comment="opaque-value\nAuthorization: Bearer xyz123"))
    body = path.read_text()
    assert all(s not in body for s in ("ghp_fakeToken", "private-123", "secret-value-123", "opaque-value", "xyz123"))
    row = json.loads(body)
    assert row["repo"] == "a/b" and row["commit_id"] == "abc" and row["commit_url"] == "link"
    for key in ("diff", "original_code"):
        assert len(row[key]) == console_log.LIMIT and row[key].endswith(console_log.MARKER)


@pytest.mark.parametrize("fail", [True, False])
def test_logging_preserves_action(tmp_path, monkeypatch, capsys, fail):
    path = tmp_path if fail else tmp_path / "log"
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(path))
    monkeypatch.setattr(routing, "classify_with_groq", lambda *_: "hard")
    response = SimpleNamespace(status_code=201, json=lambda: {"id": 123, "html_url": "url"})
    monkeypatch.setattr(routing.requests, "post", lambda *a, **kw: response)
    with console_log.hunk_context(dict(owner="a", repository="b", number=3, head_sha="abc"), "title", "patch"):
        result = routing.route_hunk(hunk_id="x", hunk_patch="patch", file_path="f.py",
                                    original_code="old", patched_code="new", model_comment="fix",
                                    pr_number=3, pr_branch="dev", original_head_sha="abc",
                                    commit_id="abc", owner="a", repo="b", line_start=1, line_end=1,
                                    github_token="offline")
    assert result["final_action"] == "suggestion_posted"
    if fail:
        assert "Review logging failed" in capsys.readouterr().err
    else:
        row = json.loads(path.read_text())
        assert row["comment_id"] == 123 and row["comment_url"] == "url"


def test_demo_never_reads_files(tmp_path, monkeypatch):
    from mcp_server import console_api

    monkeypatch.setattr(console_api, "_lines", lambda path: pytest.fail("read real data"))
    client = TestClient(create_console(demo=True, path=tmp_path, evaluation=tmp_path))
    stats = client.get("/api/stats").json()
    assert stats["demo"] and stats["evaluation"] == {}
    assert stats["counts"] == {"committed": 1, "suggested": 3, "skipped": 1, "failed": 0}
    assert stats["downgrades"] == {"G3": 1, "G5": 1}
    assert all(row["repo"] == "sample/critique" for row in client.get("/api/prs").json()["items"])
