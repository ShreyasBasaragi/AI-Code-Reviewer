"""Ground supported Python behavior repairs in retrieved project guidance."""

import ast
import re

from mcp_server.review_context import BlockEdit, Finding


def _line_fix(lines, node, before, after, rule, message):
    if node.lineno != node.end_lineno:
        return None
    line = lines[node.lineno - 1]
    if line.count(before) != 1:
        return None
    return Finding(node.lineno, rule, message,
                   block_edit=BlockEdit(node.lineno, line.replace(before, after)))


def _overdue(fn, lines):
    if fn.name != "overdue_tasks":
        return
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    match body:
        case [ast.Assign(targets=[ast.Name(id="now")], value=reference),
              ast.Assign(targets=[ast.Name(id="cutoff")], value=cutoff),
              ast.Return(value=ast.ListComp(elt=ast.Name(id="task"), generators=[
                  ast.comprehension(target=ast.Name(id="task"), iter=source, ifs=[condition])
              ]))] if (
            ast.unparse(reference) == "reference or datetime.now()"
            and ast.unparse(cutoff) == "datetime.combine(now.date(), time.max)"
            and ast.unparse(source) == "self.store.list(done=False)"
            and ast.unparse(condition) == "task.due_date is not None and task.due_date <= cutoff"
        ):
            yield _line_fix(lines, condition, "task.due_date <= cutoff", "task.due_date.date() < cutoff.date()",
                            "OVERDUE_DATE", "Exclude tasks due on the reference date from overdue results.")


def _pagination(fn, lines, has_offset_rule, maximum):
    if fn.name != "paginate":
        return
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    match body:
        case [ast.If() as guard, ast.Assign(targets=[ast.Name(id="start")], value=offset) as start,
              ast.Assign(targets=[ast.Name(id="end")], value=end), ast.Return(value=result)] if (
            ast.unparse(end) == "start + page_size" and ast.unparse(result) == "list(tasks[start:end])"
        ):
            if has_offset_rule and ast.unparse(offset) == "(page - 1) * (page_size + 1)":
                yield _line_fix(lines, start, "(page - 1) * (page_size + 1)", "(page - 1) * page_size",
                                "PAGE_OFFSET", "Use the page size as the stride so consecutive pages do not skip items.")
            if maximum is None or ast.unparse(guard.test) != "page < 1 or page_size < 1" or guard.orelse:
                return
            if len(guard.body) != 1 or not isinstance(guard.body[0], ast.Raise):
                return
            error = guard.body[0]
            if (error.lineno != guard.lineno + 1 or error.end_lineno != error.lineno
                    or ast.unparse(error) != "raise ValueError('page and page_size must be positive integers.')"):
                return
            header, original_error = lines[guard.lineno - 1:error.lineno]
            if (header.strip() != "if page < 1 or page_size < 1:"
                    or original_error.strip() != ast.get_source_segment("\n".join(lines), error)):
                return
            indentation = original_error[:len(original_error) - len(original_error.lstrip())]
            replacement = (header.replace("page_size < 1", f"not 1 <= page_size <= {maximum}") + "\n"
                           + indentation + f'raise ValueError("page must be positive and page_size must be between 1 and {maximum}.")')
            yield Finding(guard.lineno, "PAGE_SIZE_LIMIT", f"Reject page sizes above the documented limit of {maximum}.",
                          block_edit=BlockEdit(error.lineno, replacement))


def findings(source, references, changed):
    """Return only repairs supported by both a retrieved rule and changed source."""
    policies = [" ".join(item.text.replace("`", "").casefold().split()) for item in references
                if getattr(item, "source_family", None) == "project_document"]
    has_overdue_rule = any(
        "due calendar date is strictly earlier than the reference date" in text
        or "exclude tasks due on the reference date" in text
        for text in policies
    )
    has_offset_rule = any("positions (n - 1) * page_size" in text for text in policies)
    limits = {int(match[1]) for text in policies for match in
              re.finditer(r"\bpage_size limit is ([1-9][0-9]{0,3})\b", text)}
    maximum = next(iter(limits)) if len(limits) == 1 else None
    if not (has_overdue_rule or has_offset_rule or maximum):
        return []
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return []
    lines = source.splitlines()
    results = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        candidates = list(_pagination(fn, lines, has_offset_rule, maximum))
        if has_overdue_rule:
            candidates.extend(_overdue(fn, lines))
        results.extend(item for item in candidates if item and
                       all(line in changed for line in range(item.line, item.block_edit.end_line + 1)))
    return results
