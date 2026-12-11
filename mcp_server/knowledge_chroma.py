"""Local MiniLM embeddings and repository-scoped Chroma cosine search."""

import hashlib
import os
from functools import lru_cache
from pathlib import Path
from threading import RLock


_lock = RLock()
_model_id = "sentence-transformers/all-MiniLM-L6-v2"
_minimum_similarity = 0.15


@lru_cache(maxsize=1)
def _encoder():
    from transformers import AutoModel, AutoTokenizer

    local = os.getenv("CRITIQUE_MINILM_PATH", _model_id)
    tokenizer = AutoTokenizer.from_pretrained(local, local_files_only=True)
    model = AutoModel.from_pretrained(local, local_files_only=True).eval()
    return tokenizer, model


def _embed(texts):
    import torch

    tokenizer, model = _encoder()
    output = []
    for start in range(0, len(texts), 32):
        inputs = tokenizer(texts[start:start + 32], padding=True, truncation=True,
                           max_length=256, return_tensors="pt")
        with torch.inference_mode():
            features = model(**inputs).last_hidden_state
            mask = inputs.attention_mask.unsqueeze(-1)
            pooled = (features * mask).sum(1) / mask.sum(1)
            output.extend(torch.nn.functional.normalize(pooled, dim=1).tolist())
    return output


@lru_cache(maxsize=8)
def _collection(directory):
    # Preserve the archived retriever's Windows import order for OpenMP.
    if os.name == "nt":
        try:
            import sklearn  # noqa: F401
        except ImportError:
            pass
    import chromadb
    from chromadb.config import Settings

    client = chromadb.PersistentClient(path=str(directory), settings=Settings(anonymized_telemetry=False))
    return client.get_or_create_collection(
        name="project_guidance_cosine_v1", embedding_function=None,
        metadata={"hnsw:space": "cosine"},
    )


def search(catalog, repo, documents, query, limit=3):
    """Synchronize one repository's document snapshot, then rank by cosine distance."""
    directory = Path(os.getenv("CRITIQUE_CHROMA_DIR") or catalog.with_suffix(".chroma"))
    rows = {}
    prefix = hashlib.sha256(repo.encode()).hexdigest()[:16]
    for name, digest, sections in documents:
        for number, text in enumerate(sections, 1):
            # Content hashes let previous SQLite-only uploads be indexed on demand.
            key = f"{prefix}:{digest}:{number}"
            rows[key] = (text, {"repo": repo, "name": name, "digest": digest, "section": number})
    with _lock:
        collection = _collection(directory.resolve())
        indexed = collection.get(where={"repo": repo}, include=["metadatas"])
        existing = dict(zip(indexed["ids"], indexed["metadatas"]))
        missing = [key for key, (_, metadata) in rows.items() if existing.get(key) != metadata]
        for start in range(0, len(missing), 64):
            ids = missing[start:start + 64]
            texts = [rows[key][0] for key in ids]
            collection.upsert(ids=ids, documents=texts, embeddings=_embed(texts),
                              metadatas=[rows[key][1] for key in ids])
        stale = list(existing.keys() - rows.keys())
        if stale:
            collection.delete(ids=stale)
        if not rows or not query.strip():
            return []
        result = collection.query(
            query_embeddings=_embed([query]), where={"repo": repo}, n_results=min(limit, len(rows)),
            include=["documents", "metadatas", "distances"],
        )
        return [
            (text, metadata, distance)
            for text, metadata, distance in zip(
                result["documents"][0], result["metadatas"][0], result["distances"][0], strict=True,
            )
            if 1 - distance >= _minimum_similarity
        ]
