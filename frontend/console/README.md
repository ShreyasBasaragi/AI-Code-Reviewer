# CodeMentor Review Console

Run the commands below in PowerShell from the repository root with the existing Python environment and frontend packages installed. The console uses the project's React and Vite dependencies. It has no separate install.

## Run locally

Start one read-only API in the first terminal. For real reviews, use

```powershell
python -m mcp_server.console_api
```

For five sample hunks instead, use

```powershell
python -m mcp_server.console_api --demo
```

In a second terminal, start the console.

```powershell
npm.cmd --prefix frontend run dev -- --config console/vite.config.mjs
```

Open [Review Console](http://127.0.0.1:5174). The development server proxies API requests to port 8010. Restart the API and reload the page to switch sources. Demo mode skips both real files, disables outbound review links and shows “Sample data, not real reviews” on every page. It includes a commit, a hard suggestion, a skip and two downgrades at G3 and G5.

The standalone reader binds to 127.0.0.1 and has no login. Use it on a trusted machine and keep both ports private. The existing FastAPI application also registers the review routes under its administrator check and retains its existing health check. The standalone reader runs independently of the webhook server. It never starts reviews. For new real data, run the existing configured webhook service as usual, for example with `python -m uvicorn mcp_server.http_api:app --host 127.0.0.1 --port 8000`.

## Pages

- **Overview** refreshes every ten seconds. It shows the latest refresh time, PR and hunk totals, an action breakdown, failed gates and recent PRs. Failed publications appear separately. The skipped log line count measures unreadable records, independent of review skips.
- **Pull requests** groups matching hunks by repository and PR number. Search by repository or number and filter by action, label, exact repository and inclusive dates. Dates use the recorded date, while review times display in local time. Counts reflect the active filters.
- **PR detail** compares the reviewed PR-head code and proposed fix alongside a numbered PR diff. Use J and K to move between hunks on the page. Expand a gate for its reason or Raw JSON for a formatted, redacted record. Copy fix copies the displayed proposal. Publication links appear when a usable GitHub URL or commit SHA is available.
- **Evaluation** shows recorded exact match, edit similarity, ROUGE-L and accuracy with their recorded baselines. ROUGE-L measures word overlap, not correctness. Fix scores show the diff is applied correctly.

GitHub webhook reviews split PR changes into hunks. Base Qwen identifies a changed line and explains the issue. Python rules classify the finding, then the repair adapter proposes code. Easy candidates must preserve the Python AST and comments. Hard findings go to suggestions. Eligible easy findings pass through G1 (at most three changed lines in one file), G2 (protected paths), G3 (remove a lint error and introduce none), G4 (candidate branch), G5 (syntax, lint and tests) and G6 (unchanged head and non-force fast-forward). A failed gate triggers a suggestion attempt. The console displays the recorded outcome and never executes a gate.

## Data and limits

The writer appends one UTF-8 JSON object per reviewed hunk to `logs/reviews.jsonl`. Set `$env:CRITIQUE_REVIEW_LOG` to the same absolute file path in the webhook and reader terminals to override it. Only the default path is ignored by Git. Keep custom logs outside version control. The existing application logger also receives the redacted record. Treat logs as private source code. Restrict access and arrange retention locally.

New PR reviews record the detector in `diagnosis_source` and the selected line in `diagnosis_line`. Rule labels use `label` and `classification_reason`. Older records can use `groq_label`. Existing fields include `hunk_id`, `file_path`, `model_comment`, `proposed_code`, `groq_label`, `gate_results`, `final_action` and optional `reason`, `downgrade_reason` and `commit_sha`. The logging extension adds

- `repo`, `pr_number`, `title`, `head_sha` and UTC `timestamp`
- `diff` and `original_code`, each capped at 16,384 characters including the visible truncation marker
- `comment_url` and `comment_id` for published comments, or `commit_url` and `commit_id` (SHA) for committed changes.

The writer and reader redact recognized secret assignments, authorization headers, common token formats and known secret environment values. The writer also masks the supplied GitHub token. Arbitrary unlabeled secrets in source cannot always be recognized. Logging failures report the exception type to stderr and leave the review decision intact.

Missing logs give an empty view. Invalid records and unterminated lines are counted and skipped until readable. Legacy records need a hunk ID and recognized final action. Missing details show as unavailable. Records missing PR identity share an Unavailable group excluded from the PR total. A hunk skipped before source matching has no verified original code. Repeated IDs resolve to the latest appended record in the single-hunk endpoint. The reader scans the file on each request, so large logs may require rotation.

No evaluation results file was present during implementation. The optional `evaluation/eval_results.jsonl` reader accepts a task name in `task` with numeric fields in `metrics` or directly on the row, or a task name as a key containing the metric object. Supported keys are

| Task | Metrics |
| --- | --- |
| fix_recommendation | exact_match, edit_similarity |
| review_comment_generation | rouge_l, generic_baseline |
| defect_detection | accuracy, majority_baseline |

The last available value for each metric is displayed as supplied. No missing score is estimated. Other formats require a verified sample to map.

## Read-only API and checks

GET `/api/health`, `/api/stats`, `/api/prs`, `/api/prs/{pr_id}/hunks` and `/api/hunks/{hunk_id}` are available. Use the opaque PR ID returned by the list. Collections and stats support `action`, `label`, `repo`, `q`, `date_from` and `date_to`. Lists use one-based `page` and `size` up to 100.

Run tests with an isolated log path in a separate terminal.

```powershell
$env:CRITIQUE_REVIEW_LOG = Join-Path $env:TEMP ([guid]::NewGuid().ToString() + '.jsonl')
python -m pytest -q -rs --tb=line
npm.cmd --prefix frontend test -- --reporter=dot
frontend\node_modules\.bin\vite.cmd build --config frontend/console/vite.config.mjs
```

[Pipeline patch](pipeline.diff) records the exact logging and registration edits relative to the workspace before console work.
