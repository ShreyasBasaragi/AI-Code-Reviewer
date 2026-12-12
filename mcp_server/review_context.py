"""File-local evidence for review. All line numbers here are one-based."""
import ast
import copy
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass

from mcp_server import knowledge
from review_schema import RetrievedEvidence


@dataclass(frozen=True)
class LintEdit:
    start: int
    end: int
    content: str
    deletes_line: bool


def _line_edit(diagnostic):
    """Retain Ruff edits that affect just the diagnostic line."""
    fix = diagnostic.get("fix") or {}
    edits = fix.get("edits") or []
    if len(edits) != 1:
        return None
    edit = edits[0]
    start, end = edit["location"], edit["end_location"]
    line = diagnostic["location"]["row"]
    if start["row"] != line:
        return None
    if end["row"] == line:
        return LintEdit(start["column"] - 1, end["column"] - 1, edit["content"], False)
    if (fix.get("applicability") == "safe" and end["row"] == line + 1
            and start["column"] == end["column"] == 1 and edit["content"] == ""):
        return LintEdit(0, 0, "", True)
    return None


@dataclass(frozen=True)
class BlockEdit:
    end_line: int
    replacement: str


@dataclass(frozen=True)
class Finding:
    line: int
    rule: str
    message: str
    instruction: str = ""
    edit: LintEdit | None = None
    wrapper: str = ""
    block_edit: BlockEdit | None = None


def _compatibility_wrapper(original, replacement):
    args = original.args
    if (not isinstance(original, ast.FunctionDef) or original.decorator_list or replacement.decorator_list
            or args.vararg or args.kwarg or args.kwonlyargs or not args.args
            or args.args[0].arg != "self"):
        return ""
    wrapper = copy.deepcopy(original)
    names = [arg.arg for arg in (*args.posonlyargs, *args.args)]
    if names[0] != "self":
        return ""
    forwarded = ", ".join(names[1:])
    wrapper.body = ast.parse(f"return self.{replacement.name}({forwarded})").body
    return ast.unparse(wrapper)


@dataclass(frozen=True)
class Context:
    text: str


def diagnostics(source):
    """Use stdin and ignore repo configuration and executable plugins."""
    try:
        result = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache",
             "--select", "F401,F821,F823,F841,B006,E711,S307,S602,SIM115",
             "--output-format=json", "-"],
            input=source.encode("utf-8"), capture_output=True, timeout=10, check=False,
        )
        if result.returncode in (0, 1):
            return [Finding(d["location"]["row"], d["code"], d["message"], edit=_line_edit(d))
                    for d in json.loads(result.stdout) if d.get("code")]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    return None


def added_lines(patch, start):
    rows = set()
    for line in patch.splitlines()[1:]:
        if line.startswith("+"):
            rows.add(start)
        if line.startswith((" ", "+")):
            start += 1
    return rows


def public_method_renames(before, after):
    """Find a removed public method whose implementation survives under a new name."""
    def classes(source):
        return {node.name: {method.name: method for method in node.body
                            if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))}
                for node in ast.parse(source).body if isinstance(node, ast.ClassDef)}

    try:
        old, new = classes(before), classes(after)
    except (SyntaxError, ValueError, RecursionError):
        return []
    findings = []
    for name in old.keys() & new.keys():
        for removed in old[name].keys() - new[name].keys():
            if removed.startswith("_"):
                continue
            original = old[name][removed]
            signature = ast.dump(original.args)
            body = [ast.dump(stmt) for stmt in original.body]
            for added in new[name].keys() - old[name].keys():
                replacement = new[name][added]
                if (not added.startswith("_") and type(replacement) is type(original)
                        and ast.dump(replacement.args) == signature
                        and [ast.dump(stmt) for stmt in replacement.body] == body):
                    findings.append(Finding(
                        replacement.lineno, "API_RENAME",
                        f"{name}.{removed} was removed. Existing callers can fail. Its implementation now uses {added}.",
                        wrapper=_compatibility_wrapper(original, replacement)))
                    break
    return sorted(findings, key=lambda finding: finding.line)


def similar_fix(examples, query, path):
    terms = knowledge.vector(query)
    best = 0.35
    match = None
    for record in examples:
        code = record.get("proposed_code", "")
        filename = record.get("file_path", "")
        if not code or len(code) > 600 or not filename.endswith(".py") or not path.endswith(".py"):
            continue
        embedding = knowledge.vector(record.get("model_comment", "") + "\n" + code)
        score = sum(v * terms.get(k, 0) for k, v in embedding.items())
        if score > best:
            best = score
            match = RetrievedEvidence(record.get("commit_sha"), "verified_fix", None,
                                      f"Verified fix in {filename}", "Prior example only:\n" + code)
    return match


def ast_findings(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            divisor = node.right
            if isinstance(divisor, ast.Constant) and divisor.value == 0:
                yield Finding(node.lineno, "zero-divisor", "The divisor is zero. Check the intended calculation.")
            if (isinstance(divisor, ast.Call) and isinstance(divisor.func, ast.Name)
                    and divisor.func.id == "len" and len(divisor.args) == 1):
                yield Finding(node.lineno, "empty-input",
                              "Check whether an empty collection can cause division by zero. "
                              "Respect existing guards and documented empty-input behavior.")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for previous, following in zip(node.body, node.body[1:]):
                if isinstance(previous, (ast.Return, ast.Raise)):
                    yield Finding(following.lineno, "unreachable", "Statement after unconditional return or raise.")


class PythonFile:
    def __init__(self, source):
        self.lines = source.splitlines()
        self.functions = []
        self.imports = []
        self.scopes = []
        self.lint = diagnostics(source)
        self.findings = list(self.lint or ())
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError, RecursionError):
            return
        self.findings.extend(ast_findings(tree))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions.append(node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                self.imports.append(node)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                self.scopes.append(node)

    def detection_rows(self, start, end, changed):
        """Keep complete nearby definitions and imports when a full file is too large."""
        include = set(range(start, end + 1))
        for line in changed:
            scopes = [s for s in self.scopes if s.lineno <= line <= s.end_lineno]
            if scopes:
                scope = min(scopes, key=lambda s: s.end_lineno - s.lineno)
                include.update(range(scope.lineno, scope.end_lineno + 1))
        for node in sorted(self.imports, key=lambda n: n.lineno)[:12]:
            include.update(range(node.lineno, node.end_lineno + 1))
        return {i: self.lines[i - 1] for i in sorted(include)}

    def focus(self, changed):
        matches = [d for d in self.findings if d.line in changed]
        # Retain one decision per hunk. Prioritize correctness over unused names.
        return min(matches, key=lambda d: (d.rule in {"F401", "F841"}, d.line), default=None)

    def check(self, patched, finding):
        if self.lint is None:
            return "lint_unavailable"
        after = diagnostics(patched)
        if after is None:
            return "lint_unavailable"
        before_counts = Counter((d.rule, d.message) for d in self.lint)
        after_counts = Counter((d.rule, d.message) for d in after)
        if after_counts - before_counts:
            return "new_lint_error"
        if finding in self.lint and (finding.rule, finding.message) not in before_counts - after_counts:
            return "diagnostic_unresolved"
        return None

    def context(self, line, start, end, query, examples):
        """Only include surrounding source outside the replacement range."""
        enclosing = [f for f in self.functions if f.lineno <= line <= f.end_lineno]
        parts = []
        if enclosing:
            fn = max(enclosing, key=lambda f: f.lineno)
            if fn.lineno < start or fn.end_lineno > end:
                parts.append("Enclosing function (read only):\n" + "\n".join(
                    self.lines[fn.lineno - 1:start - 1][:7] + ["..."] + self.lines[end:fn.end_lineno][:5]))
        imports = [self.lines[n.lineno - 1] for n in self.imports
                   if not start <= n.lineno <= end and any(
                       (alias.asname or alias.name.split(".")[0]) in query for alias in n.names)]
        if imports:
            parts.append("Relevant imports: " + " ".join(imports[:4]))
        if examples:
            terms = knowledge.vector(query)
            best = 0.25
            example = ""
            for fn in self.functions:
                if fn.lineno <= end and fn.end_lineno >= start:
                    continue
                if fn.end_lineno - fn.lineno > 12:
                    continue
                code = "\n".join(self.lines[fn.lineno - 1:fn.end_lineno])
                score = sum(v * terms.get(k, 0) for k, v in knowledge.vector(code).items())
                if score > best:
                    best, example = score, code
            if example:
                parts.append("Related function in this file (read only):\n" + example)
        return [Context("\n".join(parts)[:900])] if parts else []
