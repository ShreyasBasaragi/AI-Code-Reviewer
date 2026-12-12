# CodeMentor — Complete Project Context

> **Repository:** `c:\Major-Project` (`CodeMentor` — AI Code Reviewer for GitHub Pull Requests)
> **Latest Commit:** `59169b8` (`feat: implement Easy/Hard PR routing, 6 autocommit gates, and HMAC attestation`)
> **Document Scope:** Explains the full project background, architecture, models, modules, dual execution paths, test suite, and current workspace state on disk.

---

## 1. What CodeMentor Is

**CodeMentor** is an AI-assisted code review and remediation system built around GitHub Pull Requests. At its core, it combines:

1. **A local fine-tuned LLM** (`Qwen/Qwen2.5-Coder-3B-Instruct` + a PEFT LoRA adapter stored in `llm/model/` and zipped in `critique_adapter.zip`) to generate code review explanations and proposed fixes locally on an NVIDIA CUDA GPU.
2. **A hosted Groq classifier/fallback client** (`llm/groq_client.py`) used to classify issues as **`easy`** (formatting/style/lint) vs **`hard`** (security/logic/runtime risk) — or optionally act as a hosted review/fix provider with explicit admin source-sharing consent.
3. **GitHub PR integration** (`mcp_server/github_webhook.py`, `mcp_server/github_pr.py`, `mcp_server/routing.py`) to receive webhook events, inspect diffs, post review comments / GitHub `suggestion` blocks, or run automated safety gates before committing trivial fixes.
4. **Additional subsystems accumulated over sprints:** RAG v2/v3 with ChromaDB, a training-data curation package (`dataset_pipeline/`), offline evaluation runners (`evaluation/`), deterministic AST security checks (`static_analysis.py`), a FastMCP stdio tool server (`mcp_server/server.py`), a FastAPI backend (`mcp_server/http_api.py`), and a React/Vite web UI (`frontend/`).

---

## 2. How the Project Evolved (Why Multiple Architectures Coexist)

The codebase reflects several development stages layered on top of one another:

1. **Midsem Prototype (RAG + Local Qwen + FastMCP + Windows Toast):**
   - Built `rag/` (ChromaDB v2 with `all-MiniLM-L6-v2` embeddings), `llm/` (`BaseLLM`, `QwenLLM`, `GroqLLM`), `mcp_server/orchestrator.py`, `mcp_server/server.py` (FastMCP tools: `review_code`, `review_file`, `review_diff`), `mcp_server/notifier.py`, and root demo/eval scripts (`demo_midsem.py`, `evaluate_llm.py`, `calculate_nlp_scores.py`, `setup_demo_prs.py`).
2. **Hardening & Fix Lifecycle Phases (Phases B, C, D, H):**
   - Added strict schema grounding (`review_schema.py`), deterministic Python AST checks (`static_analysis.py`), fix generation/verification/approval lifecycle (`fix_generation.py`, `fix_verification.py`, `fix_lifecycle.py`, `mcp_server/lifecycle_store.py`, `mcp_server/state.py`), lazy CUDA-only LoRA loading (`llm/qwen_peft.py`), and the FastAPI + React UI (`mcp_server/http_api.py`, `frontend/`).
   - Added `dataset_pipeline/` (`qwen2.5-code-review-chat-v1` chat format) and RAG v3 prep/build (`rag/v3/`), plus extensive offline experiment harnesses (`evaluation/`).
3. **Webhook + Autonomous Commit + Defense-in-Depth Infrastructure (Plans J1–J4B):**
   - Added signed SQLite-backed webhook intake (`mcp_server/github_webhook.py`), argon2/session admin auth (`mcp_server/admin_auth.py`, `mcp_server/admin_cli.py`), credential storage (`mcp_server/credential_store.py` with macOS Keychain ctypes + 5 scoped token keys), fail-closed JSON repo policy (`mcp_server/github_policy.py`), signed Brier/ECE confidence calibration (`mcp_server/confidence.py`), remote gVisor/Docker execution (`mcp_server/behavioral_verification.py`, `deploy/behavioral_executor/`), GitHub Actions CI polling (`mcp_server/github_ci.py`), and action orchestration (`mcp_server/github_actions.py`, `mcp_server/github_action_coordinator.py`, `mcp_server/autonomous_fixes.py`, `mcp_server/autonomous_preflight.py`).
   - Live testing under that J2/J3 path stalled at Gate 2 because Groq rejected `groq_static_finding_assessment_format()` with HTTP 400 (documented in `docs/AUTONOMOUS_COMMIT_ARCHITECTURE_ANALYSIS.md`).
4. **Latest Commit (`59169b8`) — Streamlined Easy/Hard Routing Pipeline:**
   - Added `mcp_server/routing.py` (969 lines), `mcp_server/hmac_attest.py` (208 lines), `GroqLLM.classify_hunk_plaintext()` in `llm/groq_client.py`, and `QwenPEFTProvider.analyze_code_plaintext()` in `llm/qwen_peft.py`, along with 64 unit tests (`tests/test_routing.py` [40 tests] and `tests/test_hmac_attest.py` [24 tests]).
   - **Important gap:** `routing.py::route_hunk()` was built standalone and tested with mocks, but **is not yet wired** into `github_webhook.py` or `http_api.py`, and `route_hunk()` currently accepts an already-parsed `patched_code` argument rather than invoking `QwenPEFTProvider` itself.

---

## 3. Repository Map & Subsystems

### A. LLM & Model Layer (`llm/`)

| File / Path | Purpose | Key Details |
|---|---|---|
| `llm/model/` | Unpacked PEFT LoRA weights + tokenizer | Base: `Qwen/Qwen2.5-Coder-3B-Instruct`, `peft_type: LORA`, `r: 16`, `lora_alpha: 32`, `lora_dropout: 0.05`, 7 target modules (`q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj`), weights in `adapter_model.safetensors` (~119.8 MB) |
| `critique_adapter.zip` | Zipped copy of the adapter (~114.8 MB) in repo root | Tracked in repo alongside unpacked `llm/model/` |
| `llm/qwen_peft.py` | Lazy CUDA-only Transformers + PEFT provider (`QwenPEFTProvider`) | Validates safetensors keys/shapes without loading weights (`inspect_qwen_artifacts`), enforces `device="cuda"` with `local_files_only=True` (no auto-download, no CPU/MPS fallback, default 1.5 GiB floor in `from_environment()`), defines structured `analyze_code()`, `generate_fix()`, and plain-text `analyze_code_plaintext()` + `describe_issue()`. Currently imports `rag.augment.augment_context`. |
| `llm/qwen_client.py` | Compatibility wrapper (`QwenLLM`) | Wraps local Qwen PEFT provider |
| `llm/groq_client.py` | `GroqLLM` client | Implements strict-JSON review/fix/confidence methods (`openai/gpt-oss-20b` pinned in `STRICT_STRUCTURED_OUTPUT_MODELS`) **and** `classify_hunk_plaintext()` (temperature `0`, `max_completion_tokens=5`, returns `"easy"` or `"hard"`). Note: top of file imports `from mcp_server.confidence import valid_model_confidence_estimate` and `from evaluation.rate_limit import ...`. |
| `llm/base.py` | `BaseLLM` abstract interface | Shared base class for providers |
| `llm/provider_factory.py` & `llm/provider_settings.py` | Provider selection & persistent consent/model settings | Supports `qwen_local` (legacy alias `qwen`) and hosted `groq` (requires explicit source-sharing opt-in) |

**Prompt Format Note (`dataset_pipeline/src/dataset_pipeline/training_serialization.py` vs `llm/qwen_peft.py`):**
- During adapter training (`SERIALIZATION_VERSION = "qwen2.5-code-review-chat-v1"`), prompts used structured headers:
  - `defect_detection`: `"Task: defect_detection\n\nFunction:\n```\n{before}\n```"`
  - `fix_recommendation`: `"Task: fix_recommendation\n\nBefore code:\n```\n{before}\n```\n\nDiff context:\n```diff\n{diff}\n```\n\nReview comment:\n{comment}"`
  - `review_comment_generation`: `"Task: review_comment_generation\n\nCode context:\n```\n{before}\n```\n\nDiff context:\n```diff\n{diff}\n```"`
- Meanwhile, `llm/qwen_peft.py::analyze_code_plaintext()` currently wraps inputs with `rag.augment.augment_context(code, context or [])` rather than constructing the `"Task:"` / `"Before code:"` / `"Diff context:"` blocks.

---

### B. Target Routing Pipeline (`mcp_server/routing.py` & `mcp_server/hmac_attest.py`)

Added in commit `59169b8`:

1. **`parse_model_output(raw)`**: Splits plain-text model output into `(review_comment, proposed_code_block)` by matching the first ```` ```...``` ```` fenced block; returns `("", "")` if input is empty/whitespace.
2. **`classify_with_groq(hunk_text, model_comment)`**: Calls Groq (`GROQ_MODEL` env var, default `"llama3-8b-8192"` inside `routing.py`, `temperature=0`, `max_tokens=5`) and returns `"easy"` only if `raw.strip().lower() == "easy"`; everything else (missing key, errors, `"Easy."`, unexpected text) returns `"hard"`.
3. **Hard path (`post_suggestion_comment`)**: Posts an inline GitHub PR review comment (`/pulls/{pr_number}/comments`) containing the explanation and a GitHub ```` ```suggestion ```` block. No commit is attempted.
4. **Easy path (`route_hunk`)**: Runs Gates **G1–G6** in strict order; any failure invokes `_downgrade(...)` to post a suggestion comment instead:
   - **G1 (`gate_blast_radius`)**: Counts `+` / `-` lines (excluding `+++` / `---`); fails if `> 3` changed lines.
   - **G2 (`gate_protected_paths`)**: Rejects paths under `.github/`, `auth/`, `infra/`, or containing `migrations/`.
   - **G3 (`gate_linter`)**: Dispatches by extension — `.py` → `ruff`, `.js/.jsx/.ts/.tsx` → `eslint` (`npx --no-install`), `.go` → `go vet`; rejects other extensions (`.java`, `.kt`, `.rb`, `.rs`, `.cpp`, `.c`, `.cs`, `.swift`, unknown). Passes only if **at least 1 lint code was removed AND 0 new lint codes were added**.
   - **G4 (`gate_staging`)**: Creates `candidate-<pr_number>-<sha1[:7]>` from `base_sha`, signs the patch using `hmac_attest.sign_patch()` (`CRITIQUE_HMAC_SECRET`), embeds `Critique-HMAC: <64-hex>` into the commit message, and commits via GitHub Contents API (`PUT /contents/{file_path}`). Never commits directly to the PR branch.
   - **G5 (`gate_ci`)**: Dispatches `GITHUB_CANDIDATE_WORKFLOW_NAME` (default `candidate-verification.yml`) on `candidate_branch` and polls GitHub Actions runs until `status == "completed"`; only `conclusion == "success"` passes; timeout (`300s` default) counts as failure.
   - **G6 (`gate_atomic_push`)**: Confirms PR branch HEAD SHA still equals `original_head_sha`, reads candidate commit message and runs `hmac_attest.verify_patch()` (`CRITIQUE_HMAC_REQUIRED=0` soft-skips if secret is unset; `1` blocks), then executes a non-force `PATCH /git/refs/heads/{pr_branch}` with `{"sha": candidate_sha, "force": False}`.
5. **Cleanup (`finally` block)**: Calls `cleanup_candidate_branch()` (`DELETE /git/refs/heads/{candidate_branch}`) on both success and failure.
6. **Structured Logging (`_emit_log`)**: Emits one JSON line per hunk via `critique.routing` logger containing `hunk_id`, `file_path`, `model_comment`, `proposed_code`, `groq_label`, `gate_results`, `final_action` (and `downgrade_reason` on downgrade).

---

### C. Legacy / Parallel HTTP, Webhook, MCP & Safety Infrastructure (`mcp_server/` & root)

| Component | Files | What It Does |
|---|---|---|
| **HTTP API & Frontend** | `mcp_server/http_api.py` (1,621 lines), `frontend/` (React + TypeScript + Vite) | FastAPI app with `/api/health`, `/api/reviews*`, `/api/fixes*`, `/api/github/pr-reviews`, `/api/github/webhook*`, and `/api/admin/*` routes. Frontend provides manual Python editor, PR review UI, AI settings, and GitHub settings. |
| **Webhook Receiver** | `mcp_server/github_webhook.py` (789 lines) | Validates `X-Hub-Signature-256` HMAC (`verify_signature`), canonical UUID `X-GitHub-Delivery`, PR payload identity (`parse_delivery`), and queues deliveries in SQLite (`WebhookDeliveryStore`). Currently feeds `_run_webhook_review` + `GitHubActionCoordinator` in `http_api.py`. |
| **GitHub PR REST Client** | `mcp_server/github_pr.py` (1,117 lines) | `GitHubRESTClient` and `GitHubPRReviewService` using stdlib `urllib.request`, PR URL validation, bounded file pagination, unified diff parsing, static+LLM review merging, and `repository_context` support. |
| **Legacy Orchestrator & Fix Lifecycle** | `mcp_server/orchestrator.py`, `static_analysis.py`, `review_schema.py`, `fix_generation.py`, `fix_verification.py`, `fix_lifecycle.py`, `mcp_server/state.py`, `mcp_server/lifecycle_store.py` | Shared structured-JSON review pipeline (`run_review_pipeline`), 5 AST security rules, fix generation/syntax check, and in-memory + SQLite state (`~/.local/state/ai-code-reviewer`). |
| **Old Autonomous Fix / Policy Stack** | `mcp_server/autonomous_fixes.py`, `mcp_server/autonomous_preflight.py`, `mcp_server/github_actions.py`, `mcp_server/github_action_coordinator.py`, `mcp_server/github_policy.py`, `mcp_server/github_ci.py`, `mcp_server/confidence.py`, `mcp_server/behavioral_verification.py`, `deploy/behavioral_executor/` | Pre-`routing.py` J2/J3 fail-closed autonomous commit machinery: JSON policy store, signed Brier/ECE calibration manifests, GitHub Actions attestation workflows, and isolated Docker/gVisor pytest runner. |
| **Auth, Credentials & Notifications** | `mcp_server/admin_auth.py`, `mcp_server/admin_cli.py`, `mcp_server/credential_store.py`, `mcp_server/notifier.py`, `mcp_server/server.py` | Argon2id password DB + bootstrap tokens + HTTP session cookies; env/memory/macOS-Keychain credential store; Windows desktop toasts; FastMCP stdio server. |

---

### D. RAG, Dataset Pipeline, Evaluation & CI

- **RAG (`rag/`):**
  - **v2** (`rag/retrieve.py`, `rag/augment.py`, `rag/ingest.py`, `rag/config.py`, `rag/CORPUS_V2.md`): ChromaDB (`rag/data/chroma_db/`, `all-MiniLM-L6-v2`) with 6,100 chunks across 3 categories (5,200 Microsoft CodeReviewer `Comment_Generation` train split, 550 CWE/OWASP security patterns, 350 PEP 8/Google Style/Bandit rules).
  - **v3** (`rag/v3/`, `rag/build_v3.py`, `rag/prepare_v3.py`, `rag/retrieve_v3.py`): Extended multi-language chunking, holdout manifest checks, and staging build scripts.
- **Training Dataset Pipeline (`dataset_pipeline/`):** Offline package for fetching, normalizing, deduplicating, splitting, and serializing training datasets (`microsoft`, `devign`) for LoRA fine-tuning.
- **Evaluation (`evaluation/` & root scripts):** `runner.py`, `metrics.py`, `quality.py`, `rate_limit.py`, `security_corpus.py`, `chroma_snapshot.py`, `phase_e3_4_*.py/.sh`, plus `calculate_nlp_scores.py` and `evaluate_llm.py`.
- **GitHub Actions Workflows (`.github/workflows/`):**
  - `quality.yml`: Offline `pytest -q tests dataset_pipeline/tests rag/tests` + frontend Vitest tests and Vite build.
  - `candidate-verification.yml`: Manual `workflow_dispatch` workflow (`candidate-syntax`, `candidate-static`, `candidate-regression`) designed for G5 candidate branch checks; note its `candidate-regression` job builds a Docker image from `deploy/behavioral_executor/Dockerfile`.
  - `behavioral-attestation.yml`: Attestation companion workflow.
- **Deployment (`deploy/`):** `compose.yaml`, `Dockerfile.api`, `Dockerfile.frontend`, `nginx.conf`, plus the un-deployed `deploy/behavioral_executor/` gVisor/Docker service.

---

## 4. Environment Configuration & Runtime Tooling

From `.env.example` and `requirements.txt`:
- **Required Env Vars for Target Workflow:** `GROQ_API_KEY`, `GITHUB_TOKEN`, `GITHUB_CANDIDATE_WORKFLOW_NAME=candidate-verification.yml`
- **Model/Runtime Env Vars:** `AI_CODE_REVIEWER_PROVIDER=qwen_local`, `AI_CODE_REVIEWER_FIX_PROVIDER=qwen_local`, `QWEN_BASE_MODEL_ID=Qwen/Qwen2.5-Coder-3B-Instruct`, `QWEN_ADAPTER_PATH=llm/model`, `USE_TF=0`, `USE_TORCH=1`
- **Optional Attestation Env Vars:** `CRITIQUE_HMAC_SECRET`, `CRITIQUE_HMAC_REQUIRED=0`
- **Key Dependencies (`requirements.txt`):** `torch>=2.2.0`, `transformers>=4.40.0`, `accelerate>=0.28.0`, `peft>=0.10.0`, `safetensors>=0.4.3`, `groq>=1.0,<2`, `fastapi>=0.110,<1`, `uvicorn>=0.27`, `httpx>=0.27`, `cryptography>=44.0`, `fastmcp>=3.0.0`, `mcp>=1.0.0`, `ruff>=0.1.0`, `pytest>=7.0.0`, `chromadb>=0.4.0`, `sentence-transformers>=2.2.2`, `datasets>=2.16.0`, `pandas>=2.0.0`, `pyarrow>=12.0.0` (note: `requests` is imported directly in `mcp_server/routing.py`).

---

## 5. Current On-Disk Workspace State (As of 2026-12-03)

An earlier simplification pass began before being paused cleanly at the user's request (`"ok dont edit anything"`). As a result, `git status` currently shows:
- **`mcp_server/admin_auth.py` (Modified):** Repaired an `IndentationError` / repeated `hasattr(os, 'fchmod')` + nested `hasattr(os, 'getuid')` chain left by `scripts/patch_windows_compat.py`.
- **`mcp_server/github_policy.py` (Modified):** Repaired the same repeated `try:` / `hasattr(os, 'fchmod')` / `fcntl` corruption caused by `scripts/patch_windows_compat.py`.
- **`mcp_server/credential_store.py` (Modified):** Original backed up to `archive/mcp_server/credential_store.py`; working file simplified to env-var + in-memory storage (macOS `MacKeychain` / `ctypes` and 3 extra token names removed).
- **`mcp_server/http_api.py` (Modified — incomplete edit):** During a reverted partial simplification, lines 478–481 inside `create_app()` lost the arguments/closing `)` on `GitHubWebhookProcessor(`, which currently causes a `SyntaxError` when importing `mcp_server.http_api`.
- **`archive/` & `scripts/_archive_helper.py` (Untracked):** `archive/` holds 130 copied files with explanatory first-line comments; the source copies in the workspace were **not deleted** yet.
