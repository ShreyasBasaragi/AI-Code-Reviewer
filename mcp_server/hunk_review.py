"""Review revision-pinned GitHub hunks with the local adapter."""
import ast
import os
import re
from textwrap import indent

from llm.provider_factory import get_provider
from llm.qwen_peft import QwenInferenceError
from mcp_server import behavior_rules, console_log, diagnosis, knowledge, routing, review_context, review_rules, workflow_rules
from mcp_server.github_policy import load_repository_action_config
from mcp_server.github_pr import GitHubRESTClient, PRLimits, PullRequestRef, parse_unified_diff, _HUNK


def _skip(hunk_id, path, reason, comment="", proposal="", *, detection_rejection=None):
    record = dict(hunk_id=hunk_id, file_path=path, model_comment=comment, proposed_code=proposal,
                  gate_results={}, final_action="skipped", reason=reason)
    if detection_rejection:
        record["detection_rejection"] = detection_rejection
    routing._emit_log(record)
    return "skipped"


def _file_read_fix(provider, current, references, changed):
    """Constrain the file-read fix to a verified local transformation."""
    try:
        tree = ast.parse(current)
    except SyntaxError:
        return None
    lines = current.splitlines(keepends=True)
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        for stmt, read in zip(fn.body, fn.body[1:]):
            if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name) and isinstance(stmt.value, ast.Call)
                    and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == "open"
                    and stmt.lineno == stmt.end_lineno and read.lineno == read.end_lineno == stmt.lineno + 1):
                continue
            if stmt.lineno not in changed:
                continue
            name = stmt.targets[0].id
            uses = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == name]
            if len(uses) != 2 or not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                                         and n.func.attr == "read" and n.func.value in uses for n in ast.walk(read)):
                continue
            start, end = stmt.lineno - 1, read.end_lineno
            if lines[start].strip() != ast.get_source_segment(current, stmt):
                continue
            snippet = "".join(lines[start:end])
            comment = "Use a with statement so the file closes even if reading or parsing fails."
            fixed = provider.retry_replacement(snippet, comment, references=references)
            indent = lines[start][:stmt.col_offset]
            expected = (indent + "with " + ast.get_source_segment(current, stmt.value)
                        + " as " + name + ":\n    " + lines[start+1])
            # Accept only the local transformation. Never apply arbitrary retry output.
            if [line.strip() for line in fixed.splitlines()] != [line.strip() for line in expected.splitlines()]:
                return None
            return comment, "".join(lines[:start] + [expected] + lines[end:]).rstrip("\r\n")
    return None


def _diff_echo(code, patch, expected):
    marked = {line for line in patch.splitlines()[1:] if line.startswith(("+", "-"))}
    return any(line.startswith(("@@ ", "+++ ", "--- ")) or (line in marked and line not in expected)
               for line in code.splitlines())


def _detect_file(source, hunks, analysis, token, *, references=(), compatibility=(),
                 path="", python_requirement=None):
    rows = dict(enumerate(source.splitlines(), 1))
    targets = {}
    for hunk in hunks:
        match = _HUNK.match(hunk)
        if match and parse_unified_diff(hunk).status == "mapped":
            first = int(match[3])
            last = first + int(match[4] or 1) - 1
            expected = [line[1:] for line in hunk.splitlines()[1:] if line.startswith((" ", "+"))]
            if 1 <= first <= last <= len(rows) and [rows[i] for i in range(first, last + 1)] == expected:
                changed = {i for i in review_context.added_lines(hunk, first) if rows.get(i, "").strip()}
                if changed:
                    targets[hunk] = (first, last, changed)
    if not targets:
        return {}
    provider = None
    lint = (analysis.lint or []) if analysis else []

    def detect(view, changed, *, retry=False):
        diagnostics = [item for item in [*lint, *compatibility] if item.line in changed]
        options = {"references": references} if references else {}
        if retry:
            options["retry"] = True
        nonlocal provider
        if provider is None:
            try:
                provider = get_provider("qwen_local")
            except Exception:
                return {}, "model_detection_unavailable"
        try:
            raw = provider.detect_file(view, changed, diagnostics, **options)
        except Exception:
            # Keep deterministic project and compatibility checks available if
            # the model backend is temporarily unavailable.
            return {}, "model_detection_unavailable"
        return diagnosis.validate_file_detection(raw, changed, diagnostics, token) if raw is not None else None

    changed = set.union(*(bounds[2] for bounds in targets.values()))
    whole = detect(rows, changed)
    retried = False
    result = {}
    for hunk, (first, last, changed) in targets.items():
        detected = whole
        policy_findings = behavior_rules.findings(source, references, changed) if analysis else []
        policy_findings.extend(workflow_rules.findings(path, source, changed, python_requirement))
        if detected is None:
            region = (analysis.detection_rows(first, last, changed) if analysis else
                      {i: rows[i] for i in range(first, last + 1)})
            detected = detect(region, changed)
        findings, error = detected if detected is not None else ({}, "detection_input_limit")
        if (not findings and not policy_findings and not retried
                and error in {"malformed_json", "empty_response", "unexpected_json_fields"}):
            retried = True
            narrowed = {i: rows[i] for i in range(first, last + 1)}
            corrected = detect(narrowed, changed, retry=True)
            if corrected is not None:
                findings, error = corrected
        findings = dict(findings)
        for item in policy_findings:
            findings[item.line] = (item, None, "project_rule")
        for item in compatibility:
            if item.line in changed and not findings.get(item.line, (None,))[0]:
                findings[item.line] = (item, None, "base_comparison")
        for item in lint:
            if (item.rule == "SIM115" and not findings.get(item.line, (None,))[0]
                    and diagnosis.csv_context_manager(source, item.line, changed)):
                findings[item.line] = (item, None, "ruff")
        result[hunk] = [findings[i] for i in sorted(changed) if i in findings] or [(None, error, "")]
    return result


def _review_hunk(event, store, token, policy, branch, path, source, patch, can_commit,
                 *, analysis=None, cache=None, detection=None, file_references=()):
    hunk_id = f"{event['head_sha']}:{path}:{patch.splitlines()[0]}"
    match = _HUNK.match(patch)
    if not match or parse_unified_diff(patch).status != "mapped":
        return _skip(hunk_id, path, "invalid_patch")
    start = int(match[3]) - 1
    count = int(match[4] or 1)
    lines = source.splitlines(keepends=True)
    end = start + count
    current = "".join(lines[start:end])
    expected = [line[1:] for line in patch.splitlines()[1:] if line.startswith((" ", "+"))]
    if start < 0 or not count or end > len(lines) or current.splitlines() != expected:
        return _skip(hunk_id, path, "no_matching_head_range")
    console_log.original(current)
    changed = review_context.added_lines(patch, start + 1)
    if not changed:
        return _skip(hunk_id, path, "no_added_lines")
    python = path.endswith((".py", ".pyi"))
    issue = ""
    repair_source = "qwen_adapter"
    diagnosis_source = "qwen_base"
    edit_start, edit_end = start, end
    compatibility_patch = False
    replacement = None
    comment = ""
    try:
        deterministic = bool(detection and detection[0] and
                             (detection[0].rule == "API_RENAME" or detection[0].block_edit is not None))
        provider = None if deterministic else get_provider("qwen_local")
        console_log.local_diagnosis()
        if python and analysis is None:
            analysis = review_context.PythonFile(source)
        if detection is None:
            raw = provider.detect_hunk(current, start + 1, changed)
            finding, rejection = diagnosis.validate_detection(raw, current, start + 1, changed, token)
            if finding == "no_issue":
                return _skip(hunk_id, path, "no_issue")
            if rejection:
                return _skip(hunk_id, path, "invalid_detection", detection_rejection=rejection)
            diagnostic = analysis.focus({finding.line}) if analysis else None
            issue = f"{finding.message} {finding.instruction}"
        else:
            finding, rejection, claim = detection
            if rejection == "unverified_detection":
                return _skip(hunk_id, path, rejection, claim)
            if rejection:
                return _skip(hunk_id, path, "invalid_detection", detection_rejection=rejection)
            if finding is None:
                return _skip(hunk_id, path, "no_issue")
            diagnostic = finding
            if finding.rule == "API_RENAME":
                console_log.local_diagnosis(finding.line, "hard", "Public API compatibility",
                                            source=claim or "qwen_base")
                if not finding.wrapper:
                    return _skip(hunk_id, path, "verified_compatibility_issue", finding.message)
                try:
                    tree = ast.parse(source)
                except (SyntaxError, ValueError, RecursionError):
                    return _skip(hunk_id, path, "invalid_compatibility_source", finding.message)
                method = next((node for node in ast.walk(tree)
                               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                               and node.lineno == finding.line), None)
                if method is None:
                    return _skip(hunk_id, path, "invalid_compatibility_source", finding.message)
                edit_start = method.lineno - 1
                edit_end = edit_start
                original = lines[edit_start]
                generated = finding.wrapper
                padding = original[:len(original) - len(original.lstrip())]
                newline = "\r\n" if original.endswith("\r\n") else "\n"
                wrapper = indent(generated.strip("\r\n"), padding).replace("\r\n", "\n").replace("\n", newline)
                replacement = wrapper + newline * 2
                comment = (finding.message + " Preserve callers by adding this forwarding method above the renamed one:\n\n"
                           + "```python\n" + wrapper.replace(newline, "\n").rstrip("\n") + "\n```")
                issue = comment
                compatibility_patch = True
                repair_source = "python_compatibility_wrapper"
                diagnosis_source = claim or "base_comparison"
                console_log.original(original)
            else:
                if claim in {"ruff", "project_rule"}:
                    diagnosis_source = claim
                issue = (finding.message if finding.block_edit or claim == "project_rule"
                         else f"Ruff {finding.rule}: {finding.message}.")
            hunk_id += f":line:{finding.line}"
        line = finding.line
        edit = diagnostic.edit if detection is not None and diagnostic else None
        verified_line = diagnosis.lint_replacement(lines[line - 1], edit) if edit else None
        if verified_line == "":
            issue += " Remove the entire selected line."
        elif verified_line is not None:
            issue += f" Change the selected line to: {verified_line.strip()}"
        console_log.stage("labelling")
        label, reason = review_rules.classify_finding(path, finding.instruction, diagnostic)
        console_log.local_diagnosis(line, label, reason, source=diagnosis_source)
        console_log.stage("generating fix")
        query = "\n".join([path, issue, lines[line - 1]])
        rag = event.get("rag", True)
        repo = f"{event['owner']}/{event['repository']}"
        if finding.block_edit:
            docs = list(file_references)
        else:
            docs = knowledge.retrieve(repo, query, cache=cache)[:1] if rag else []
        example = review_context.similar_fix(event.get("examples", ()), query, path) if rag else None
        if example:
            docs.append(example)
        console_log.guidance(docs)
        references = list(docs)
        if analysis:
            references.extend(analysis.context(line, line, line, query, rag))
        focused = None
        csv_repair = None
        if diagnostic and diagnostic.rule == "SIM115" and verified_line is None:
            csv_repair = diagnosis.csv_context_manager(source, line, changed)
            if csv_repair is None:
                focused = _file_read_fix(provider, current, references, {line - start})
        if finding.block_edit:
            edit_start, edit_end = line - 1, finding.block_edit.end_line
            if not start <= edit_start < edit_end <= end or not set(range(line, edit_end + 1)) <= changed:
                return _skip(hunk_id, path, "repair_outside_changed_lines", issue)
            replacement, comment = finding.block_edit.replacement, issue
            repair_source = "python_project_rule"
            console_log.original("".join(lines[edit_start:edit_end]))
        elif compatibility_patch:
            pass
        elif csv_repair:
            snippet, replacement = csv_repair
            comment = "Use a context manager so the CSV file closes if writing fails."
            try:
                generated = provider.retry_replacement(snippet, comment, references=references)
            except QwenInferenceError:
                generated = None
            if not isinstance(generated, str) or [s.strip() for s in generated.splitlines()] != [
                s.strip() for s in replacement.splitlines()
            ]:
                repair_source = "python_context_manager"
            edit_start, edit_end = line - 1, line + 2
            console_log.original("".join(lines[edit_start:edit_end]))
        elif focused:
            comment, replacement = focused
        elif verified_line is not None:
            comment = issue
            safe_import_deletion = verified_line == "" and diagnostic.rule == "F401"
            try:
                replacement = diagnosis.focused_fix(
                    provider, [lines[line - 1]], 0, comment, references, allow_delete=verified_line == "")
                if verified_line == "" and replacement != "":
                    retry = diagnosis.retry_deletion(provider, lines, line - 1, comment, references)
                    if retry == "":
                        replacement = retry
            except QwenInferenceError:
                if not safe_import_deletion:
                    raise
                replacement = None
            if safe_import_deletion and replacement != "":
                # A whole-line deletion only comes from a Ruff edit marked safe.
                replacement = verified_line
                repair_source = "ruff_safe_fix"
        else:
            comment = issue
            replacement = diagnosis.focused_fix(
                provider, lines[start:end], line - start - 1, comment, references,
                allow_delete=verified_line == "")
    except Exception as exc:
        return _skip(hunk_id, path, type(exc).__name__, issue)
    if not comment or replacement is None or (not replacement.strip() and verified_line != ""):
        return _skip(hunk_id, path, "malformed_output", comment or issue)
    if _diff_echo(replacement, patch, expected):
        return _skip(hunk_id, path, "diff_in_replacement", comment, replacement)
    if verified_line is not None:
        before = lines[line - 1]
        if replacement == before.rstrip("\r\n"):
            return _skip(hunk_id, path, "unchanged", comment)
        if replacement != verified_line.rstrip("\r\n"):
            return _skip(hunk_id, path, "repair_does_not_match_verified_edit", comment, replacement)
        patched = "".join(lines[:line - 1]) + verified_line + "".join(lines[line:])
        console_log.original(before)
    else:
        original = "".join(lines[edit_start:edit_end])
        newline = "\r\n" if original.endswith("\r\n") else "\n"
        fixed = replacement.replace("\r\n", "\n").replace("\n", newline)
        if original.endswith("\n"):
            fixed += newline
        if fixed.rstrip("\r\n") == original.rstrip("\r\n"):
            return _skip(hunk_id, path, "unchanged", comment)
        patched = "".join(lines[:edit_start]) + fixed + "".join(lines[edit_end:])
    if python:
        try:
            tree = ast.parse(patched)
        except (SyntaxError, ValueError, RecursionError):
            return _skip(hunk_id, path, "invalid_python_replacement", comment)
        if label == "easy":
            label, reason = review_rules.classify(source, patched)
            console_log.local_diagnosis(line, label, reason, source=diagnosis_source)
        if label == "hard" and not compatibility_patch:
            reason = diagnosis.python_change_error(source, tree)
            if reason:
                return _skip(hunk_id, path, reason, comment)
        reason = analysis.check(patched, diagnostic)
        if reason:
            return _skip(hunk_id, path, reason, comment)
    repository = f"{event['owner']}/{event['repository']}"
    fresh, action_id = store.record_action(
        delivery_id=event["delivery_id"], repository=repository, pr_number=event["number"],
        base_sha=event["base_sha"], head_sha=event["head_sha"], finding_id=hunk_id,
        action_type="hunk_review",
        policy_decision={"file_path": path}, publication_status="pending")
    if not fresh or not store.claim_action(action_id):
        return _skip(hunk_id, path, "already_processed", comment, replacement)
    try:
        result = routing.route_hunk(
            hunk_id=hunk_id, hunk_patch=patch, file_path=path, original_code=source,
            patched_code=patched, suggestion=replacement, model_comment=comment,
            pr_number=event["number"], pr_branch=branch, original_head_sha=event["head_sha"],
            commit_id=event["head_sha"], owner=event["owner"], repo=event["repository"],
            line_start=line if verified_line is not None else edit_start + 1,
            line_end=(line if verified_line is not None or compatibility_patch else edit_end),
            github_token=token,
            label=label,
            repair_source=repair_source,
            suggestion_block=not compatibility_patch,
            allow_commit=can_commit and not path.startswith(policy.protected_paths),
            required_checks=policy.required_github_checks, max_changed_lines=policy.max_changed_lines)
    except Exception as exc:
        store.finish_action(action_id, "unknown", failure_code=type(exc).__name__)
        return _skip(hunk_id, path, type(exc).__name__)
    action = result["final_action"]
    store.finish_action(action_id, "failed" if action.endswith("failed") else "published",
                        action_type="autonomous_fix" if action == "committed" else "review_comment",
                        verification_status="passed" if action == "committed" else "not_run",
                        commit_sha=result.get("commit_sha"))
    return action


def review_delivery(event, token, store):
    ref = PullRequestRef(event["owner"], event["repository"], event["number"])
    repository = f"{ref.owner}/{ref.repository}"
    result = dict(repository=repository, number=ref.number, head_sha=event["head_sha"],
                  provider_identity="qwen_local", completion_status="complete", files=[])
    if store.is_codementor_commit(repository, event["head_sha"]):
        return dict(result, self_generated_commit_suppressed=True)
    policy = event.get("console_policy") or load_repository_action_config().get(repository.casefold())
    if not token or not policy or not policy.publish_review_comments:
        return dict(result, skipped_reason="publication_disabled")
    client = GitHubRESTClient(token=token)
    limits = PRLimits.from_environment()
    pull = client.get_pull(ref)
    head = pull["head"]
    if (pull["state"] != "open" or pull.get("draft") or head["sha"] != event["head_sha"]
            or pull["base"]["sha"] != event["base_sha"]):
        return dict(result, completion_status="stale")
    branch = head.get("ref")
    if not branch or (head.get("repo") or {}).get("full_name", "").casefold() != repository.casefold():
        return dict(result, skipped_reason="external_or_missing_head")
    files, truncated, _, error = client.get_files(ref, max_files=limits.max_files, max_pages=limits.max_pages)
    if truncated or error:
        result["completion_status"] = "partial"
    can_commit = (policy.enable_autonomous_fixes and branch in policy.permitted_branches
                  and all(os.getenv(name, "").lower() in {"true", "1"} for name in
                          ("GITHUB_CANDIDATE_STAGING_ENABLED", "GITHUB_AUTONOMOUS_COMMIT_ENABLED")))
    source_bytes = diff_bytes = 0
    total = sum(len(re.findall(r"(?m)^@@ -", f.get("patch") or ""))
                for f in files if f.get("status") != "removed")
    index = 0
    cache = {}
    seen = set()
    python_requirement = None
    if any(re.match(r"(?m)^\s*python-version\s*:", item.get("patch") or "")
           and item.get("filename", "").replace("\\", "/").startswith(".github/workflows/")
           for item in files):
        for metadata_path in ("pyproject.toml", "setup.cfg", "setup.py"):
            try:
                metadata = client.get_file(ref, metadata_path, head["sha"],
                                           max_source_bytes=limits.max_source_bytes)
            except GitHubPRException:
                continue
            python_requirement = workflow_rules.python_requirement(metadata_path, metadata)
            if python_requirement:
                break
    for item in files:
        path, patch = item.get("filename"), item.get("patch")
        if not patch or item.get("status") == "removed":
            continue
        diff_bytes += len(patch.encode())
        if len(result["files"]) >= limits.max_review_files or diff_bytes > limits.max_diff_bytes:
            result["completion_status"] = "partial"
            break
        source = client.get_file(ref, path, head["sha"], max_source_bytes=limits.max_source_bytes)
        source_bytes += len(source.encode())
        if source_bytes > limits.max_aggregate_source_bytes:
            result["completion_status"] = "partial"
            break
        analysis = review_context.PythonFile(source) if path.endswith((".py", ".pyi")) else None
        actions = []
        result["files"].append({"path": path, "actions": actions})
        hunks = [hunk for hunk in re.split(r"(?m)(?=^@@ -)", patch) if hunk]
        detections = None
        references = []
        for hunk in hunks:
            if not hunk:
                continue
            index += 1
            if "checkpoint" in event and not event["checkpoint"](index, total):
                return dict(result, completion_status="cancelled")
            with console_log.hunk_context(event, pull.get("title"), hunk, redact_token=token):
                key = (path, hunk.splitlines()[0])
                if key in seen or path.endswith((".min.js", ".min.css", ".map", ".lock", ".pyc")):
                    reason = "duplicate_hunk" if key in seen else "generated_file"
                    action = _skip(f"{head['sha']}:{path}:{key[1]}", path, reason)
                else:
                    seen.add(key)
                    if detections is None:
                        try:
                            compatibility = []
                            if event.get("rag", True):
                                query = path + "\n" + patch
                                if re.search(r"(?m)^-\s*(?:async\s+)?def\s+[^_\W]\w*", patch):
                                    query = "public API backward compatibility public method rename preserve existing callers"
                                references = knowledge.retrieve(repository, query, cache=cache)[:2]
                                if analysis and any("public-api-backward-compatibility" in doc.text for doc in references):
                                    try:
                                        before = client.get_file(ref, path, event["base_sha"],
                                                                 max_source_bytes=limits.max_source_bytes)
                                    except GitHubPRException:
                                        pass
                                    else:
                                        compatibility = review_context.public_method_renames(before, source)
                            detections = _detect_file(
                                source, hunks, analysis, token, references=references, compatibility=compatibility,
                                path=path, python_requirement=python_requirement)
                        except Exception as exc:
                            detections = {part: [(None, type(exc).__name__, "")] for part in hunks}
                    console_log.guidance(references)
                    for detection in detections.get(hunk, [(None, None, "")]):
                        action = _review_hunk(
                            event, store, token, policy, branch, path, source, hunk,
                            can_commit, analysis=analysis, cache=cache, detection=detection,
                            file_references=references)
                        actions.append(action)
                        if action == "committed":
                            # Later findings refer to the original SHA.
                            can_commit = False
                        if action.endswith("failed") or action == "skipped":
                            result["completion_status"] = "partial"
                    continue
            actions.append(action)
            result["completion_status"] = "partial"
    return result
