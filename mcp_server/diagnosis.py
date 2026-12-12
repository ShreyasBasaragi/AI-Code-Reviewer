"""Validate base Qwen diagnoses and constrain adapter repairs to their target."""
import ast
import copy
import json
import re
from textwrap import dedent

from mcp_server import console_log
from mcp_server.review_context import Finding


_JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", re.IGNORECASE | re.DOTALL)


def _json_response(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None, "empty_response"
    text = raw.strip()
    fenced = _JSON_FENCE.fullmatch(text)
    if fenced:
        text = fenced[1]
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None, "malformed_json"
    return data, None


def validate_detection(raw, current, first, changed, token):
    """Return a finding or a fixed rejection code that is safe to log."""
    data, error = _json_response(raw)
    if error:
        return None, error
    if data == {"status": "no_issue"}:
        return "no_issue", None
    if not isinstance(data, dict) or set(data) != {"status", "line", "issue", "instruction"}:
        return None, "unexpected_json_fields"
    if data["status"] != "issue":
        return None, "unknown_status"
    line = data["line"]
    if type(line) is not int:
        return None, "line_not_integer"
    if line not in changed:
        return None, "line_outside_change"
    rows = dict(enumerate(current.splitlines(), first))
    if not rows.get(line, "").strip():
        return None, "line_empty_or_missing"
    for field in ("issue", "instruction"):
        value = data[field]
        if not isinstance(value, str):
            return None, f"{field}_not_text"
        if not 5 <= len(value.strip()) <= 300:
            return None, f"{field}_length_outside_5_to_300"
        if not value.isprintable() or "```" in value or "<|" in value:
            return None, f"{field}_contains_invalid_characters"
        if value.rstrip().endswith("?"):
            return None, f"{field}_is_a_question"
        if console_log.redact(value, token) != value:
            return None, f"{field}_contains_redacted_text"
    return Finding(line, "qwen_base", data["issue"].strip(), data["instruction"].strip()), None


def parse_detection(raw, current, first, changed, token):
    finding, _ = validate_detection(raw, current, first, changed, token)
    return finding


def validate_file_detection(raw, changed, diagnostics, token):
    """Accept a claim only when both its line and rule match local evidence."""
    data, error = _json_response(raw)
    if error:
        return {}, error
    if not isinstance(data, dict) or set(data) != {"findings"} or not isinstance(data["findings"], list):
        return {}, "unexpected_json_fields"
    evidence = {(item.line, item.rule): item for item in diagnostics}
    findings = {}
    for item in data["findings"]:
        if not isinstance(item, dict):
            error = "unexpected_json_fields"
            continue
        line, rule = item.get("line"), item.get("rule")
        if type(line) is not int or line not in changed:
            error = "line_outside_change"
            continue
        if rule is not None and not isinstance(rule, str):
            error = "invalid_rule"
            continue
        verified = evidence.get((line, rule))
        if verified:
            findings[line] = (verified, None, "")
        elif line not in findings:
            claim = item.get("issue", "")
            if not isinstance(claim, str) or not claim.isprintable():
                claim = ""
            findings[line] = (None, "unverified_detection", console_log.redact(claim[:300], token))
    return findings, error


def lint_replacement(before, edit):
    """Return Ruff's exact replacement for the verified source line."""
    if edit.deletes_line:
        return ""
    line = before.rstrip("\r\n")
    if not 0 <= edit.start <= edit.end <= len(line) or "\n" in edit.content or "\r" in edit.content:
        return None
    return line[:edit.start] + edit.content + line[edit.end:] + before[len(line):]


def compatibility_repair(provider, original, wrapper):
    """Generate a wrapper and verify that it preserves the old call and delegates."""
    expected = ast.parse(wrapper)
    stub = copy.deepcopy(expected)
    stub.body[0].body = [ast.Pass()]
    for before, comment in (
        (original.strip(), "Return only this backward-compatible Python wrapper:\n" + wrapper),
        (ast.unparse(stub), "Replace pass with the forwarding return statement. Keep the signature. "
         "Return just this complete function as Python code:\n" + wrapper),
    ):
        raw = provider.retry_replacement(before, comment).strip("\r\n")
        fenced = re.fullmatch(r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n```", raw.strip(), re.I | re.S)
        candidate = dedent(fenced[1] if fenced else raw)
        try:
            parsed = ast.parse(candidate)
        except (SyntaxError, ValueError):
            continue
        if ast.dump(parsed) == ast.dump(expected):
            return candidate
    return None


def focused_fix(provider, lines, index, comment, references, *, allow_delete=False):
    """Keep all surrounding lines under application control."""
    before = lines[index].rstrip("\r\n")
    options = {"references": references}
    if allow_delete:
        options["allow_delete"] = True
    fixed = provider.retry_replacement(before, comment, **options)
    if allow_delete and fixed.strip() == "DELETE_LINE":
        return "".join(lines[:index] + lines[index + 1:]).removesuffix("\n").removesuffix("\r")
    if not fixed or not fixed.strip() or "```" in fixed or fixed.strip() in {"NO_ISSUE", "NO_ACTIONABLE_COMMENT"}:
        return None
    fixed = fixed.strip("\r\n")
    if any(row.lstrip().startswith(("+ ", "- ", "@@ ", "+++ ", "--- ", "+return ", "-return "))
           for row in fixed.splitlines()):
        return None
    indent = before[:len(before) - len(before.lstrip())]
    if not fixed[0].isspace() and indent:
        fixed = "\n".join(indent + row if row else row for row in fixed.splitlines())
    if fixed[:len(fixed) - len(fixed.lstrip())] != indent:
        return None
    result = list(lines)
    result[index] = fixed + lines[index][len(before):]
    return "".join(result).removesuffix("\n").removesuffix("\r")


def retry_deletion(provider, lines, index, comment, references):
    """Let the adapter express a deletion by returning the surrounding code."""
    last = next((i for i in range(index + 1, min(index + 4, len(lines))) if lines[i].strip()), None)
    first = index
    if last is None:
        first = next((i for i in range(index - 1, max(index - 4, -1), -1) if lines[i].strip()), None)
        last = index
    if first is None:
        return None
    before = "".join(lines[first:last + 1]).rstrip("\r\n")
    remaining = lines[first:index] + lines[index + 1:last + 1]
    expected = "".join(remaining).rstrip("\r\n")
    raw = provider.retry_replacement(
        before, comment + " Keep every other line exactly as shown.", references=references)
    if raw.replace("\r\n", "\n").strip("\r\n") == expected.replace("\r\n", "\n"):
        return ""
    return None


def csv_context_manager(source, line, changed):
    """Return a replacement for an adjacent open, CSV write, and close sequence."""
    if not {line, line + 1, line + 2}.issubset(changed):
        return None
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None

    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for opening, writing, closing in zip(fn.body, fn.body[1:], fn.body[2:]):
            if opening.lineno != line:
                continue
            match opening, writing, closing:
                case (
                    ast.Assign(targets=[ast.Name(id=handle)], value=ast.Call(func=ast.Name(id="open")) as call),
                    ast.Expr(value=ast.Call(func=ast.Attribute(attr="writerows", value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id="csv"), attr="writer"),
                        args=[ast.Name(id=writer_handle)], keywords=[])))),
                    ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=closer_handle), attr="close"),
                                            args=[], keywords=[])),
                ) if handle == writer_handle == closer_handle:
                    pass
                case _:
                    return None
            statements = (opening, writing, closing)
            if any(stmt.lineno != number or stmt.end_lineno != number
                   for number, stmt in enumerate(statements, start=line)):
                return None
            if sum(isinstance(node, ast.Name) and node.id == handle for node in ast.walk(fn)) != 3:
                return None
            lines = source.splitlines()
            block = lines[line - 1:line + 2]
            if any(text.strip() != ast.get_source_segment(source, stmt)
                   for text, stmt in zip(block, statements)):
                return None
            padding = block[0][:len(block[0]) - len(block[0].lstrip())]
            if padding != " " * len(padding):
                return None
            with_statement = f"{padding}with {ast.get_source_segment(source, call)} as {handle}:"
            return "\n".join(block), with_statement + "\n    " + block[1]
    return None


def python_change_error(source, tree):
    try:
        original = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None
    if ast.dump(original) == ast.dump(tree):
        return "no_behavior_change"

    def declarations(root):
        return [(type(n), n.name, ast.dump(n.args) if hasattr(n, "args") else None,
                 [ast.dump(d) for d in n.decorator_list])
                for n in ast.walk(root) if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]

    if declarations(original) != declarations(tree):
        return "declaration_changed"
    return None
