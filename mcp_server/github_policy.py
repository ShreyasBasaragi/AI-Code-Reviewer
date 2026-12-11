"""Fail-closed repository policy for narrowly scoped GitHub actions.

Policy is loaded only from an administrator-selected local JSON file. Nothing in
the PR, repository contents, webhook body, or model response can change it.
"""

from __future__ import annotations

import json
import os
import re
import stat
import hashlib
import tempfile
import threading
try:
    import fcntl
except ImportError:
    fcntl = None
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional



POLICY_VERSION = "github-action-policy-v1"
_CATEGORIES = frozenset({"style", "naming", "formatting"})
_PROTECTED_DEFAULTS = (".github/", "migrations/", "infra/", "security/", "auth/")
_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_SHA = re.compile(r"^[0-9a-fA-F]{40,64}$")
_POLICY_LOCK = threading.RLock()


def policy_file_path(path: Optional[str] = None) -> Path:
    configured = path or os.getenv("GITHUB_ACTION_POLICY_PATH")
    if configured:
        return Path(configured).expanduser()
    state = Path(os.getenv("AI_CODE_REVIEWER_STATE_DIR", str(
        Path.home() / "Library" / "Application Support" / "AI Code Reviewer" if sys_platform_is_darwin()
        else Path.home() / ".local" / "state" / "ai-code-reviewer"))).expanduser()
    return state / "github-action-policy.json"


def sys_platform_is_darwin() -> bool:
    import sys
    return sys.platform == "darwin"


@dataclass(frozen=True)
class RepositoryActionConfig:
    publish_review_comments: bool = False
    enable_autonomous_fixes: bool = False
    allowed_low_risk_categories: tuple[str, ...] = ()
    confidence_threshold: float = 0.80
    max_changed_lines: int = 3
    protected_paths: tuple[str, ...] = _PROTECTED_DEFAULTS
    permitted_branches: tuple[str, ...] = ()
    required_checks: tuple[str, ...] = ("syntax", "static", "behavioral", "ci")
    allow_source_sharing: bool = False
    required_github_checks: tuple[str, ...] = ()


def load_repository_action_config(path: Optional[str] = None) -> dict[str, RepositoryActionConfig]:
    """Load an administrator-owned policy file; any malformed policy disables all writes."""
    policy_path = policy_file_path(path)
    try:
        info = policy_path.stat()
        # Refuse group/world writable config; the service account must own it.
        if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            return {}
        raw = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict) or set(raw) != {"version", "repositories"}:
        return {}
    if raw.get("version") != POLICY_VERSION or not isinstance(raw.get("repositories"), dict):
        return {}
    configs: dict[str, RepositoryActionConfig] = {}
    for identity, value in raw["repositories"].items():
        if not isinstance(identity, str) or not _REPO.fullmatch(identity) or not isinstance(value, dict):
            continue
        config = _parse_repository_config(value)
        if config is not None:
            configs[identity.casefold()] = config
    return configs


def read_policy_document(path: Optional[str] = None) -> tuple[dict[str, Any], str]:
    """Return validated raw policy and a SHA revision for optimistic writes."""
    target = policy_file_path(path)
    try:
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o022)):
            raise ValueError("policy_file_permissions_invalid")
        raw_bytes = target.read_bytes()
        raw = json.loads(raw_bytes.decode("utf-8"))
    except FileNotFoundError:
        raw_bytes = b""
        raw = {"version": POLICY_VERSION, "repositories": {}}
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("policy_file_unavailable_or_invalid") from exc
    if not isinstance(raw, dict) or set(raw) != {"version", "repositories"} or raw.get("version") != POLICY_VERSION or not isinstance(raw.get("repositories"), dict):
        raise ValueError("policy_document_invalid")
    canonical: dict[str, Any] = {}
    seen: set[str] = set()
    for identity, value in raw["repositories"].items():
        if not isinstance(identity, str) or not _REPO.fullmatch(identity) or not isinstance(value, dict) or _parse_repository_config(value) is None:
            raise ValueError("policy_repository_invalid")
        key = identity.casefold()
        if key in seen:
            raise ValueError("policy_repository_duplicate")
        seen.add(key)
        canonical[key] = value
    raw["repositories"] = canonical
    return raw, hashlib.sha256(raw_bytes).hexdigest()


def update_policy_repository(repository: str, config: Mapping[str, Any], *, expected_revision: str,
                             delete: bool = False, path: Optional[str] = None) -> tuple[dict[str, Any], str]:
    """Validate and atomically update one repository in the canonical policy file."""
    if not isinstance(repository, str) or not _REPO.fullmatch(repository):
        raise ValueError("repository_identity_invalid")
    normalized = "/".join(part.lower() for part in repository.split("/"))
    if not delete and (not isinstance(config, Mapping) or _parse_repository_config(dict(config)) is None):
        raise ValueError("repository_policy_invalid")
    target = policy_file_path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent = target.parent.stat()
    if (hasattr(os, 'getuid') and parent.st_uid != os.getuid()) or not stat.S_ISDIR(parent.st_mode):
        raise ValueError("policy_directory_owner_invalid")
    if os.name != "nt" and parent.st_mode & 0o077:
        os.chmod(target.parent, 0o700)
    lock_path = target.with_suffix(target.suffix + ".lock")
    with _POLICY_LOCK:
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        lock_fd = os.open(lock_path, flags, 0o600)
        try:
            lock_info = os.fstat(lock_fd)
            if (hasattr(os, 'getuid') and lock_info.st_uid != os.getuid()) or not stat.S_ISREG(lock_info.st_mode):
                raise ValueError("policy_lock_owner_invalid")
            if hasattr(os, 'fchmod'):
                os.fchmod(lock_fd, 0o600)
            if fcntl is not None:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
            raw, current_revision = read_policy_document(str(target))
            if not hmac_compare(current_revision, expected_revision):
                raise ValueError("policy_revision_conflict")
            if delete:
                raw["repositories"].pop(normalized, None)
            else:
                parsed = _parse_repository_config(dict(config))
                assert parsed is not None
                raw["repositories"][normalized] = {
                    "publish_review_comments": parsed.publish_review_comments,
                    "enable_autonomous_fixes": parsed.enable_autonomous_fixes,
                    "allowed_low_risk_categories": list(parsed.allowed_low_risk_categories),
                    "confidence_threshold": parsed.confidence_threshold,
                    "max_changed_lines": parsed.max_changed_lines,
                    "protected_paths": list(parsed.protected_paths),
                    "permitted_branches": list(parsed.permitted_branches),
                    "required_checks": list(parsed.required_checks),
                    "allow_source_sharing": parsed.allow_source_sharing,
                    "required_github_checks": list(parsed.required_github_checks),
                }
            data = (json.dumps(raw, sort_keys=True, indent=2) + "\n").encode("utf-8")
            descriptor, temporary = tempfile.mkstemp(prefix=".github-policy-", dir=target.parent)
            try:
                if hasattr(os, 'fchmod'):
                    os.fchmod(descriptor, 0o600)
                with os.fdopen(descriptor, "wb") as output:
                    output.write(data)
                    output.flush()
                    os.fsync(output.fileno())
                if target.exists():
                    existing = target.lstat()
                    if not stat.S_ISREG(existing.st_mode) or (hasattr(os, 'getuid') and existing.st_uid != os.getuid()):
                        raise ValueError("policy_file_owner_invalid")
                os.replace(temporary, target)
                if os.name == "nt":
                    return raw, hashlib.sha256(data).hexdigest()
                dir_fd = os.open(target.parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            revision = hashlib.sha256(data).hexdigest()
            return raw, revision
        finally:
            if fcntl is not None:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)


def hmac_compare(left: str, right: str) -> bool:
    import hmac
    return hmac.compare_digest(left, right)


def _parse_repository_config(raw: dict[str, Any]) -> Optional[RepositoryActionConfig]:
    allowed = {
        "publish_review_comments", "enable_autonomous_fixes", "allowed_low_risk_categories",
        "confidence_threshold", "max_changed_lines", "protected_paths",
        "permitted_branches", "required_checks", "allow_source_sharing", "required_github_checks",
    }
    if set(raw) - allowed:
        return None
    for key in ("publish_review_comments", "enable_autonomous_fixes", "allow_source_sharing"):
        if key in raw and not isinstance(raw[key], bool):
            return None
    categories = raw.get("allowed_low_risk_categories", [])
    if (not isinstance(categories, list) or any(not isinstance(v, str) for v in categories)
            or not set(categories).issubset(_CATEGORIES)):
        return None
    threshold = raw.get("confidence_threshold", 0.80)
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0.80 <= threshold <= 1:
        return None
    line_limit = raw.get("max_changed_lines", 3)
    if isinstance(line_limit, bool) or not isinstance(line_limit, int) or not 1 <= line_limit <= 3:
        return None
    def strings(name: str, default: tuple[str, ...]) -> Optional[tuple[str, ...]]:
        value = raw.get(name, list(default))
        if not isinstance(value, list) or any(not isinstance(item, str) or not item or len(item) > 200 for item in value):
            return None
        if any(".." in item.split("/") or "\\" in item or item.startswith("/") for item in value):
            return None
        return tuple(value)
    protected = strings("protected_paths", _PROTECTED_DEFAULTS)
    branches = strings("permitted_branches", ())
    checks = strings("required_checks", ("syntax", "static", "behavioral", "ci"))
    github_checks = strings("required_github_checks", ())
    if protected is None or branches is None or checks is None or github_checks is None:
        return None
    if not set(checks).issubset({"syntax", "static", "behavioral", "ci"}):
        return None
    if not {"syntax", "static", "behavioral", "ci"}.issubset(checks):
        return None
    return RepositoryActionConfig(
        publish_review_comments=raw.get("publish_review_comments", False),
        enable_autonomous_fixes=raw.get("enable_autonomous_fixes", False),
        allowed_low_risk_categories=tuple(categories),
        confidence_threshold=float(threshold),
        max_changed_lines=line_limit,
        protected_paths=tuple(dict.fromkeys((*_PROTECTED_DEFAULTS, *protected))),
        permitted_branches=branches,
        required_checks=checks,
        allow_source_sharing=raw.get("allow_source_sharing", False),
        required_github_checks=github_checks,
    )
