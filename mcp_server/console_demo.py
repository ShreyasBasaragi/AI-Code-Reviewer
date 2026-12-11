"""Self-contained examples. No disk or network access."""


def samples():
    cases = [
        (48, "Remove unused imports", "parser.py", "import sys\nimport os", "import os",
         "Remove sys. Only os is used in this module.", "committed", None),
        (48, "Remove unused imports", "paths.py", "return path.strip()", "return path.rstrip()",
         "Leading whitespace can be part of a file name. Check the intended normalization.", "suggestion_posted", None),
        (47, "Adjust pagination", "pages.py", "size = 20", "", "", "skipped", None),
        (46, "Format export helpers", "export.py", "limit=10", "limit = 10",
         "Use spaces around the assignment operator.", "downgraded_to_suggestion", "G3"),
        (45, "Clean up worker imports", "worker.py", "import os\nimport time", "import time",
         "Remove the unused os import.", "downgraded_to_suggestion", "G5"),
    ]
    rows = []
    for i, (number, title, path, before, after, comment, action, failed) in enumerate(cases):
        label = "" if not after else "hard" if action == "suggestion_posted" else "easy"
        lines = before.splitlines()
        header = f"@@ -1,1 +1,{len(lines)} @@"
        row = dict(repo="sample/critique", pr_number=number, title=title, head_sha=str(i + 1) * 40,
                   timestamp=f"2026-12-03T1{6-i}:24:00Z", hunk_id=f"demo:{path}:{header}", file_path=path,
                   original_code=before, diff=header + "\n-# TODO\n" + "\n".join("+" + line for line in lines),
                   proposed_code=after, model_comment=comment, groq_label=label, gate_results={}, final_action=action)
        if label == "easy":
            for j, reason in enumerate(["Within line limit", "Path allowed", "Unused import removed",
                                        "Candidate staged", "CI passed", "Head unchanged, fast-forward complete"], 1):
                gate = f"G{j}"
                if gate == failed:
                    reason = "No lint error removed" if gate == "G3" else "Regression tests failed"
                    row["downgrade_reason"] = f"{gate}: {reason}"
                row["gate_results"][gate] = {"passed": gate != failed, "reason": reason}
                if gate == failed:
                    break
        if not after:
            row["reason"] = "malformed_output"
        rows.append(row)
    return rows
