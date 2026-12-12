<!-- Archived: documentation for the former review pipeline. -->
# Critique — Autonomous AI Code Reviewer for GitHub Pull Requests

[![Python 3.12](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![PyTorch](https://img.shields.io/badge/PyTorch-2.6.0%2Bcu124-EE4C2C.svg)](https://pytorch.org/)
[![Model](https://img.shields.io/badge/Base%20Model-Qwen%202.5%20Coder%203B-purple.svg)](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct)
[![PEFT LoRA](https://img.shields.io/badge/Fine--Tuning-PEFT%20LoRA-orange.svg)](https://github.com/huggingface/peft)
[![Vector DB](https://img.shields.io/badge/RAG-ChromaDB-brightgreen.svg)](https://www.trychroma.com/)
[![MCP](https://img.shields.io/badge/Protocol-Model%20Context%20Protocol%20(FastMCP)-black.svg)](https://github.com/jlowin/fastmcp)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Critique** is an AI code review system combining **Retrieval-Augmented Generation (RAG)**, deterministic Python static analysis, structured findings, safe fix verification, and human-controlled export. Review inference can use a hosted provider or an explicitly selected CUDA-only Qwen2.5-Coder-3B-Instruct + PEFT adapter. Local inference uses Transformers and PEFT without automatic downloads, quantization, CPU/MPS fallback, or model loading during backend startup.

> **Release status (2026-11-19):** The repository contains a tested offline
> review/fix workflow and GitHub webhook/action integrations, but the full
> production and autonomous-review claims in older sections below have not
> been validated against external systems. No live Groq inference, GitHub delivery/write, CUDA inference,
> container startup, or behavioral execution was performed in the final sprint.
> GitHub comments are policy-gated and disabled by default; autonomous commits
> are implemented behind independent fail-closed gates and disabled by default.
> No production commit has been attempted or validated. The recorded benchmark figures below are historical
> project claims and are not current release verification results. See
> [final release verification](docs/FINAL_SPRINT_RELEASE_REPORT.md),
> [autonomous-fix implementation results](docs/AUTONOMOUS_COMMIT_IMPLEMENTATION_RESULTS.md),
> [Task 7 runtime evidence](docs/FINAL_SPRINT_TASK7_RESULTS.md), and the
> [Qwen teammate handoff](docs/QWEN_TEAMMATE_HANDOFF.md).

---

## Architecture Overview

```mermaid
flowchart TD
    A["GitHub Pull Request Opened / Updated"] --> B["MCP / Webhook / CLI Ingestion"]
    B --> C["Diff Parser (Extracts Hunks & Affected Lines)"]

    subgraph S1 ["1. Context & Local AI Reasoning"]
        C --> D["ChromaDB Vector DB (RAG)"]
        D -->|Style rules, security guidelines, past reviews| E["Local Fine-Tuned Qwen 2.5 Coder 3B + LoRA (RTX 3050 GPU)"]
        C -->|Code Hunk| E
        E -->|Plain Text: Review Comment + Proposed Code Block| F["Output Parser (Extracts comment & code)"]
    end

    subgraph S2 ["2. Rapid Triage & Classification"]
        F --> G["Groq API (Llama 3, temp=0, max_tokens=5)"]
        G -->|Classifies finding| H{"Is finding 'easy'?"}
    end

    subgraph S3 ["3. Routing & Execution"]
        H -->|HARD: Security, Logic Bugs, Complex Flaws| I["POST GitHub PR Review Comment<br/>(Explanation + suggestion block)"]
        H -->|EASY: Style, Lint, Type Hints, Formatting| J["Run 6 Autocommit Gates (G1 to G6)"]

        J -->|Any Gate Fails| K["Downgrade to HARD Path<br/>(Post suggestion comment + log reason)"]
        J -->|All Gates Pass| L["Autocommit to PR Branch via Candidate Staging"]
    end
```

---

## Key Features

1. **RAG-Augmented Code Analysis:**
   - Vector database powered by **ChromaDB** using `all-MiniLM-L6-v2` embeddings.
   - Automatically retrieves relevant Python engineering standards, security anti-patterns (e.g., SQL injections, resource leaks, mutable default parameters), and historical review precedents.
   - Fully deterministic context augmentation ensuring reliable model conditioning.

2. **Fine-Tuned Domain LLM (Qwen 2.5 Coder 3B):**
   - Base model: `Qwen/Qwen2.5-Coder-3B-Instruct`.
   - Low-Rank Adaptation (**LoRA**) targeting attention projection layers (`q_proj`, `k_proj`, `v_proj`, `o_proj`, rank=8, alpha=16).
   - Dynamic **4-bit NF4 Quantization** via `bitsandbytes`, enabling local inference inside **~1.8 GB VRAM** on an **NVIDIA RTX 3050 Laptop GPU** (average latency: **17.9s** per review).

3. **Autonomous Easy vs. Hard Classification:**
   - Heuristically categorizes issues into:
     - **`[Hard]`**: SQL injection, memory leaks, unclosed descriptors, logic flaws, authentication/security vulnerabilities.
     - **`[Easy]`**: Variable naming, PEP 8 style, docstrings, formatting, readability.
   - Defaults to `Hard` when ambiguous to guarantee developer attention on edge cases.

4. **Model Context Protocol (MCP) & Real-Time Notifications:**
   - Implements the open **FastMCP** server standard (`review_code`, `review_file`, `review_diff` tools).
   - Triggers native **Windows Desktop Toast notifications** immediately upon detecting high-severity flaws.
   - Posts structured review comments with code recommendations (`# BAD` vs. `# GOOD`) directly onto GitHub PRs via the REST API.

---

## Quantitative Evaluation Benchmark

The pilot fine-tuned model and RAG pipeline were quantitatively benchmarked across a curated test suite of vulnerable and clean code samples:

### Classification & Detection Metrics

| Metric | Score | Description |
|---|:---:|---|
| **Recall (Bug Detection Rate)** | **66.7%** | Successfully detected 2 out of 3 actual bugs (caught SQL injections, credential leaks, mutable defaults, and bare except clauses). |
| **Precision** | **57.1%** | Percentage of flagged issues that were true functional/security defects. |
| **F1-Score** | **0.615** | Balanced harmonic mean of precision and recall. |
| **Category Match Rate** | **50.0%** | Accuracy in categorizing the specific vulnerability type (`Security` vs. `Bug`). |
| **Inference Latency** | **17.90s** | Average review generation time on local RTX 3050 GPU (4 GB VRAM). |

### Linguistic & Code Generation Quality (ROUGE & BLEU)

Evaluated against reference human expert code reviews:

| Metric | Overall Score | Peak Score (SQL Injection) | What It Measures |
|---|:---:|:---:|---|
| **ROUGE-L (L-Score)** | **16.91%** | **27.6%** | Longest Common Subsequence (sentence structure alignment with expert reviewers). |
| **ROUGE-1** | **22.91%** | **35.3%** | Unigram lexical overlap (accurate domain terminology). |
| **ROUGE-2** | **8.15%** | **17.9%** | Bigram phrase and recommendation continuity. |
| **BLEU-4** | **4.21%** | **15.2%** | N-gram exact match precision against human reference code fixes. |

---

## Repository Structure

```
C:\Major-Project\
├── llm/                            # Fine-Tuned LLM Module
│   ├── model/                      # LoRA adapter weights & tokenizer
│   │   ├── adapter_config.json     # LoRA rank=8, alpha=16 configuration
│   │   ├── adapter_model.safetensors # Fine-tuned adapter delta weights
│   │   ├── tokenizer.json          # Tokenizer vocabulary
│   │   └── tokenizer_config.json   # Tokenizer parameters
│   ├── base.py                     # Provider-independent BaseLLM abstract class
│   ├── qwen_client.py              # Compatibility entry point for CUDA PEFT Qwen
│   ├── qwen_peft.py                # Lazy CUDA-only Transformers/PEFT provider
│   ├── provider_factory.py         # Lazy review/fix provider selection
│   └── groq_client.py              # Cloud API fallback client
├── rag/                            # Retrieval-Augmented Generation Module (v2)
│   ├── adapters/                   # Data source adapters (Microsoft CodeReviewer, Security, Style)
│   ├── data/
│   │   ├── chroma_db_v2/           # Persisted ChromaDB v2 vector store (<50 MB)
│   │   ├── raw/                    # Baseline knowledge sources (CWE, OWASP, PEP8, Bandit, etc.)
│   │   └── processed/              # Canonical chunks and build reports
│   ├── augment.py                  # Deterministic prompt augmentation builder (context formatting)
│   ├── retrieve.py                 # Public retrieve_context(code: str) -> list[str] interface
│   ├── config.py                   # Vector store configuration & token limits
│   ├── ingest.py                   # Canonical ChromaDB v2 ingestion pipeline
│   ├── demo.py                     # Standalone RAG v2 retrieval demo across sample queries
│   └── evaluate.py                 # RAG retrieval quality evaluation benchmark
├── mcp_server/                     # MCP & Integration Module
│   ├── orchestrator.py             # Single pipeline orchestrator & Easy/Hard classifier
│   ├── server.py                   # FastMCP stdio server (review_code, review_file, review_diff)
│   └── notifier.py                 # Windows desktop toast notification alert engine
├── demo_midsem.py                  # Interactive CLI presentation demonstration
├── test_github_pr.py               # Live GitHub PR review runner (API integration)
├── test_pipeline.py                # Standalone end-to-end integration test (4 scenarios)
├── evaluate_llm.py                 # Quantitative benchmark scoring script
├── calculate_nlp_scores.py         # ROUGE-L, ROUGE-1, ROUGE-2, and BLEU-4 calculator
├── setup_demo_prs.py               # Automation script to initialize demo repositories
└── requirements.txt                # Python project dependencies
```

---

## Installation & Setup

### Current FastAPI and React application

Start the backend in one terminal from the repository root:

```sh
./.venv/bin/python -m uvicorn mcp_server.http_api:app --host 127.0.0.1 --port 8000 --workers 1
```

Start the frontend in another terminal:

```sh
cd frontend && VITE_API_BASE_URL=http://127.0.0.1:8000 npm run dev -- --host 127.0.0.1
```

The backend health route is `http://127.0.0.1:8000/api/health`. Startup is
provider-lazy and does not load Qwen weights or call Groq. Reviews using Groq
require an administrator-approved source-sharing consent and a server-side
`GROQ_API_KEY`. See [local deployment configuration](deploy/README.md) for the
single-worker Compose topology, read-only RAG mounts, state persistence, and
HTTPS-edge requirements. The legacy standalone commands below describe the
original project demonstration and are not the startup path for the current
React/FastAPI application.

For the current provider modes and safe CUDA provisioning procedure, see
[Plan H CUDA deployment and validation](docs/PLAN_H_CUDA_DEPLOYMENT.md).

### Prerequisites
- Python 3.10+ (tested on Python 3.12)
- NVIDIA GPU with 4 GB+ VRAM (CUDA 12.4 supported) or CPU fallback
- Git configured on Windows

### 1. Clone & Install Dependencies
```powershell
git clone https://github.com/ShreyasBasaragi/AI-Code-Reviewer.git
cd AI-Code-Reviewer
pip install -r requirements.txt
```

### 2. Populate RAG Vector Database (v2)
```bash
# 1. Fetch raw knowledge sources (CWE, OWASP, PEP 8, Google Style, Bandit)
python scripts/fetch_reference_sources.py

# 2. Fetch and prepare Microsoft CodeReviewer training split
python scripts/fetch_microsoft_codereviewer.py

# 3. Build canonical ChromaDB v2 collection (6,100 chunks, <50 MB target)
python -m rag.ingest
```

### 3. Verify RAG v2 Retrieval & Run Tests
```bash
# Interactive demo across 10 code patterns
python -m rag.demo

# Run RAG retrieval benchmark (MRR, P@4, latency)
python -m rag.evaluate

# Run comprehensive test suite
PYTHONPATH=. pytest -v tests/test_rag_v2.py rag/tests/
```

---

## How to Run & Demonstrate

### 1. Live GitHub Pull Request Review (Evaluation Demo)
Executes against a real pull request, retrieves context, performs GPU inference, and posts the critique directly onto GitHub:

```powershell
python test_github_pr.py --owner 4EdmunPeyton21 --repo critique-demo-midsem --pr 1 --yes
```

> **Live PR Demonstration:** [4EdmunPeyton21/critique-demo-midsem PR #1](https://github.com/4EdmunPeyton21/critique-demo-midsem/pull/1)

### 2. Standalone Pipeline Test (Offline / No GitHub Required)
Tests 4 bug patterns through RAG, Qwen LoRA inference, and Easy/Hard classification:

```powershell
python test_pipeline.py
```

### 3. Interactive CLI Presentation Mode
```powershell
python demo_midsem.py
```
Provides an interactive menu (`1`-`4`) demonstrating SQL Injection, Mutable Defaults, and Clean Code validation.

### 4. Run Quantitative Metrics Evaluation
```powershell
# Compute Accuracy, Precision, Recall, F1, and Latency
python evaluate_llm.py

# Compute ROUGE-L, ROUGE-1, ROUGE-2, and BLEU-4 scores
python calculate_nlp_scores.py
```

### 5. Run FastMCP Server for IDEs (Cursor / Claude Desktop)
```powershell
python -m mcp_server.server
```

Configure your IDE MCP settings:
```json
{
  "mcpServers": {
    "critique": {
      "command": "python",
      "args": ["-m", "mcp_server.server"],
      "cwd": "C:\\Major-Project"
    }
  }
}
```

### 6. Run Autocommit Routing & HMAC Attestation Test Suite
```powershell
pytest tests/test_routing.py tests/test_hmac_attest.py -v
```

---

## Easy/Hard PR Routing & Autocommit Gates

The routing pipeline classifies every reviewed hunk and routes it through one of two paths:

### Routing Overview

| Label | Path |
|-------|------|
| **HARD** | Post a PR review comment containing the model's explanation **and** a ```` ```suggestion ```` block.  A human decides whether to apply the fix.  Nothing is committed. |
| **EASY** | Run all 6 autocommit gates in order.  If every gate passes the patch is auto-committed to the PR branch through a staging candidate branch.  If **any** gate fails the finding is **downgraded** to the HARD path (suggestion comment) and the reason is logged. |

> **Model-generated fixes are only committed when the linter and the test suite both accept them.**

### Classification

The Groq API classifies each hunk using a plain-text prompt (`temperature=0`, `max_tokens=5`).  The response must be **exactly** the word `easy` (after strip + lower-case) to be treated as easy.  Any other response — including `"Easy."`, garbage text, or an empty string — is treated as `hard`.  API failures also default to `hard`.

### Autocommit Gates (all must pass, in order)

| Gate | Name | Rule |
|------|------|------|
| **G1** | Blast radius | The proposed change touches **at most 3 changed lines** in the hunk and only the single file in the hunk. |
| **G2** | Protected paths | Reject any path under `.github/`, `auth/`, `infra/`, or any `migrations/` directory. |
| **G3** | Linter agreement | Run the appropriate linter on the original file and the patched file.  The patch must **remove at least one lint diagnostic** that was present before and must **not add any new lint diagnostic**.  Language dispatch: `.py` → `ruff`; `.js/.jsx/.ts/.tsx` → `eslint` (via `npx`); `.go` → `go vet`; all other extensions → conservative reject (downgraded to suggestion).  There is no confidence score; the linter is the sole arbiter. |
| **G4** | Staging | Create a branch `candidate-<pr-number>-<short-hash>`, commit the patch there, and push.  **Never commit to the developer's PR branch** at this stage. |
| **G5** | CI | Trigger the `GITHUB_CANDIDATE_WORKFLOW_NAME` workflow on the candidate branch.  Require syntax check (`ast.parse`), lint, and the existing test suite to pass.  A timeout counts as failure. |
| **G6** | Atomic push | Confirm the PR branch HEAD SHA still matches the SHA the review started from.  Then fast-forward the PR branch to the candidate commit using a **non-force push**.  If the SHA changed, abort. |

The candidate branch is **always deleted** in a `finally` block after success or failure.

### Required Environment Variables

| Variable | Purpose |
|----------|---------|
| `GROQ_API_KEY` | Groq API key (classification only — never hardcoded) |
| `GITHUB_TOKEN` | GitHub PAT with `repo` write scope (commits, branch ops, review comments) |
| `GITHUB_CANDIDATE_WORKFLOW_NAME` | Filename of the GitHub Actions workflow to trigger for candidate CI (e.g. `candidate-verification.yml`) |
| `CRITIQUE_HMAC_SECRET` | 32+ char secret for HMAC-SHA256 patch attestation — embedded in G4 commit message, verified before G6 fast-forward |
| `CRITIQUE_HMAC_REQUIRED` | Set `1` to block G6 if HMAC is missing/mismatched; default `0` = soft warning only |

### What Was Not Implemented

- **Non-Python file linting for all ecosystems** — G3 now supports Python (`ruff`), JavaScript/TypeScript (`eslint` via `npx`), and Go (`go vet`).  Other languages (Java, Rust, C/C++, C#, Swift, Ruby) are conservatively rejected (downgraded to suggestion) until a linter is wired in.
- **Multi-file hunk commits** — G1 intentionally rejects patches spanning more than one file; a git hunk is by definition per-file and auto-committing across files would exceed the blast-radius safety contract.

---

## Project Status & Roadmap

| Milestone | Target | Status | Deliverables |
|---|---|:---:|---|
| **Midsem Milestone** | **Proof of Concept (PoC)** | **100% COMPLETE** | • Working RAG Vector DB in ChromaDB<br>• Pilot LoRA Qwen 2.5 Coder 3B on local GPU<br>• End-to-end Orchestrator with Easy/Hard classification<br>• Real GitHub PR automated review posting<br>• Windows native desktop toast notifications |
| **Endsem Milestone** | **Production Ready** | *In Progress (~65% Overall)* | • Full-scale training on multi-thousand Microsoft CodeReviewer dataset<br>• Target F1 > 0.85 and ROUGE-L > 35%<br>• 24/7 Cloud webhook deployment (Docker / FastAPI)<br>• Multi-language support (JavaScript, TypeScript, Go, Java)<br>• Web analytics dashboard for review metrics |

---

## Contributors
- **Shreyas Basaragi** — [GitHub](https://github.com/ShreyasBasaragi)
- **Atharv Dalvi** — [GitHub](https://github.com/4EdmunPeyton21)
