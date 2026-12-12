"""Administrator actions for repository knowledge and revision-pinned review jobs."""
import hashlib
import sqlite3
import time
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from mcp_server import knowledge
from mcp_server.credential_store import CredentialStoreError
from mcp_server.github_policy import load_repository_action_config
from mcp_server.github_pr import GitHubRESTClient, PRLimits, PullRequestRef
from mcp_server.github_webhook import PullRequestDelivery, WebhookError


class Revision(BaseModel):
    head: str = Field(pattern=r"^[a-f0-9]{40}$")
    base: str = Field(pattern=r"^[a-f0-9]{40}$")


def workspace_router(credentials, processor, validate):
    router = APIRouter(prefix="/api/admin/github/repositories/{owner}/{repository}")

    def client(owner, repository):
        validate(owner, repository)
        try:
            token = credentials.get("github_token")
        except CredentialStoreError as exc:
            raise HTTPException(503, "github_credential_store_unavailable") from exc
        if not token:
            raise HTTPException(409, "github_token_not_configured")
        return GitHubRESTClient(token=token)

    @router.get("/branches")
    def branches(owner: str, repository: str, page: int = Query(1, ge=1)):
        github = client(owner, repository)
        rows, headers = github._get(f"/repos/{owner}/{repository}/branches",
                                    {"per_page": "100", "page": str(page)})
        if not isinstance(rows, list):
            raise HTTPException(502, "github_invalid_response")
        return {"branches": [r["name"] for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str)],
                "more": 'rel="next"' in headers.get("Link", "")}

    @router.get("/pulls/{number}/preview")
    def preview(owner: str, repository: str, number: int):
        github = client(owner, repository)
        ref = PullRequestRef(owner, repository, number)
        pull = github.get_pull(ref)
        limits = PRLimits.from_environment()
        files, truncated, _, error = github.get_files(ref, max_files=limits.max_files, max_pages=limits.max_pages)
        current = github.get_pull(ref)
        if any(current[key]["sha"] != pull[key]["sha"] for key in ("base", "head")):
            raise HTTPException(409, "stale_pr_revision")
        return {"head": pull["head"]["sha"], "base": pull["base"]["sha"], "title": pull["title"],
                    "state": pull["state"], "draft": bool(pull.get("draft")), "truncated": bool(truncated or error),
                    "files": [{k: item.get(k) for k in ("filename", "status", "additions", "deletions")}
                           for item in files]}

    @router.post("/pulls/{number}/run", status_code=202)
    def run(owner: str, repository: str, number: int, revision: Revision):
        github = client(owner, repository)
        identity = f"{owner}/{repository}".casefold()
        policy = load_repository_action_config().get(identity)
        if not policy or not policy.publish_review_comments:
            raise HTTPException(409, "publication_disabled")
        pull = github.get_pull(PullRequestRef(owner, repository, number))
        head = pull["head"]
        if head["sha"] != revision.head or pull["base"]["sha"] != revision.base:
            raise HTTPException(409, "stale_pr_revision")
        if (pull["state"] != "open" or pull.get("draft") or
                (head.get("repo") or {}).get("full_name", "").casefold() != identity):
            raise HTTPException(409, "requires_open_same_repository_pr")
        key = f"{identity}#{number}:{revision.base}:{revision.head}"
        delivery_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "critique:manual:" + key))
        job = PullRequestDelivery(delivery_id, hashlib.sha256(key.encode()).hexdigest(),
                                  "manual", "review_and_fix", *identity.split("/"), number,
                                  revision.base, revision.head, False, time.time())
        try:
            processor.start()
            disposition, row = processor.accept(job)
        except WebhookError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc
        return {"id": delivery_id, "status": row["status"], "duplicate": disposition == "duplicate"}

    @router.get("/documents")
    def documents(owner: str, repository: str):
        return knowledge.documents(validate(owner, repository))

    @router.get("/documents/{evidence_id}")
    def document_section(owner: str, repository: str, evidence_id: str):
        section = knowledge.section(validate(owner, repository), evidence_id)
        if section is None:
            raise HTTPException(404, "reference_unavailable")
        return section

    @router.put("/documents")
    async def upload(owner: str, repository: str, name: str, request: Request):
        from starlette.concurrency import run_in_threadpool
        repo = validate(owner, repository)
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > knowledge.MAX_UPLOAD:
                raise HTTPException(413, "document_too_large")
            data.extend(part)
        try:
            await run_in_threadpool(knowledge.ingest, repo, name, bytes(data))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "duplicate_document") from exc
        except ImportError as exc:
            raise HTTPException(503, "pdf_reader_unavailable") from exc
        except Exception as exc:
            raise HTTPException(422, "unreadable_document") from exc
        return knowledge.documents(repo)

    @router.delete("/documents/{digest}")
    def remove(owner: str, repository: str, digest: str):
        repo = validate(owner, repository)
        knowledge.remove(repo, digest)
        return knowledge.documents(repo)

    return router
