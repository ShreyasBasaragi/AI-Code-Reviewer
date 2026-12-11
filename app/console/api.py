"""Same-origin local console. The legacy admin API is a separate application."""

import hashlib
import hmac
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, SecretStr
from starlette.concurrency import run_in_threadpool

from mcp_server import console_log, knowledge
from mcp_server.console_api import console_router
from mcp_server.github_policy import load_repository_action_config
from mcp_server.github_pr import GitHubPRException, GitHubRESTClient, PullRequestRef

from .jobs import Runs, Worker, cipher

ROOT = Path(__file__).resolve().parents[2]


class Credential(BaseModel):
    value: SecretStr


class Options(BaseModel):
    rag: bool
    auto: bool
    sharing: bool


class Revision(BaseModel):
    head: str
    base: str


def identity(owner, name):
    if any(
        not re.fullmatch(r"[\w.-]{1,100}", part, re.ASCII) or part in (".", "..")
        for part in (owner, name)
    ):
        raise HTTPException(422, "Invalid repository.")
    return f"{owner}/{name}".lower()


def create_app(path=None, *, start_worker=True):
    store = Runs(path or Path.home() / ".critique" / "console.sqlite3")
    worker = Worker(store)
    signing_key = secrets.token_bytes(32)

    # Comma-separated exact hostnames, without scheme or path. Keep localhost
    # as the default for local development; set the Render hostname in the
    # service environment when deploying.
    allowed_hosts = {
        item.strip().lower()
        for item in os.getenv(
            "CODEMENTOR_ALLOWED_HOSTS", "localhost,127.0.0.1"
        ).split(",")
        if item.strip()
    }
    public_origin = os.getenv("CODEMENTOR_PUBLIC_ORIGIN", "").rstrip("/")

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            worker.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store

    @app.middleware("http")
    async def protect(request, call_next):
        host = request.headers.get("host", "").lower()
        session = request.cookies.get("critique_session", "")
        csrf = hmac.new(signing_key, session.encode(), hashlib.sha256).hexdigest()
        origin = request.headers.get("origin", "").rstrip("/")

        # Reject duplicate Host headers and accept only explicitly configured
        # hosts (or loopback hosts for local development).
        local_host = bool(
            re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d{1,5})?", host)
        )
        host_valid = (
            len(request.headers.getlist("host")) == 1
            and (host in allowed_hosts or local_host)
        )

        # Render terminates HTTPS before forwarding requests to this process,
        # so compare the browser Origin to the configured public HTTPS origin
        # rather than request.url.scheme. Local development remains supported.
        local_origin = bool(
            re.fullmatch(
                r"https?://(localhost|127\.0\.0\.1)(:\d{1,5})?", origin
            )
        )
        origin_valid = (
            not origin or origin == public_origin or local_origin
        )

        valid = host_valid and origin_valid
        if request.method not in ("GET", "HEAD"):
            # Browser state-changing requests must carry both a valid Origin
            # and the CSRF token issued by /api/session.
            valid = (
                valid
                and bool(origin)
                and bool(session)
                and hmac.compare_digest(
                    csrf.encode(), request.headers.get("x-csrf-token", "").encode()
                )
            )
            print(
    "REQUEST DEBUG:",
    "host=", repr(host),
    "allowed_hosts=", repr(sorted(allowed_hosts)),
    "host_valid=", host_valid,
    "origin=", repr(origin),
    "public_origin=", repr(public_origin),
    "origin_valid=", origin_valid,
)

        if not valid:
            response = JSONResponse(
                {"detail": "Request rejected. Reload CodeMentor."}, 403
            )
        else:
            try:
                response = await call_next(request)
            except Exception:  # noqa: BLE001 - keep untrusted parser and transport errors private
                response = JSONResponse(
                    {"detail": "Request failed. Check local configuration."}, 500
                )
        response.headers.update(
            {
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "Cross-Origin-Resource-Policy": "same-origin",
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": "Invalid request. Check the supplied fields."}, 422
        )

    @app.exception_handler(GitHubPRException)
    async def github_error(request, exc):
        return JSONResponse(
            {
                "detail": "Token invalid, reconnect"
                if exc.status_code == 401
                else exc.message
            },
            exc.status_code,
        )

    @app.get("/api/health")
    def health():
        return {"status": "ready"}

    @app.get("/api/session")
    def session(request: Request, response: Response):
        sid = request.cookies.get("critique_session") or secrets.token_hex(32)
        response.set_cookie(
            "critique_session",
            sid,
            httponly=True,
            secure=bool(public_origin.startswith("https://")),
            samesite="strict",
        )
        rows = store.rows("SELECT account FROM connection")
        return {
            "csrf": hmac.new(signing_key, sid.encode(), hashlib.sha256).hexdigest(),
            "account": json.loads(rows[0]["account"]) if rows else None,
            "groq": bool(os.getenv("GROQ_API_KEY")),
            "sharing": os.getenv("AI_CODE_REVIEWER_SOURCE_SHARING_CONSENT", "").lower()
            == "true",
            "commits": all(
                os.getenv(k, "").lower() in ("1", "true")
                for k in (
                    "GITHUB_CANDIDATE_STAGING_ENABLED",
                    "GITHUB_AUTONOMOUS_COMMIT_ENABLED",
                )
            ),
        }

    @app.put("/api/connection")
    def connect(body: Credential):
        cipher()
        token = body.value.get_secret_value().strip()
        if not re.fullmatch(r"[!-~]{8,4096}", token):
            raise HTTPException(422, "Enter a valid GitHub token.")
        user = GitHubRESTClient(token=token).get_authenticated_user()
        account = console_log.redact(
            {
                "login": user["login"],
                "scopes": user.get("scopes", ""),
                "permissions": user.get("accepted_permissions", ""),
            },
            token,
        )
        account["suffix"] = token[-4:]
        store.connect(token, account)
        return account

    @app.delete("/api/connection")
    def disconnect():
        store.connect()

    @app.get("/api/repos")
    def repos():
        token = store.token()
        return console_log.redact(
            GitHubRESTClient(token=token).list_accessible_repositories(), token
        )

    route = "/api/repos/{owner}/{name}"

    @app.get(route)
    def repository(owner: str, name: str):
        repo = identity(owner, name)
        prefs = store.rows("SELECT * FROM preferences WHERE repo=?", repo)
        policy = load_repository_action_config().get(repo)
        return {
            "options": prefs[0]
            if prefs
            else {"rag": False, "auto": False, "sharing": False},
            "branches": policy.permitted_branches if policy else [],
            "documents": knowledge.documents(repo),
        }

    @app.put(route + "/options")
    def options(owner: str, name: str, body: Options):
        repo = identity(owner, name)
        with store._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT auto, sharing FROM preferences WHERE repo=?", (repo,)
            ).fetchone()
            publication_changed = tuple(previous or (False, False)) != (body.auto, body.sharing)
            if publication_changed and db.execute(
                "SELECT id FROM runs WHERE repo=? AND finished IS NULL", (repo,)
            ).fetchone():
                raise HTTPException(
                    409, "Wait for active reviews before changing autocommit or Groq sharing."
                )
            db.execute(
                "INSERT OR REPLACE INTO preferences VALUES(?,?,?,?)",
                (repo, body.rag, body.auto, body.sharing),
            )
        return body

    @app.get(route + "/pulls")
    def pulls(owner: str, name: str, page: int = Query(1, ge=1), q: str = ""):
        repo = identity(owner, name)
        token = store.token()
        github = GitHubRESTClient(token=token)
        matches = []
        batch = 1
        while len(matches) <= page * 8:
            items, headers = github._get(
                f"/repos/{repo}/pulls",
                {"state": "open", "per_page": "100", "page": str(batch)},
            )
            matches.extend(
                p
                for p in items
                if q.casefold() in f"#{p['number']} {p['title']}".casefold()
            )
            if 'rel="next"' not in headers.get("Link", ""):
                break
            batch += 1
        result = []
        for p in matches[(page - 1) * 8 : page * 8]:
            detail = github.get_pull(PullRequestRef(owner, name, p["number"]))
            result.append(
                {
                    "number": detail["number"],
                    "title": detail["title"],
                    "author": p["user"]["login"],
                    "updated": p["updated_at"],
                    "files": detail.get("changed_files"),
                    "head": detail["head"]["sha"],
                    "base": detail["base"]["sha"],
                    "branch": detail["head"].get("ref"),
                    "draft": detail.get("draft"),
                    "fork": (
                        (detail["head"].get("repo") or {}).get("full_name") or ""
                    ).lower()
                    != repo,
                }
            )
        return console_log.redact(
            {"items": result, "more": len(matches) > page * 8}, token
        )

    @app.post(route + "/pulls/{number}", status_code=202)
    def run(owner: str, name: str, number: int, body: Revision):
        repo = identity(owner, name)
        token = store.token()
        p = GitHubRESTClient(token=token).get_pull(PullRequestRef(owner, name, number))
        if (
            p["state"] != "open"
            or p.get("draft")
            or p["head"]["sha"] != body.head
            or p["base"]["sha"] != body.base
            or ((p["head"].get("repo") or {}).get("full_name") or "").lower() != repo
        ):
            raise HTTPException(
                409,
                "Refresh the PR. Select an open, non-draft PR from this repository.",
            )
        return {"id": store.enqueue(repo, p, token)}

    @app.put(route + "/docs")
    async def upload(owner: str, name: str, filename: str, request: Request):
        repo = identity(owner, name)
        data = bytearray()
        async for part in request.stream():
            if len(part) + len(data) > knowledge.MAX_UPLOAD:
                raise HTTPException(413, "File exceeds 10 MB.")
            data.extend(part)
        try:
            await run_in_threadpool(
                knowledge.ingest, repo, filename, bytes(data), console=True
            )
        except Exception:  # noqa: BLE001 - keep untrusted parser and transport errors private
            raise HTTPException(
                422,
                "Check file name, format, duplicate content and the 50-document limit.",
            )

    @app.get(route + "/docs/{digest}")
    def download(owner: str, name: str, digest: str):
        row = knowledge.download(identity(owner, name), digest)
        if not row:
            raise HTTPException(
                404, "Original unavailable. Re-upload this older document."
            )
        return Response(
            row["content"],
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(row["name"])
            },
        )

    @app.get(route + "/sections/{evidence_id}")
    def document_section(owner: str, name: str, evidence_id: str):
        section = knowledge.section(identity(owner, name), evidence_id)
        if section is None:
            raise HTTPException(404, "This reference was updated, removed, or is unavailable.")
        return section

    @app.delete(route + "/docs/{digest}")
    def remove(owner: str, name: str, digest: str):
        knowledge.remove(identity(owner, name), digest)

    def public_log(value):
        try:
            secret = store.token()
        except HTTPException:
            secret = None
        return console_log.redact(value, secret)

    @app.get("/api/activity")
    def activity():
        return public_log(
            {
                "active": store.rows(
                    "SELECT * FROM runs WHERE finished IS NULL ORDER BY created"
                ),
                "events": store.rows("""SELECT e.*,r.repo,r.number FROM events e JOIN runs r ON r.id=e.run
                                WHERE notify=1 ORDER BY e.id DESC LIMIT 100"""),
                "unread": store.rows(
                    "SELECT count(*) AS n FROM events WHERE notify=1 AND seen=0"
                )[0]["n"],
            }
        )

    @app.post("/api/read/{last}")
    def mark(last: int):
        with store._connection() as db:
            db.execute("UPDATE events SET seen=1 WHERE notify=1 AND id<=?", (last,))

    @app.post("/api/runs/{key}/cancel")
    def cancel(key: str):
        store.cancel(key)

    @app.get("/api/runs")
    def runs(
        q: str = "",
        repo: str = "",
        status: str = "",
        action: str = "",
        date: str = "",
        page: int = Query(1, ge=1),
    ):
        rows = store.rows(
            """SELECT r.*,count(h.id) AS count,
            count(CASE WHEN h.action='committed' THEN 1 END) AS committed,
            count(CASE WHEN h.action='suggested' THEN 1 END) AS suggested,
            count(CASE WHEN h.action='skipped' THEN 1 END) AS skipped
            FROM runs r LEFT JOIN hunks h ON h.run=r.id
            WHERE instr(lower(r.repo),lower(?)) AND instr(lower('#'||r.number||' '||r.title),lower(?))
            AND (?='' OR r.status=?) AND (?='' OR date(r.created,'unixepoch','localtime')=?)
            AND (?='' OR EXISTS(SELECT 1 FROM hunks x WHERE x.run=r.id AND x.action=?))
            GROUP BY r.id ORDER BY r.created DESC LIMIT 16 OFFSET ?""",
            repo,
            q,
            status,
            status,
            date,
            date,
            action,
            action,
            (page - 1) * 15,
        )
        return public_log({"items": rows[:15], "more": len(rows) > 15})

    @app.get("/api/runs/{key}")
    def detail(key: str):
        rows = store.rows("SELECT * FROM runs WHERE id=?", key)
        if not rows:
            raise HTTPException(404, "Run unavailable.")
        hunks = [
            {"action": h["action"], "raw": json.loads(h["data"])}
            for h in store.rows("SELECT * FROM hunks WHERE run=? ORDER BY id", key)
        ]
        return public_log(
            {
                **rows[0],
                "hunks": hunks,
                "events": store.rows(
                    "SELECT status,at FROM events WHERE run=? ORDER BY id", key
                ),
            }
        )

    app.include_router(console_router())
    app.mount(
        "/", StaticFiles(directory=ROOT / "frontend/dist", html=True, check_dir=False)
    )
    return app
