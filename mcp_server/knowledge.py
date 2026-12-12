"""Local document catalog with MiniLM and ChromaDB retrieval."""
import hashlib
import io
import json
import logging
import math
import os
import re
import sqlite3
import zipfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree

from review_schema import RetrievedEvidence

MAX_UPLOAD = 10 * 1024 * 1024
MAX_TEXT = 500_000
STOP = {"the", "and", "this", "that", "with", "for", "from", "import", "return", "def",
        "class", "self", "true", "false", "none", "not", "you", "are", "use", "must",
        "should", "all", "when", "into"}


def database():
    return Path(os.getenv("CRITIQUE_KNOWLEDGE_DB") or Path.home() / ".critique" / "knowledge.sqlite3")


def _extract(name, data):
    if not data or len(data) > MAX_UPLOAD or not re.fullmatch(r"[^/\\:\x00-\x1f]{1,180}", name):
        raise ValueError("Invalid file name or size")
    suffix = Path(name).suffix.lower()
    if suffix in (".txt", ".md", ".markdown", ".rst"):
        text = data.decode("utf-8-sig")
    elif suffix == ".pdf":
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(data))
        if pdf.is_encrypted or len(pdf.pages) > 150:
            raise ValueError("Unsupported PDF")
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    elif suffix == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo("word/document.xml").file_size > 8_000_000:
                raise ValueError("Oversized DOCX")
            xml = archive.read("word/document.xml")
            if b"<!DOCTYPE" in xml.upper():
                raise ValueError("Invalid document")
            root = ElementTree.fromstring(xml)
            text = "\n".join("".join(t.text or "" for t in p.iterfind(".//{*}t"))
                             for p in root.iterfind(".//{*}p"))
    else:
        raise ValueError("Unsupported format")
    # Preserve code indentation as in the archived canonical record adapter.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text).strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError("Empty or oversized text")
    return text


def vector(text):
    words = re.findall(r"[^\W\d_][^\W_]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).casefold())
    counts = Counter(w for w in words if w not in STOP and len(w) > 2)
    norm = math.sqrt(sum(n*n for n in counts.values())) or 1
    return {term: n / norm for term, n in counts.items()}


def chunks(text):
    while len(text) > 900:
        end = max(text.rfind("\n", 450, 900), text.rfind(". ", 450, 900))
        end = end + 1 if end >= 0 else 900
        yield text[:end].strip()
        text = text[end:].lstrip()
    if text:
        yield text


def _open():
    path = database()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS knowledge(
        repo TEXT, name TEXT, digest TEXT, sections TEXT, count INTEGER,
        PRIMARY KEY(repo,name), UNIQUE(repo,digest))""")
    db.execute("""CREATE TABLE IF NOT EXISTS originals(
        repo TEXT, digest TEXT, content BLOB, PRIMARY KEY(repo,digest))""")
    return db


def documents(repo):
    if not database().exists():
        return []
    with closing(_open()) as db:
        return [dict(row) for row in db.execute(
            "SELECT name,digest,count FROM knowledge WHERE repo=? ORDER BY name", (repo.casefold(),))]


def ingest(repo, name, data, *, console=False):
    if console:
        suffix = Path(name).suffix.lower()
        if not re.fullmatch(r"[\w][\w .-]{0,175}", name) or ".." in name:
            raise ValueError("Unsafe name")
        if suffix == ".pdf":
            if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
                raise ValueError("Invalid PDF")
        elif suffix not in (".txt", ".md", ".rst") or data.startswith(b"%PDF-") or re.search(
                rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", data):
            raise ValueError("Invalid text")
    text = _extract(name, data)
    digest = hashlib.sha256(text.encode()).hexdigest()
    sections = list(chunks(text))
    with closing(_open()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT digest FROM knowledge WHERE repo=? AND name=?", (repo.casefold(), name)).fetchone()
        if old:
            db.execute("DELETE FROM originals WHERE repo=? AND digest=?", (repo.casefold(), old[0]))
        elif console and db.execute("SELECT count(*) FROM knowledge WHERE repo=?", (repo.casefold(),)).fetchone()[0] >= 50:
            raise ValueError("Document limit")
        if console:
            db.execute("INSERT INTO originals VALUES(?,?,?)", (repo.casefold(), digest, data))
        db.execute("""INSERT INTO knowledge VALUES(?,?,?,?,?)
            ON CONFLICT(repo,name) DO UPDATE SET digest=excluded.digest,
            sections=excluded.sections,count=excluded.count""",
                   (repo.casefold(), name, digest, json.dumps(sections), len(sections)))


def download(repo, digest):
    with closing(_open()) as db:
        return db.execute("SELECT name,content FROM knowledge JOIN originals USING(repo,digest) "
                          "WHERE repo=? AND digest=?", (repo.casefold(), digest)).fetchone()


def remove(repo, digest):
    with closing(_open()) as db, db:
        db.execute("DELETE FROM originals WHERE repo=? AND digest=?", (repo.casefold(), digest))
        db.execute("DELETE FROM knowledge WHERE repo=? AND digest=?", (repo.casefold(), digest))
    # Synchronize the deleted section even when this repository has no other documents.
    retrieve(repo, "")


def section(repo, evidence_id):
    """Resolve a citation only while its original content is still indexed."""
    match = re.fullmatch(r"doc-([a-f0-9]{12})-([1-9][0-9]{0,5})", evidence_id)
    if not match or not database().exists():
        return None
    with closing(_open()) as db:
        row = db.execute("SELECT name, sections FROM knowledge WHERE repo=? AND digest LIKE ?",
                         (repo.casefold(), match[1] + "%")).fetchone()
    if row:
        sections = json.loads(row["sections"])
        index = int(match[2]) - 1
        if index < len(sections):
            entry = sections[index]
            return {"name": row["name"], "text": entry if isinstance(entry, str) else entry[0]}
    return None


def retrieve(repo, code, *, cache=None):
    if not database().exists():
        return []
    try:
        from mcp_server import knowledge_chroma

        key = repo.casefold()
        documents = cache.get(key) if cache is not None else None
        if documents is None:
            with closing(_open()) as db:
                documents = [(name, digest, json.loads(sections)) for name, digest, sections in db.execute(
                    "SELECT name,digest,sections FROM knowledge WHERE repo=? ORDER BY name", (key,))]
            if cache is not None:
                cache[key] = documents
        if not documents and not (os.getenv("CRITIQUE_CHROMA_DIR") or database().with_suffix(".chroma").exists()):
            return []
        normalized = [(name, digest, [item if isinstance(item, str) else item[0] for item in sections])
                      for name, digest, sections in documents]
        return [
            RetrievedEvidence(f"doc-{meta['digest'][:12]}-{meta['section']}", "project_document", None,
                              f"{meta['name']} · section {meta['section']}", text, distance=distance)
            for text, meta, distance in knowledge_chroma.search(database(), key, normalized, code)
        ]
    except Exception as exc:
        logging.getLogger(__name__).warning("Chroma project guidance unavailable (%s)", type(exc).__name__)
        return []
