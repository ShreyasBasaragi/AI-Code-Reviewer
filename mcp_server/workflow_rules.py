"""Deterministic checks for CI Python versions against package metadata."""
import ast
import configparser
import re
import tomllib

from mcp_server.review_context import BlockEdit, Finding


_CLAUSE = re.compile(r"\s*(===|~=|==|!=|<=|>=|<|>)\s*(\d+(?:\.\d+){0,2})\s*")
_VERSION = re.compile(r"(?<![\w.])\d+\.\d+(?:\.\d+)?(?![\w.])")


def python_requirement(path, source):
    """Read a literal Python requirement from common packaging metadata."""
    try:
        if path == "pyproject.toml":
            value = tomllib.loads(source).get("project", {}).get("requires-python")
            return value if isinstance(value, str) else None
        if path == "setup.cfg":
            parser = configparser.ConfigParser()
            parser.read_string(source)
            value = parser.get("options", "python_requires", fallback=None)
            return value.strip() if value else None
        if path == "setup.py":
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                for keyword in node.keywords:
                    if keyword.arg == "python_requires" and isinstance(keyword.value, ast.Constant):
                        if isinstance(keyword.value.value, str):
                            return keyword.value.value
    except (SyntaxError, ValueError, KeyError, configparser.Error):
        return None
    return None


def _version_tuple(raw):
    return tuple(int(part) for part in raw.split("."))


def _accepts(requirement, version):
    clauses = [part.strip() for part in requirement.split(",") if part.strip()]
    if not clauses:
        return None
    checks = []
    candidate = _version_tuple(version)
    for clause in clauses:
        match = _CLAUSE.fullmatch(clause)
        if not match:
            return None
        operator, raw = match.groups()
        bound = _version_tuple(raw)
        width = max(len(candidate), len(bound))
        left, right = candidate + (0,) * (width - len(candidate)), bound + (0,) * (width - len(bound))
        if operator in {"==", "==="}:
            checks.append(left == right)
        elif operator == "!=":
            checks.append(left != right)
        elif operator == "<":
            checks.append(left < right)
        elif operator == "<=":
            checks.append(left <= right)
        elif operator == ">":
            checks.append(left > right)
        elif operator == ">=":
            checks.append(left >= right)
        elif operator == "~=":
            if len(bound) < 2:
                return None
            upper = (bound[0] + 1,) if len(bound) == 2 else (*bound[:-2], bound[-2] + 1)
            upper_width = max(len(candidate), len(upper))
            checks.append(left >= right and candidate + (0,) * (upper_width - len(candidate))
                          < upper + (0,) * (upper_width - len(upper)))
    return all(checks)


def findings(path, source, changed, requirement):
    """Recommend removing changed CI versions excluded by package metadata."""
    if not requirement or not path.replace("\\", "/").startswith(".github/workflows/"):
        return []
    lines = source.splitlines()
    result = []
    for number in sorted(changed):
        if not 1 <= number <= len(lines):
            continue
        line = lines[number - 1]
        match = re.match(r"^(\s*)python-version\s*:\s*(.*?)\s*(?:#.*)?$", line)
        if not match:
            continue
        raw_values = _VERSION.findall(match[2])
        if not raw_values:
            continue
        unsupported = [version for version in raw_values if _accepts(requirement, version) is False]
        if not unsupported:
            continue
        retained = [version for version in raw_values if version not in unsupported]
        if not retained:
            # There is no safe matrix edit if every configured version conflicts.
            replacement = None
        else:
            quote = '"' if '"' in match[2] else "'"
            replacement = f"{match[1]}python-version: [" + ", ".join(
                f"{quote}{version}{quote}" for version in retained
            ) + "]"
        message = (f"CI includes Python {', '.join(unsupported)}, outside the project's declared "
                   f"Python requirement ({requirement}).")
        edit = BlockEdit(number, replacement) if replacement else None
        result.append(Finding(number, "PYTHON_VERSION_MATRIX", message, block_edit=edit))
    return result
