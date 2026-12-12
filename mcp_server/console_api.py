"""Read-only review projections and isolated console server."""
import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import date, datetime

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from mcp_server.console_log import ROOT, log_path, redact

ACTIONS = {
    "reviewed": "reviewed", "committed": "committed", "suggestion_posted": "suggested",
    "downgraded_to_suggestion": "suggested", "skipped": "skipped",
    "suggestion_failed": "failed", "downgrade_comment_failed": "failed",
}
GATES = [f"G{i}" for i in range(1, 7)]
METRICS = {
    "fix_recommendation": ("exact_match", "edit_similarity"),
    "review_comment_generation": ("rouge_l", "generic_baseline"),
    "defect_detection": ("accuracy", "majority_baseline"),
}


def _lines(path):
    try:
        with path.open("rb") as stream:
            for line in stream:
                try:
                    data = json.loads(line.decode("utf8")) if line.endswith(b"\n") else None
                    if isinstance(data, dict):
                        json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
                        yield redact(data)
                    else:
                        yield None
                except (ValueError, RecursionError):
                    yield None
    except FileNotFoundError:
        return
    except OSError:
        raise HTTPException(503, "Review data unavailable") from None


def _valid(row):
    if not row or not isinstance(row.get("hunk_id"), str) or not row["hunk_id"].strip():
        return False
    if not isinstance(row.get("final_action"), str) or row["final_action"] not in ACTIONS:
        return False
    text = ("repo", "title", "head_sha", "timestamp", "file_path", "original_code", "diff",
            "proposed_code", "model_comment", "label", "groq_label", "classification_reason", "reason", "downgrade_reason",
            "commit_url", "comment_url", "commit_sha", "detection_rejection", "repair_operation", "repair_source")
    if any(row.get(k) is not None and not isinstance(row[k], str) for k in text):
        return False
    if row.get("timestamp"):
        try:
            datetime.fromisoformat(row["timestamp"])
        except ValueError:
            return False
    if not isinstance(row.get("references", []), list) or not all(isinstance(v, str) for v in row.get("references", [])):
        return False
    if row.get("review_status") is not None and not isinstance(row["review_status"], str):
        return False
    gates = row.get("gate_results", {})
    return isinstance(gates, dict) and all(
        key in GATES and isinstance(value, dict) and type(value.get("passed")) is bool
        and isinstance(value.get("reason", ""), str) for key, value in gates.items())


def _evaluation(path):
    results = {}
    invalid = 0
    for row in _lines(path):
        found = False
        for task, keys in METRICS.items():
            source = (row or {}).get(task)
            if row and row.get("task") == task:
                source = row.get("metrics", row)
            if isinstance(source, dict):
                for key in keys:
                    if type(source.get(key)) in (float, int):
                        results[key] = source[key]
                        found = True
        invalid += not found
    return results, invalid


def _page(items, page: int, size: int):
    return {"items": items[(page - 1) * size:page * size], "total": len(items), "page": page}


def console_router(*, demo=False, path=None, evaluation=None):
    router = APIRouter(prefix="/api")

    def records():
        if demo:
            from mcp_server.console_demo import samples
            return samples(), 0
        rows, invalid = [], 0
        for row in _lines(path or log_path()):
            if _valid(row):
                rows.append(row)
            else:
                invalid += 1
        return rows[::-1], invalid

    def filtered(action: str = "", label: str = "", repo: str = "", q: str = "",
                 date_from: date | None = None, date_to: date | None = None):
        rows, invalid = records()
        groups = {}
        selected = []
        for row in rows:
            name = row.get("repo") or ""
            number = row.get("pr_number")
            number = number if type(number) is int and number > 0 else None
            day = (row.get("timestamp") or "")[:10]
            outcome = ACTIONS[row["final_action"]]
            if action and action != outcome or label and label != row.get("label", row.get("groq_label")):
                continue
            if repo and repo.casefold() != name.casefold():
                continue
            if q.casefold() not in f"{name} #{number or ''}".casefold():
                continue
            if date_from and day < date_from.isoformat() or date_to and (not day or day > date_to.isoformat()):
                continue
            known = bool(name and number)
            key = hashlib.sha256(f"{name.casefold()}#{number}".encode()).hexdigest()[:24] if known else "unavailable"
            group = groups.setdefault(key, dict(id=key, repo=name if known else None, number=number if known else None,
                                               title=row.get("title"), timestamp=row.get("timestamp"), counts=Counter(dict.fromkeys(("committed", "suggested", "skipped", "failed"), 0))))
            group["counts"][outcome] += 1
            selected.append({"pr_id": key, "action": outcome, "raw": row})
        return selected, groups, {"demo": demo, "invalid_lines": invalid, "records": len(rows)}

    @router.get("/prs")
    def prs(data=Depends(filtered), page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100)):
        _, groups, meta = data
        return {**meta, **_page(list(groups.values()), page, size)}

    @router.get("/prs/{pr_id}/hunks")
    def hunks(pr_id: str, data=Depends(filtered), page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=100)):
        rows, groups, meta = data
        return {**meta, "pr": groups.get(pr_id), **_page([r for r in rows if r["pr_id"] == pr_id], page, size)}

    @router.get("/hunks/{hunk_id:path}")
    def hunk(hunk_id: str):
        rows, invalid = records()
        for row in rows:
            if row["hunk_id"] == hunk_id:
                return {"demo": demo, "invalid_lines": invalid, "raw": row}
        raise HTTPException(404, "Hunk unavailable")

    @router.get("/stats")
    def stats(data=Depends(filtered)):
        rows, groups, meta = data
        blocked = Counter()
        for item in rows:
            row = item["raw"]
            if row["final_action"] in ("downgraded_to_suggestion", "downgrade_comment_failed"):
                gate = next((g for g in GATES if row.get("gate_results", {}).get(g, {}).get("passed") is False), None)
                match = re.match(r"(G[1-6]):", row.get("downgrade_reason") or "")
                blocked[gate or (match[1] if match else "unavailable")] += 1
        scores, bad = ({}, 0) if demo else _evaluation(evaluation or ROOT / "evaluation/eval_results.jsonl")
        return {**meta, "prs": len(groups.keys() - {"unavailable"}), "hunks": len(rows),
                "counts": {**dict.fromkeys(("committed", "suggested", "skipped", "failed"), 0), **Counter(r["action"] for r in rows)}, "downgrades": blocked,
                "evaluation": scores, "invalid_evaluation_lines": bad}

    return router


def create_console(*, demo=False, path=None, evaluation=None):
    app = FastAPI(title="CodeMentor Review Console")
    app.include_router(console_router(demo=demo, path=path, evaluation=evaluation))

    @app.get("/api/health")
    def health():
        return {"status": "ready", "demo": demo}

    return app


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true")
    uvicorn.run(create_console(demo=parser.parse_args().demo), host="127.0.0.1", port=8010)
