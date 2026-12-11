# Archived: retired from the per-hunk review workflow.
"""
One-shot archiving script.
Moves listed files to archive/<original-path>, prepending a first-line comment.
Never deletes. Creates parent dirs automatically.
Run from repo root: python scripts/_archive_helper.py
"""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).parent.parent  # c:\Major-Project
ARCHIVE = ROOT / "archive"

# (source_relative_path, reason)
TO_ARCHIVE = [
    # ── old autonomous pipeline ──────────────────────────────────────────────
    ("mcp_server/autonomous_fixes.py",
     "Archived: old J2/J3 AutonomousFixExecutor pipeline, superseded by routing.py G1-G6 gates"),
    ("mcp_server/autonomous_preflight.py",
     "Archived: old autonomous commit preflight, not on routing.py live path"),
    ("mcp_server/confidence.py",
     "Archived: Brier/ECE calibration, not called by routing.py; signed-manifest dependency removed"),
    ("mcp_server/behavioral_verification.py",
     "Archived: remote gVisor sandbox broker, never deployed; routing.py uses G5 CI result instead"),
    ("mcp_server/github_actions.py",
     "Archived: old GitHub action adapter (66 KB), superseded by routing.py post_suggestion_comment"),
    ("mcp_server/github_action_coordinator.py",
     "Archived: old coordinator routing findings to comment/fix paths, not on routing.py live path"),
    ("mcp_server/notifier.py",
     "Archived: Windows toast notifications, not on routing.py live path"),
    ("mcp_server/repository_context.py",
     "Archived: PR repo guidance fetching, not on routing.py live path"),

    # ── tests for archived modules ───────────────────────────────────────────
    ("tests/test_autonomous_commit.py",
     "Archived: tests old AutonomousFixExecutor + github_actions + confidence + behavioral_verification"),
    ("tests/test_autonomous_preflight.py",
     "Archived: tests autonomous_preflight (archived)"),
    ("tests/test_confidence_prototype.py",
     "Archived: tests confidence.py calibration (archived)"),
    ("tests/test_behavioral_executor_service.py",
     "Archived: tests gVisor sandbox service (behavioral_executor archived)"),
    ("tests/test_github_behavioral_attestation.py",
     "Archived: tests behavioral attestation workflow (behavioral_verification archived)"),
    ("tests/test_j3_verification.py",
     "Archived: tests old J3 pipeline (confidence + behavioral + github_actions all archived)"),
    ("tests/test_github_actions.py",
     "Archived: tests github_actions.py adapter (archived)"),
    ("tests/test_repository_context.py",
     "Archived: tests repository_context.py (archived)"),

    # ── RAG (user confirmed: out of scope) ───────────────────────────────────
    ("rag/augment.py",
     "Archived: RAG context augmentation; RAG confirmed out of target workflow scope"),
    ("rag/build_v3.py",
     "Archived: RAG v3 build tooling; RAG v3 out of target workflow scope"),
    ("rag/prepare_v3.py",
     "Archived: RAG v3 data preparation; RAG v3 out of target workflow scope"),
    ("rag/retrieve_v3.py",
     "Archived: RAG v3 retrieval; RAG v3 out of target workflow scope"),
    ("rag/ingest.py",
     "Archived: RAG corpus ingestion; RAG confirmed out of target workflow scope"),
    ("rag/ingest_github.py",
     "Archived: RAG GitHub corpus ingestion; RAG confirmed out of target workflow scope"),
    ("rag/evaluate.py",
     "Archived: RAG retrieval evaluation script; RAG out of target workflow scope"),
    ("rag/demo.py",
     "Archived: RAG demo script; RAG out of target workflow scope"),
    ("rag/config.py",
     "Archived: RAG configuration; RAG out of target workflow scope"),
    ("rag/v3/__init__.py",
     "Archived: RAG v3 package init; RAG v3 out of target workflow scope"),
    ("rag/v3/build.py",
     "Archived: RAG v3 build; RAG v3 out of target workflow scope"),
    ("rag/v3/chunking.py",
     "Archived: RAG v3 chunking; RAG v3 out of target workflow scope"),
    ("rag/v3/language.py",
     "Archived: RAG v3 language detection; RAG v3 out of target workflow scope"),
    ("rag/v3/prepare.py",
     "Archived: RAG v3 prepare; RAG v3 out of target workflow scope"),
    ("rag/v3/schema.py",
     "Archived: RAG v3 schema; RAG v3 out of target workflow scope"),
    ("rag/v3/sources.py",
     "Archived: RAG v3 sources; RAG v3 out of target workflow scope"),
    ("rag/adapters/__init__.py",
     "Archived: RAG adapters package; RAG out of target workflow scope"),
    ("rag/adapters/base.py",
     "Archived: RAG adapter base class; RAG out of target workflow scope"),
    ("rag/adapters/github_api.py",
     "Archived: RAG GitHub API adapter; RAG out of target workflow scope"),
    ("rag/adapters/github_codereview.py",
     "Archived: RAG GitHub code review adapter; RAG out of target workflow scope"),
    ("rag/adapters/microsoft_codereviewer.py",
     "Archived: RAG Microsoft code reviewer adapter; RAG out of target workflow scope"),
    ("rag/adapters/reference_rules.py",
     "Archived: RAG reference rules adapter; RAG out of target workflow scope"),
    ("rag/github/__init__.py",
     "Archived: RAG GitHub client package; RAG out of target workflow scope"),
    ("rag/github/client.py",
     "Archived: RAG GitHub corpus client; RAG out of target workflow scope"),
    ("rag/retrieve.py",
     "Archived: RAG v2 ChromaDB retrieval; RAG confirmed out of target workflow scope"),

    # ── RAG tests ────────────────────────────────────────────────────────────
    ("tests/test_rag_v2.py",
     "Archived: tests RAG v2 retrieval (archived)"),
    ("tests/test_rag_retrieval_v3.py",
     "Archived: tests RAG v3 retrieval (archived)"),
    ("tests/test_rag_v3_build.py",
     "Archived: tests RAG v3 build pipeline (archived)"),
    ("tests/test_rag_v3_preparation.py",
     "Archived: tests RAG v3 data preparation (archived)"),
    ("tests/test_chroma_snapshot.py",
     "Archived: tests ChromaDB snapshot integrity (RAG out of scope)"),
    ("rag/tests/test_augmentation.py",
     "Archived: tests rag/augment.py (archived)"),
    ("rag/tests/test_github_api.py",
     "Archived: tests RAG GitHub API adapter (archived)"),
    ("rag/tests/test_retrieval.py",
     "Archived: tests RAG v2 retrieval (archived)"),

    # ── dataset_pipeline (user confirmed: adapter already trained) ───────────
    ("dataset_pipeline/src/dataset_pipeline/__init__.py",
     "Archived: training data pipeline; LoRA adapter already trained, pipeline no longer needed at runtime"),
    ("dataset_pipeline/src/dataset_pipeline/adapters/__init__.py",
     "Archived: training data pipeline adapters; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/adapters/devign.py",
     "Archived: Devign dataset adapter; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/adapters/microsoft.py",
     "Archived: Microsoft dataset adapter; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/cli.py",
     "Archived: training pipeline CLI; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/deduplication.py",
     "Archived: training data deduplication; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/disk_selection.py",
     "Archived: training data disk selection; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/exporting.py",
     "Archived: training data export; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/manifest.py",
     "Archived: training data manifest; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/models.py",
     "Archived: training data models; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/normalization.py",
     "Archived: training data normalization; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/scale_validation.py",
     "Archived: training data scale validation; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/selection.py",
     "Archived: training data selection; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/splitting.py",
     "Archived: training data splitting; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/training_serialization.py",
     "Archived: training serialization; LoRA adapter already trained"),
    ("dataset_pipeline/src/dataset_pipeline/validation.py",
     "Archived: training data validation; LoRA adapter already trained"),
    ("dataset_pipeline/tests/test_adapters.py",
     "Archived: tests training pipeline adapters (pipeline archived)"),
    ("dataset_pipeline/tests/test_disk_selection.py",
     "Archived: tests disk selection (pipeline archived)"),
    ("dataset_pipeline/tests/test_missing_sources.py",
     "Archived: tests missing sources (pipeline archived)"),
    ("dataset_pipeline/tests/test_reproducibility.py",
     "Archived: tests reproducibility (pipeline archived)"),
    ("dataset_pipeline/tests/test_selection.py",
     "Archived: tests selection (pipeline archived)"),
    ("dataset_pipeline/tests/test_source_manifest.py",
     "Archived: tests source manifest (pipeline archived)"),
    ("dataset_pipeline/tests/test_validation.py",
     "Archived: tests validation (pipeline archived)"),

    # ── evaluation scripts ───────────────────────────────────────────────────
    ("evaluation/runner.py",
     "Archived: evaluation experiment runner (55 KB), not on routing.py live path"),
    ("evaluation/rate_limit.py",
     "Archived: evaluation rate limiter, used only by runner.py (archived)"),
    ("evaluation/quality.py",
     "Archived: evaluation quality metrics, used only by runner.py (archived)"),
    ("evaluation/metrics.py",
     "Archived: evaluation metrics, used only by runner.py (archived)"),
    ("evaluation/security_corpus.py",
     "Archived: security evaluation corpus, used only by runner.py (archived)"),
    ("tests/test_evaluation.py",
     "Archived: tests evaluation runner (archived)"),
    ("tests/test_evaluation_checkpointing.py",
     "Archived: tests evaluation checkpointing (runner archived)"),
    ("tests/test_evaluation_observability.py",
     "Archived: tests evaluation observability (runner archived)"),
    ("tests/test_phase_e3_4_analysis.py",
     "Archived: tests phase E3/4 analysis (evaluation scripts archived)"),
    ("tests/test_phase_e3_4_run2.py",
     "Archived: tests phase E3/4 run 2 (evaluation scripts archived)"),
    ("tests/test_rate_limit.py",
     "Archived: tests rate_limit.py (archived)"),

    # ── evaluation phase scripts ─────────────────────────────────────────────
    # (glob these in code below)

    # ── docs: sprint/plan logs ───────────────────────────────────────────────
    ("docs/FINAL_SPRINT_BASELINE.md",
     "Archived: sprint baseline log, historical record only"),
    ("docs/FINAL_SPRINT_RELEASE_REPORT.md",
     "Archived: sprint release report, historical record only"),
    ("docs/FINAL_SPRINT_TASK2_RESULTS.md",
     "Archived: sprint task result log, historical record only"),
    ("docs/FINAL_SPRINT_TASK3_RESULTS.md",
     "Archived: sprint task result log, historical record only"),
    ("docs/FINAL_SPRINT_TASK4_RESULTS.md",
     "Archived: sprint task result log, historical record only"),
    ("docs/FINAL_SPRINT_TASK5_RESULTS.md",
     "Archived: sprint task result log, historical record only"),
    ("docs/FINAL_SPRINT_TASK6_RESULTS.md",
     "Archived: sprint task result log, historical record only"),
    ("docs/FINAL_SPRINT_TASK7_RESULTS.md",
     "Archived: sprint task result log, historical record only"),
    ("docs/PLAN_H_CUDA_DEPLOYMENT.md",
     "Archived: old CUDA deployment plan, superseded"),
    ("docs/PLAN_J_FINAL_COMPLETION_AUDIT.md",
     "Archived: old completion audit plan, superseded"),
    ("docs/PLAN_J1_GITHUB_WEBHOOK.md",
     "Archived: old webhook plan, superseded by routing.py implementation"),
    ("docs/PLAN_J2_AUTONOMOUS_ACTIONS.md",
     "Archived: old autonomous actions plan, superseded by routing.py G1-G6 gates"),
    ("docs/PLAN_J3_SECURITY_VERIFICATION.md",
     "Archived: old security verification plan, superseded"),
    ("docs/FF180_REQUIREMENTS_AUDIT.md",
     "Archived: requirements audit, historical record only"),
    ("docs/GITHUB_COMMENT_DENIAL_DIAGNOSIS.md",
     "Archived: diagnosis log, historical record only"),
    ("docs/AUTONOMOUS_COMMIT_IMPLEMENTATION_RESULTS.md",
     "Archived: implementation results log, historical record only"),
    ("docs/AUTONOMOUS_COMMIT_READINESS.md",
     "Archived: readiness log, historical record only"),

    # ── deploy: behavioral_executor ──────────────────────────────────────────
    ("deploy/behavioral_executor/__init__.py",
     "Archived: gVisor sandbox service, never deployed; behavioral_verification.py archived"),
    ("deploy/behavioral_executor/bundle_identity.py",
     "Archived: gVisor bundle identity helper, never deployed"),
    ("deploy/behavioral_executor/make_request.py",
     "Archived: gVisor request maker, never deployed"),
    ("deploy/behavioral_executor/pytest_launcher.py",
     "Archived: gVisor pytest launcher, never deployed"),
    ("deploy/behavioral_executor/runner.py",
     "Archived: gVisor runner, never deployed"),
    ("deploy/behavioral_executor/service.py",
     "Archived: gVisor service, never deployed"),
    ("deploy/behavioral_executor/sign_attestation.py",
     "Archived: gVisor attestation signer, never deployed"),

    # ── GitHub Actions workflow ───────────────────────────────────────────────
    (".github/workflows/behavioral-attestation.yml",
     "Archived: behavioral attestation CI workflow; behavioral_executor archived"),

    # ── root scripts: archive ────────────────────────────────────────────────
    ("scripts/patch_windows_compat.py",
     "Archived: Windows compat patcher; caused IndentationError corruption in admin_auth.py and github_policy.py"),
    ("scripts/run_rag_ablation.py",
     "Archived: RAG ablation experiment script; RAG out of scope"),
    ("scripts/generate_report_pdf.py",
     "Archived: PDF report generator, not on live path"),
    ("scripts/fetch_eval_examples.py",
     "Archived: evaluation example fetcher, evaluation scripts archived"),
    ("scripts/fetch_microsoft_codereviewer.py",
     "Archived: Microsoft code reviewer data fetcher, dataset_pipeline archived"),
    ("scripts/fetch_reference_sources.py",
     "Archived: reference source fetcher, RAG out of scope"),
    ("scripts/select_heldout_examples.py",
     "Archived: held-out example selector, evaluation archived"),
    ("scripts/autonomous_commit_preflight.py",
     "Archived: duplicate of autonomous_preflight.py module (archived)"),

    # ── root: misc ───────────────────────────────────────────────────────────
    ("calculate_nlp_scores.py",
     "Archived: NLP scoring script, not on live path"),
    ("evaluate_llm.py",
     "Archived: LLM evaluation script, not on live path"),
    ("demo_midsem.py",
     "Archived: midsem demo using old orchestrator RAG path, not on live path"),
    ("setup_demo_prs.py",
     "Archived: demo PR setup script, not on live path"),
    ("test_connection.py",
     "Archived: root-level connection test, not wired into test suite"),
    ("test_github_pr.py",
     "Archived: root-level GitHub PR test, duplicate of tests/test_github_pr.py"),
    ("test_mcp_notify.py",
     "Archived: root-level MCP notify test, notifier.py archived"),
    ("test_pipeline.py",
     "Archived: root-level pipeline test, old orchestrator path"),
    ("benchmark_scores.json",
     "Archived: benchmark result data file, evaluation archived"),
    ("nlp_generation_metrics.json",
     "Archived: NLP generation metrics data file, evaluation archived"),
]


def comment_line(path: Path, reason: str) -> str:
    """Return an appropriate first-line comment for the file type."""
    ext = path.suffix.lower()
    if ext in {".py"}:
        return f"# {reason}\n"
    elif ext in {".yml", ".yaml"}:
        return f"# {reason}\n"
    elif ext in {".md"}:
        return f"<!-- {reason} -->\n"
    elif ext in {".json"}:
        return f"// {reason}\n"
    else:
        return f"# {reason}\n"


archived = []
skipped = []

for rel, reason in TO_ARCHIVE:
    src = ROOT / rel
    dst = ARCHIVE / rel

    if not src.exists():
        skipped.append(f"SKIP (not found): {rel}")
        continue

    dst.parent.mkdir(parents=True, exist_ok=True)

    # Read original content
    try:
        content = src.read_bytes()
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            text = None
    except Exception as e:
        skipped.append(f"SKIP (read error: {e}): {rel}")
        continue

    # Write to archive with prepended comment
    try:
        with open(dst, "wb") as f:
            if text is not None:
                comment = comment_line(src, reason)
                f.write(comment.encode("utf-8"))
                f.write(text.encode("utf-8"))
            else:
                f.write(content)  # binary — no comment prepend
    except Exception as e:
        skipped.append(f"SKIP (write error: {e}): {rel}")
        continue

    archived.append(rel)
    print(f"ARCHIVED: {rel}")

# Also archive evaluation phase scripts by glob
for p in sorted((ROOT / "evaluation").glob("phase_e3_4_*.py")):
    rel = str(p.relative_to(ROOT)).replace("\\", "/")
    dst = ARCHIVE / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    reason = "Archived: closed phase E3/4 experiment script, evaluation archived"
    content = p.read_text(encoding="utf-8")
    with open(dst, "w", encoding="utf-8") as f:
        f.write(f"# {reason}\n")
        f.write(content)
    archived.append(rel)
    print(f"ARCHIVED: {rel}")

print(f"\n✓ Archived {len(archived)} files")
if skipped:
    print(f"  Skipped {len(skipped)}:")
    for s in skipped:
        print(f"    {s}")
