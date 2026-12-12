"""Conservative routing for proposed edits in the PR worker."""
import ast
from io import StringIO
import re
import tokenize


def classify_finding(path, instruction, diagnostic):
    """Only explicit formatting requests can qualify before a patch exists."""
    if not path.endswith((".py", ".pyi")):
        return "hard", "No formatting allowlist for this language"
    if diagnostic:
        return "hard", f"Diagnostic {diagnostic.rule} requires review"
    if re.search(r"\b(spaces?|spacing|whitespace|formatting|quotes?|quote style|trailing comma|blank lines?)\b",
                 instruction, re.IGNORECASE):
        return "easy", "Formatting candidate pending patch verification"
    return "hard", "Outside the formatting allowlist"


def comments(source):
    # A comment can control tooling, so preserve its line and whether it
    # applies inline. A blank-line edit that moves a comment is held back.
    return [
        (token.start[0], bool(token.line[:token.start[1]].strip()), token.string)
        for token in tokenize.generate_tokens(StringIO(source).readline)
        if token.type == tokenize.COMMENT
    ]


def classify(before, after):
    """Allow formatting changes that preserve Python structure and comments."""
    try:
        before_tree = ast.parse(before, type_comments=True)
        after_tree = ast.parse(after, type_comments=True)
        if ast.dump(before_tree) != ast.dump(after_tree):
            return "hard", "Python AST changed"
        if comments(before) != comments(after):
            return "hard", "A comment changed or moved"
    except (SyntaxError, ValueError, RecursionError, tokenize.TokenError):
        return "hard", "The Python source could not be parsed"
    return "easy", "The Python AST and comments are unchanged"
