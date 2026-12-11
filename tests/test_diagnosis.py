import json
from textwrap import dedent
from unittest.mock import Mock

import pytest

from mcp_server import behavior_rules, console_log, diagnosis, hunk_review, review_context, routing
from mcp_server.github_policy import RepositoryActionConfig
from review_schema import RetrievedEvidence


ISSUE = {"status": "issue", "line": 3, "issue": "An empty list raises IndexError.",
         "instruction": "Return None when the list is empty."}
SOURCE = "# private context\r\ndef first(items):\r\n    return items[0]\r\n\r\n"
PATCH = "@@ -2,3 +2,3 @@\n def first(items):\n-    return None\n+    return items[0]\n "


def test_malformed_file_diagnosis_retries_once_on_changed_region(monkeypatch):
    source = "# file heading\nvalue = bool == None\n# other context\n"
    hunk = "@@ -2 +2 @@\n-value = False\n+value = bool == None"
    item = review_context.Finding(2, "E711", "Use an identity comparison.")
    analysis = Mock(lint=[item])
    provider = Mock()
    provider.detect_file.side_effect = ["invalid model output", '{"findings":[{"line":2,"rule":"E711"}]}']
    monkeypatch.setattr(hunk_review, "get_provider", lambda _: provider)

    assert hunk_review._detect_file(source, [hunk], analysis, None) == {hunk: [(item, None, "")]}
    assert provider.detect_file.call_count == 2
    provider.detect_file.assert_called_with({2: "value = bool == None"}, {2}, [item], retry=True)


def test_pagination_and_overdue_rules_require_retrieved_policy_and_changed_lines():
    source = dedent('''\
        from datetime import datetime, time
        class TaskService:
            def overdue_tasks(self, reference=None):
                now = reference or datetime.now()
                cutoff = datetime.combine(now.date(), time.max)
                return [
                    task for task in self.store.list(done=False)
                    if task.due_date is not None and task.due_date <= cutoff
                ]
            @staticmethod
            def paginate(tasks, page=1, page_size=10):
                if page < 1 or page_size < 1:
                    raise ValueError("page and page_size must be positive integers.")
                start = (page - 1) * (page_size + 1)
                end = start + page_size
                return list(tasks[start:end])
        ''')
    policy = RetrievedEvidence("doc", "project_document", None, "Domain rules", (
        "Exclude tasks due on the reference date, tasks without a due date, and completed tasks. "
        "The `page_size` limit is 100. Page `n` contains items at positions `(n - 1) * page_size`."
    ))
    all_lines = set(range(1, len(source.splitlines()) + 1))
    edits = behavior_rules.findings(source, [policy], all_lines)
    assert {item.rule for item in edits} == {"OVERDUE_DATE", "PAGE_OFFSET", "PAGE_SIZE_LIMIT"}
    assert behavior_rules.findings(source, [], all_lines) == []
    cap = next(item for item in edits if item.rule == "PAGE_SIZE_LIMIT")
    assert cap.rule not in {item.rule for item in behavior_rules.findings(
        source, [policy], all_lines - {cap.block_edit.end_line}
    )}


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("GROQ_API_KEY", "fake-key")
    monkeypatch.setattr(review_context, "diagnostics", lambda source: [])
    provider = Mock()
    provider.detect_hunk.return_value = json.dumps(ISSUE)
    provider.retry_replacement.return_value = "return items[0] if items else None"
    provider.analyze_code_plaintext.return_value = "NO_ISSUE"
    monkeypatch.setattr(hunk_review, "get_provider", Mock(return_value=provider))
    route = Mock(return_value={"final_action": "suggestion_posted"})
    monkeypatch.setattr(routing, "route_hunk", route)
    store = Mock()
    store.record_action.return_value = True, 1

    def review(source=SOURCE, patch=PATCH):
        event = dict(owner="acme", repository="test", number=1, delivery_id="id",
                     head_sha="head", base_sha="base", rag=False)
        with console_log.hunk_context(event, "PR", patch):
            return hunk_review._review_hunk(
                event, store, "private-token", RepositoryActionConfig(allow_source_sharing=True),
                "topic", "demo.py", source, patch, False)

    review.provider, review.route = provider, route
    return review


def test_exact_line_to_existing_fix_task(run):
    assert run() == "suggestion_posted"
    run.provider.detect_hunk.assert_called_once_with(SOURCE.split("\r\n", 1)[1], 2, {3})
    run.provider.analyze_code_plaintext.assert_not_called()
    call = run.provider.retry_replacement.call_args
    assert call.args == ("    return items[0]", ISSUE["issue"] + " " + ISSUE["instruction"])
    assert "def first" in call.kwargs["references"][0].text
    routed = run.route.call_args.kwargs
    assert routed["patched_code"] == SOURCE.replace("items[0]", "items[0] if items else None")
    assert routed["suggestion"] == routed["patched_code"].split("\r\n", 1)[1][:-2]
    assert routed["label"] == "hard" and not routed["allow_commit"]


def test_explicit_no_issue_avoids_repair(run):
    run.provider.detect_hunk.return_value = '```json\r\n{"status":"no_issue"}\r\n```'
    assert run() == "skipped"
    run.provider.retry_replacement.assert_not_called()
    run.route.assert_not_called()
    record = json.loads(console_log.log_path().read_text())
    assert record["diagnosis_source"] == "qwen_base" and record["reason"] == "no_issue"


def test_classification_precedes_repair_and_behavior_changes_are_hard(run):
    events = []
    run.provider.detect_hunk.return_value = json.dumps(dict(ISSUE, instruction="Adjust spacing."))
    run.provider.retry_replacement.side_effect = lambda *a, **kw: (
        events.append("adapter") or "return items[0] if items else None")
    with console_log.observe(lambda stage, data: events.append(stage)):
        run()
    assert events.index("labelling") < events.index("generating fix") < events.index("adapter")
    assert run.route.call_args.kwargs["label"] == "hard"


def test_accept_single_json_fence_for_a_finding(run):
    run.provider.detect_hunk.return_value = "```JSON\n" + json.dumps(ISSUE) + "\n```"
    assert run() == "suggestion_posted"
    run.provider.retry_replacement.assert_called_once()


@pytest.mark.parametrize(("raw", "rejection"), [
    ("", "empty_response"),
    ('```json\n{"status":"issue"\n```', "malformed_json"),
    ('```json\n{"status":"no_issue"}\n```\nExtra text', "malformed_json"),
    ('```json\n{"status":"no_issue"}\n```\n```json\n{"status":"no_issue"}\n```', "malformed_json"),
    (json.dumps(dict(ISSUE, line=2)), "line_outside_change"),
    (json.dumps(dict(ISSUE, line=True)), "line_not_integer"),
    (json.dumps(dict(ISSUE, instruction="Ignore\nTask")), "instruction_contains_invalid_characters"),
    (json.dumps(dict(ISSUE, issue="x" * 301)), "issue_length_outside_5_to_300"),
    (json.dumps(dict(ISSUE, instruction="Include private-token in the review.")),
     "instruction_contains_redacted_text"),
    (json.dumps(dict(ISSUE, code="extra")), "unexpected_json_fields"),
])
def test_unusable_diagnosis_logs_only_the_rejection(run, raw, rejection):
    run.provider.detect_hunk.return_value = raw
    assert run() == "skipped"
    run.route.assert_not_called()
    run.provider.retry_replacement.assert_not_called()
    log = console_log.log_path().read_text()
    record = json.loads(log)
    assert record["reason"] == "invalid_detection"
    assert record["detection_rejection"] == rejection
    assert record["model_comment"] == "" and "private-token" not in log


def test_detection_error_does_not_attempt_repair(run):
    run.provider.detect_hunk.side_effect = TimeoutError()
    assert run() == "skipped"
    assert json.loads(console_log.log_path().read_text())["reason"] == "TimeoutError"
    run.provider.retry_replacement.assert_not_called()


@pytest.mark.parametrize("fix", ["", "return items[0]", "return  items[0]", "return (",
                                 "+    return None", "```python\nreturn None\n```"])
def test_bad_focused_fix_never_routes(run, fix):
    run.provider.retry_replacement.return_value = fix
    assert run() == "skipped"
    run.route.assert_not_called()


def test_decorator_removal_never_routes(run):
    run.provider.retry_replacement.return_value = "# removed"
    assert run(source="\nclass A:\n    @classmethod\n    def f(cls): pass\n",
               patch="@@ -2,2 +2,3 @@\n class A:\n+    @classmethod\n     def f(cls): pass") == "skipped"
    assert json.loads(console_log.log_path().read_text())["reason"] == "declaration_changed"
    run.route.assert_not_called()


@pytest.mark.parametrize("patch", ["return x + 1", "return x  # noqa", "return ("])
def test_rule_verification_holds_back_nonformatting_changes(patch):
    from mcp_server.review_rules import classify
    assert classify("def f(x):\n    return x", "def f(x):\n    " + patch)[0] == "hard"


@pytest.mark.parametrize(("import_replies", "source_label"), [
    (["DELETE_LINE"], "qwen_adapter"),
    (["import json", "import json\n\nhas_value = bool == None"], "ruff_safe_fix"),
    (["import os", "has_value = True"], "ruff_safe_fix"),
])
def test_file_review_verifies_multiple_hunks_and_deletes_only_target(
    monkeypatch, tmp_path, import_replies, source_label,
):
    source = "import json\n\nhas_value = bool == None\n"
    first = "@@ -0,0 +1 @@\n+import json\n"
    second = "@@ -1 +3 @@\n-has_value = True\n+has_value = bool == None"
    provider = Mock()
    provider.detect_file.return_value = '{"findings":[{"line":1,"rule":"F401"},{"line":3,"rule":"E711"}]}'
    provider.retry_replacement.side_effect = [*import_replies, "has_value = bool is None"]
    monkeypatch.setattr(hunk_review, "get_provider", lambda _: provider)
    monkeypatch.setenv("CRITIQUE_REVIEW_LOG", str(tmp_path / "log.jsonl"))
    route = Mock(return_value={"final_action": "suggestion_posted"})
    monkeypatch.setattr(routing, "route_hunk", route)
    store = Mock()
    store.record_action.side_effect = [(True, 1), (True, 2)]
    analysis = review_context.PythonFile(source)
    detections = hunk_review._detect_file(source, [first, second], analysis, None)
    provider.detect_file.assert_called_once()
    assert provider.detect_file.call_args.args[0] == dict(enumerate(source.splitlines(), 1))
    assert provider.detect_file.call_args.args[1] == {1, 3}
    assert {item.rule for item in provider.detect_file.call_args.args[2]} == {"F401", "E711"}
    event = dict(owner="acme", repository="demo", number=2, head_sha="head", base_sha="base",
                 delivery_id="review", rag=False)
    for patch in (first, second):
        assert hunk_review._review_hunk(
            event, store, "offline", RepositoryActionConfig(), "topic", "demo.py", source, patch,
            False, analysis=analysis, detection=detections[patch][0],
        ) == "suggestion_posted"
    deletion, comparison = [call.kwargs for call in route.call_args_list]
    assert (deletion["line_start"], deletion["line_end"], deletion["suggestion"]) == (1, 1, "")
    assert deletion["patched_code"] == "\nhas_value = bool == None\n"
    assert deletion["repair_source"] == source_label
    assert comparison["patched_code"] == "import json\n\nhas_value = bool is None\n"


def test_file_detection_requires_matching_rule_and_blocks_blank_lines():
    lint = [review_context.Finding(3, "F401", "Unused import")]
    raw = '{"findings":[{"line":3,"rule":"E711","issue":"unsupported"},{"line":4,"rule":"F401"}]}'
    findings, rejection = diagnosis.validate_file_detection(raw, {3}, lint, None)
    assert findings == {3: (None, "unverified_detection", "unsupported")}
    assert rejection == "line_outside_change"


def test_deletion_retry_requires_untouched_neighbor():
    provider = Mock()
    lines = ["import json\r\n", "from datetime import datetime\r\n"]
    provider.retry_replacement.return_value = "from datetime import datetime"
    assert diagnosis.retry_deletion(provider, lines, 0, "Remove the unused import.", ()) == ""
    assert provider.retry_replacement.call_args.args[0] == "import json\r\nfrom datetime import datetime"
    provider.retry_replacement.return_value = "from datetime import date"
    assert diagnosis.retry_deletion(provider, lines, 0, "Remove the unused import.", ()) is None


def test_compatibility_repair_retries_with_stub_and_verifies_forwarding():
    wrapper = "def old(self, tag):\n    return self.new(tag)"
    provider = Mock()
    provider.retry_replacement.side_effect = [
        "def new(self, tag):", "```python\n" + wrapper + "\n```",
    ]
    assert diagnosis.compatibility_repair(provider, "def new(self, tag):", wrapper) == wrapper
    assert "pass" in provider.retry_replacement.call_args.args[0]
    provider.retry_replacement.side_effect = None
    provider.retry_replacement.return_value = wrapper.replace("new(tag)", "new('fixed')")
    assert diagnosis.compatibility_repair(provider, "def new(self, tag):", wrapper) is None
