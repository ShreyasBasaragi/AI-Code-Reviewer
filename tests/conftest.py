"""Keep offline tests isolated from the operator's local state."""
import pytest


@pytest.fixture(autouse=True)
def isolated_local_state(tmp_path, monkeypatch):
    from mcp_server.lifecycle_store import SQLiteLifecycleStore
    from mcp_server.state import PROCESS_STATE

    monkeypatch.setattr(PROCESS_STATE, "persistence_store", SQLiteLifecycleStore(tmp_path / "mcp.sqlite3"))
    monkeypatch.setenv("CRITIQUE_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(tmp_path / "reviews.jsonl"))
    monkeypatch.delenv("CRITIQUE_CHROMA_DIR", raising=False)
