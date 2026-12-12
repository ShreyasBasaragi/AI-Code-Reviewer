# CodeMentor

CodeMentor is a local, single-user console for reviewing GitHub pull requests. **Anyone who can reach this service can use the stored GitHub token.** Hosting it for others requires authentication first.

## Start locally

Use Python 3.11 or 3.12 and Node.js 22. For inference, install CUDA-enabled PyTorch on an NVIDIA GPU, cache `Qwen/Qwen2.5-Coder-3B-Instruct` locally and put the matching LoRA adapter in `llm/model/`. The worker loads it on demand and reuses it.

Run these commands in PowerShell from the repository root.

```powershell
python -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Generate the encryption key once. Put the output in `CRITIQUE_ENCRYPTION_KEY` in the root `.env` and keep the key private. Existing process variables take precedence. Restart after changes.

```dotenv
CRITIQUE_ENCRYPTION_KEY=
GITHUB_CANDIDATE_STAGING_ENABLED=false
GITHUB_AUTONOMOUS_COMMIT_ENABLED=false
```

```powershell
python start_codementor.py
```

Open [CodeMentor](http://127.0.0.1:5173/). The launcher builds the existing React app with Vite and serves the UI and API together. Use Ctrl+C to stop it. Use one launcher instance per database. The launcher requires `--allow-remote` to bind a non-local address. Even with that flag, requests require a localhost or 127.0.0.1 Host. The server also checks the browser origin and session CSRF token on writes.

## Review a PR

1. **Settings** validates a GitHub token and stores it with Fernet encryption. Use a fine-grained token for the chosen repositories with Metadata and Contents read and Pull requests write. GitHub may omit permission details for fine-grained tokens. Replace or remove the connection here. Keep the same encryption key across restarts. The new console uses this saved connection independently of any legacy `GITHUB_TOKEN` entry.
2. **Repos** lists accessible repositories. Select one, optionally add reference docs, and choose an open non-draft PR from that repository. **Run review can publish GitHub comments immediately.** The console checks the selected base and head revisions and opens the run. An active review blocks another submission for that head.
3. **Runs** lists console reviews newest first. Search by title or number and filter by repository, date, outcome or status. Open a run for its timeline, retrieved references, diff, feedback, code, gate explanations and GitHub links. Cancel queued runs immediately. Running reviews check cancellation before each hunk. Completed writes remain on GitHub. Repeat runs can compare model output, with previously processed findings skipped before repeat publication.
4. **Notifications** shows persistent queue, start and completion events. The bell, status bar and open run refresh every two seconds. Open a notification to inspect the review.

### Repository controls

- **Use reference docs in reviews** defaults off. Under Reference docs, upload UTF-8 MD, RST or TXT, or text-based unencrypted PDF. Limits are 10 MiB per upload, 50 documents per repository, 500,000 extracted characters and 150 PDF pages. Click a name to download the original. Re-upload older entries to make originals downloadable. Deleting a document removes its original and indexed sections. Existing run records remain.
- With retrieval on, CodeMentor uses changed lines and diagnostics to rank guidance. It selects up to one document section, one similar function from the same Python file and one relevant prior Python fix from the same repository that passed all six gates. Documents are cached for the run. The log reports retrieved documents and past fixes. The model may omit references that exceed its context budget. Keep sensitive data out of documents because model comments may quote them.
- **Allow autocommit for easy fixes** defaults off. When off, easy fixes become suggestions and the six gates show as unreached. To allow commits, enable both server flags shown above, grant Contents and Actions write access and install the [candidate verification workflow](.github/workflows/candidate-verification.yml) with its supporting tools in the target repository. The existing policy must allow the PR head branch. Set `GITHUB_ACTION_POLICY_PATH` to a private JSON file like the following, preserving any existing repository policies.

```json
{
  "version": "github-action-policy-v1",
  "repositories": {
    "owner/repository": { "permitted_branches": ["review-test"] }
  }
}
```

## Storage and scope

The console keeps the encrypted token, run history, notifications and action records in `~/.critique/console.sqlite3`. The document catalog and originals live in `~/.critique/knowledge.sqlite3` (override with `CRITIQUE_KNOWLEDGE_DB`). Document retrieval uses repository-scoped cosine search in ChromaDB at `~/.critique/knowledge.chroma` (override with `CRITIQUE_CHROMA_DIR`). It embeds text on the CPU with a locally cached `sentence-transformers/all-MiniLM-L6-v2` model. Set `CRITIQUE_MINILM_PATH` to use a specific local MiniLM snapshot. Existing uploads are indexed on their first retrieval. Review data and documents contain private code and are stored locally in readable form. The pipeline continues writing redacted JSONL to `logs/reviews.jsonl` or `CRITIQUE_REVIEW_LOG`. Diff, original and proposed code fields are capped at 16,384 characters each.

The console shows runs submitted through this launcher. Older JSONL records lack reliable run boundaries and remain accessible through the [standalone reader](frontend/console/README.md). The legacy admin and webhook service remains separate. The local console does not receive webhooks, merge PRs or provide multi-user access.

Existing dependencies provide Fernet encryption, dotenv loading, FastAPI, SQLite and the UI. The added runtime requirement `pypdf` extracts PDF text. Text files are checked for UTF-8 and binary control bytes, and PDFs are checked for a signature, end marker and readable structure.

## What happens to a pull request

The worker pins the PR revision and processes each hunk in three stages.

1. Base Qwen reads the numbered file with changed lines and Ruff diagnostics marked. For files above the model's input limit, it reads smaller regions containing the changed code, nearby definitions and imports.
2. The worker matches reported lines and rule codes against Ruff. Verified diagnostics are classified by the routing rules. The console records unsupported claims without publishing a patch.
3. The repair adapter receives the selected line and the verified feedback. It can replace the line or request a deletion when the Ruff edit supports it. A deletion retry can show surrounding code and check that the adapter preserved it. If the adapter cannot remove an unused import, the worker can use Ruff's safe whole-line deletion.

Targeted repairs with a Ruff edit must match that edit, parse as valid Python and resolve the diagnostic without adding lint errors. The console displays the selected line and classification reason. Historical reviews retain their original labels.

The router posts the explanation and replacement as an inline GitHub suggestion for hard findings. Easy findings eligible for automatic fixes pass six checks in order.

| Gate | Requirement |
| --- | --- |
| G1 | The input hunk and proposed change stay within the three-line limit. A lower repository limit applies to the fix. |
| G2 | The file is outside protected paths. |
| G3 | Ruff, ESLint or go vet removes a diagnostic and introduces none. Unsupported files fall back to suggestions. |
| G4 | Stage the reconstructed file on a temporary branch from the reviewed head. Sign the patch when configured. |
| G5 | Dispatch the candidate SHA and require successful syntax, static and pytest jobs, plus any configured checks. |
| G6 | Recheck the PR head, candidate SHA and attestation before a non-force branch update. |

A failed gate falls back to a suggestion. Cleanup runs after staging, including on failure. After one successful commit the remaining hunks from that delivery are suggestion-only because their line numbers refer to the previous head. The worker suppresses confirmed self-generated commits. The `critique.routing` logger records each hunk outcome including generated code and review text.

## Verification

Run these checks in a separate PowerShell window so the temporary log and document paths do not affect subsequent app launches.

```powershell
$env:CRITIQUE_REVIEW_LOG = Join-Path $env:TEMP ([guid]::NewGuid().ToString() + '.jsonl')
$env:CRITIQUE_KNOWLEDGE_DB = Join-Path $env:TEMP ([guid]::NewGuid().ToString() + '.sqlite3')
python -m pytest -q
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

The offline tests use mocked external services. They cover signed delivery, hunk replacement, fallback, staging, CI and HMAC verification. The `archive/` directory preserves retired experiments, retrieval and training tools, historic documentation, the previous autonomous workflow and their tests. It is excluded from test discovery and Docker builds.

## Contributors
- **Shreyas Basaragi** — [GitHub](https://github.com/ShreyasBasaragi)
- **Atharv Dalvi** — [GitHub](https://github.com/4EdmunPeyton21)
