"""Best-effort, per-hunk JSONL logging. Never retain a response body."""
import json
import logging
import os
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 16384
MARKER = "\n… [truncated]"
_context = ContextVar("review_log", default=None)
_lock = Lock()
_observer = ContextVar("run_observer", default=None)


@contextmanager
def observe(callback):
    handle = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(handle)


def stage(name, data=None):
    callback = _observer.get()
    if callback:
        try:
            callback(name, data)
        except Exception as exc:
            _failure(exc)

_SECRET = re.compile(r"(?i)(?:authorization|api[-_ ]?key|token|secret|password|passwd|credential)")
_ASSIGNMENT = re.compile(
    r"""(?ix)(?<![\w-])(?:["']?[\w-]*(?:authorization|api[-_ ]?key|token|secret|password|passwd|credential)["']?\s*[:=]\s*)"""
    r"""(?:"[^"\n]*"|'[^'\n]*'|[^\r\n]+)"""
)
_TOKEN = re.compile(r"(?i)\b(?:(?:bearer|basic|token)\s+\S+|(?:gh[pousr]_|github_pat_|gsk_|sk-|whsec_|AKIA)[\w.-]+)")


def log_path():
    return Path(os.getenv("CRITIQUE_REVIEW_LOG") or ROOT / "logs" / "reviews.jsonl")


def redact(data, extra=None):
    known = [value for key, value in os.environ.items() if _SECRET.search(key) and len(value) >= 6]

    if os.getenv("CRITIQUE_ENCRYPTION_KEY"):
        known.append(os.environ["CRITIQUE_ENCRYPTION_KEY"])
    if extra:
        known.append(extra)

    def clean(value):
        if isinstance(value, dict):
            return {clean(k): clean(v) for k, v in value.items() if not _SECRET.search(k) and "confidence" not in k.lower()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, str):
            for secret in known:
                value = value.replace(secret, "[REDACTED]")
            return _TOKEN.sub("[REDACTED]", _ASSIGNMENT.sub("[REDACTED]", value))
        return value

    return clean(data)


def _failure(exc):
    try:
        print(f"Review logging failed ({type(exc).__name__})", file=sys.stderr)
    except Exception:
        pass


@contextmanager
def hunk_context(event, title, patch, *, redact_token=None):
    fields = {}
    token = _context.set((fields, redact_token))
    try:
        if _observer.get():
            fields["run_id"] = event["delivery_id"]
        fields.update(repo=f"{event.get('owner')}/{event.get('repository')}",
                      pr_number=event.get("number"), title=title,
                      head_sha=event.get("head_sha"), diff=patch)
    except Exception as exc:
        _failure(exc)
    try:
        yield
    finally:
        _context.reset(token)


def original(code):
    context = _context.get()
    if context is not None:
        context[0]["original_code"] = code


def local_diagnosis(line=None, label=None, reason=None, *, source="qwen_base"):
    context = _context.get()
    if context is not None:
        context[0]["diagnosis_source"] = source
        if label:
            context[0].update(classification_source="python_rules", label=label, classification_reason=reason)
        if line is not None:
            context[0]["diagnosis_line"] = line


def capture_response(response, kind):
    context = _context.get()
    if context is None:
        return
    fields = context[0]
    try:
        item = response.json()
        if kind == "commit":
            item = item["commit"]
        fields[kind + "_url"] = item.get("html_url")
        fields[kind + "_id"] = item.get("sha" if kind == "commit" else "id")
    except Exception as exc:
        _failure(exc)


def emit(logger, record):
    try:
        context, secret = _context.get() or ({}, None)
        fields = dict(context)
        if record.get("final_action") != "committed":
            fields.pop("commit_url", None)
            fields.pop("commit_id", None)
        fields["timestamp"] = datetime.now(timezone.utc).isoformat()
        data = redact({**record, **fields}, secret)
        for key in ("diff", "original_code", "proposed_code"):
            if len(data.get(key, "")) > LIMIT:
                data[key] = data[key][:LIMIT - len(MARKER)] + MARKER
        stage("record", data)
        line = json.dumps(data, allow_nan=False)
        try:
            logger.info(line)
        except Exception as exc:
            _failure(exc)
        path = log_path()
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
    except Exception as exc:
        _failure(exc)


def guidance(items):
    context = _context.get()
    if context and items:
        context[0]["references"] = [item.rule_identifier for item in items]
        context[0]["reference_ids"] = [item.evidence_id for item in items]


def manual_review(payload, token):
    """Record read-only results as files, never as published suggestions."""
    try:
        event = {"owner": payload["owner"], "repository": payload["repository_name"],
                 "number": payload["number"], "head_sha": payload["head_sha"]}
        for file in payload["files"]:
            with hunk_context(event, payload["title"], "", redact_token=token):
                findings = file.get("findings", [])
                emit(logging.getLogger("critique.manual"), {
                    "hunk_id": f"manual:{payload['head_sha']}:{file['path']}",
                    "file_path": file["path"], "final_action": "reviewed",
                    "review_status": file["review_status"],
                    "reason": file.get("skip_reason") or file.get("error_code"),
                    "model_comment": file.get("review_summary", ""),
                    "findings": [{key: item.get(key) for key in (
                        "title", "explanation", "recommended_fix", "corrected_code", "evidence_ids")}
                        for item in findings],
                    "reference_ids": [item.get("evidence_id") for item in file.get("evidence", [])
                                      if item.get("source_family") == "project_document" and item.get("rule_identifier")],
                    "references": [item["rule_identifier"] for item in file.get("evidence", [])
                                   if item.get("source_family") == "project_document" and item.get("rule_identifier")],
                })
    except Exception as exc:
        _failure(exc)
