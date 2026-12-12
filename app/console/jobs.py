"""Durable local runs use the existing single-worker loop and action ledger."""

import json
import os
import sqlite3
import time
import uuid
from dataclasses import replace

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from mcp_server import console_log
from mcp_server.console_api import ACTIONS
from mcp_server.github_policy import (
    RepositoryActionConfig,
    load_repository_action_config,
)
from mcp_server.github_pr import GitHubPRException
from mcp_server.github_webhook import GitHubWebhookProcessor, WebhookDeliveryStore
from mcp_server.hunk_review import review_delivery


def cipher():
    try:
        return Fernet(os.environ["CRITIQUE_ENCRYPTION_KEY"].encode())
    except (KeyError, ValueError):
        raise HTTPException(
            409, "Set a valid CRITIQUE_ENCRYPTION_KEY in .env and restart CodeMentor."
        )


class Runs(WebhookDeliveryStore):
    def __init__(self, path):
        super().__init__(path)
        self.initialize()
        with self._connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS connection(id INTEGER PRIMARY KEY, encrypted BLOB, account TEXT);
            CREATE TABLE IF NOT EXISTS preferences(repo TEXT PRIMARY KEY, rag INTEGER, auto INTEGER, sharing INTEGER);
            CREATE TABLE IF NOT EXISTS runs(
              id TEXT PRIMARY KEY, repo TEXT, number INTEGER, title TEXT, base TEXT, head TEXT,
              rag INTEGER, auto INTEGER, sharing INTEGER, status TEXT, created REAL, started REAL,
              finished REAL, reason TEXT, cancelling INTEGER DEFAULT 0, current INTEGER, total INTEGER);
            CREATE UNIQUE INDEX IF NOT EXISTS active ON runs(repo, number, head) WHERE finished IS NULL;
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY, run TEXT, status TEXT, at REAL, notify INTEGER, seen INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS hunks(id INTEGER PRIMARY KEY, run TEXT, action TEXT, data TEXT);
            CREATE INDEX IF NOT EXISTS by_run ON hunks(run,action);
            """)

    def rows(self, sql, *args):
        with self._connection() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def verified_examples(self, repo):
        rows = self.rows(
            """SELECT h.data FROM hunks h JOIN runs r ON h.run=r.id
               WHERE r.repo=? AND h.action='committed' AND r.finished IS NOT NULL
               ORDER BY h.id DESC LIMIT 30""",
            repo,
        )
        for row in rows:
            try:
                record = console_log.redact(json.loads(row["data"]))
                gates = record["gate_results"]
                if all(gates[f"G{i}"]["passed"] is True for i in range(1, 7)):
                    yield record
            except (ValueError, TypeError, KeyError):
                continue

    def token(self):
        rows = self.rows("SELECT encrypted FROM connection")
        if not rows:
            raise HTTPException(409, "Connect GitHub in Settings.")
        try:
            return cipher().decrypt(rows[0]["encrypted"]).decode()
        except InvalidToken:
            raise HTTPException(
                409, "Encryption key changed. Reconnect GitHub in Settings."
            )

    def connect(self, token=None, account=None):
        encrypted = cipher().encrypt(token.encode()) if token else None
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM runs WHERE finished IS NULL").fetchone():
                raise HTTPException(
                    409, "Finish or cancel active reviews before changing accounts."
                )
            db.execute("DELETE FROM connection")
            if token:
                db.execute(
                    "INSERT INTO connection VALUES(1,?,?)",
                    (encrypted, json.dumps(account)),
                )

    @staticmethod
    def event(db, key, status, notify=False):
        db.execute(
            "INSERT INTO events(run,status,at,notify) VALUES(?,?,?,?)",
            (key, status, time.time(), notify),
        )

    def enqueue(self, repo, pull, token):
        key = uuid.uuid4().hex
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.token() != token:
                raise HTTPException(
                    409, "GitHub account changed. Refresh repositories."
                )
            prefs = db.execute(
                "SELECT rag, auto, sharing FROM preferences WHERE repo=?", (repo,)
            ).fetchone()
            try:
                db.execute(
                    """INSERT INTO runs(id,repo,number,title,base,head,rag,auto,sharing,status,created)
                           VALUES(?,?,?,?,?,?,?,?,?,'queued',?)""",
                    (
                        key,
                        repo,
                        pull["number"],
                        console_log.redact(pull["title"], token),
                        pull["base"]["sha"],
                        pull["head"]["sha"],
                        *(prefs or (0, 0, 0)),
                        time.time(),
                    ),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "This revision already has an active review.")
            self.event(db, key, "queued", True)
        return key

    def finish(self, db, key, status, reason=""):
        db.execute(
            "UPDATE runs SET finished=?,status=?,reason=? WHERE id=?",
            (time.time(), status, reason, key),
        )
        self.event(db, key, status, True)

    def recover_after_restart(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute(
                "SELECT id FROM runs WHERE finished IS NULL AND status!='queued'"
            ).fetchall():
                self.finish(
                    db,
                    row[0],
                    "failed",
                    "Interrupted by restart. Check GitHub before retrying.",
                )

    def claim_next(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM runs WHERE status='queued' ORDER BY created LIMIT 1"
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE runs SET status='fetching diff',started=? WHERE id=?",
                    (time.time(), row["id"]),
                )
                self.event(db, row["id"], "fetching diff", True)
                return dict(row)

    def cancel(self, key):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status FROM runs WHERE id=? AND finished IS NULL", (key,)
            ).fetchone()
            if not row:
                raise HTTPException(409, "This run has ended.")
            if row[0] == "queued":
                self.finish(db, key, "cancelled")
            else:
                db.execute("UPDATE runs SET cancelling=1 WHERE id=?", (key,))

    def report(self, key, status, data=None):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if status == "record":
                db.execute(
                    "INSERT INTO hunks(run,action,data) VALUES(?,?,?)",
                    (
                        key,
                        ACTIONS.get(data["final_action"], "failed"),
                        json.dumps(data),
                    ),
                )
                return
            if data:
                if db.execute(
                    "SELECT cancelling FROM runs WHERE id=?", (key,)
                ).fetchone()[0]:
                    return False
                db.execute("UPDATE runs SET current=?,total=? WHERE id=?", (*data, key))
            db.execute("UPDATE runs SET status=? WHERE id=?", (status, key))
            self.event(
                db, key, status if not data else f"{status} {data[0]} of {data[1]}"
            )
            return True


class Worker(GitHubWebhookProcessor):
    def __init__(self, store, review=review_delivery):
        super().__init__(store, review)

    def _process(self, row):
        key = row["id"]
        status, reason = "done", ""
        try:
            owner, name = row["repo"].split("/")
            policy = load_repository_action_config().get(
                row["repo"], RepositoryActionConfig()
            )
            prefs = self.store.rows(
                "SELECT * FROM preferences WHERE repo=?", row["repo"]
            )
            latest = prefs[0] if prefs else {}
            policy = replace(
                policy,
                publish_review_comments=True,
                enable_autonomous_fixes=bool(row["auto"] and latest.get("auto")),
                allow_source_sharing=bool(row["sharing"] and latest.get("sharing")),
            )
            event = {
                "owner": owner,
                "repository": name,
                "number": row["number"],
                "delivery_id": key,
                "head_sha": row["head"],
                "base_sha": row["base"],
                "rag": bool(row["rag"]),
                "examples": list(self.store.verified_examples(row["repo"])) if row["rag"] else [],
                "console_policy": policy,
                "checkpoint": lambda n, m: self.store.report(
                    key, "reviewing hunks", (n, m)
                ),
            }
            with console_log.observe(
                lambda stage, data: self.store.report(key, stage, data)
            ):
                result = self.review(event, self.store.token(), self.store)
            if result.get("completion_status") == "cancelled":
                status = "cancelled"
            elif result.get("completion_status") == "stale" or result.get(
                "skipped_reason"
            ):
                status, reason = (
                    "failed",
                    "PR changed or is ineligible. Refresh the pull request.",
                )
            elif result.get("self_generated_commit_suppressed"):
                reason = "Skipped a commit made by CodeMentor."
            elif self.store.rows(
                "SELECT 1 FROM hunks WHERE run=? AND action='failed'", key
            ):
                status, reason = (
                    "failed",
                    "GitHub publication failed. Check pull request write access.",
                )
            elif result.get("completion_status") == "partial":
                reason = "Some files or hunks were skipped. See the review details."
        except GitHubPRException as exc:
            status, reason = (
                "failed",
                "Token invalid, reconnect" if exc.status_code == 401 else exc.message,
            )
        except Exception:  # noqa: BLE001 - isolate failures from the next queued job
            status, reason = (
                "failed",
                "Review interrupted. Check GitHub access and local model setup.",
            )
        with self.store._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self.store.finish(db, key, status, reason)
