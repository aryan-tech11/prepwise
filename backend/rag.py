"""Retrieval-Augmented Generation (RAG) utilities.

Pipeline:
- chunk extracted page text into overlapping chunks that keep page numbers
- embed chunks with the provider
- persist chunks + embeddings in SQLite
- retrieve the most relevant chunks for a query via cosine similarity

Embeddings are stored as JSON arrays inside document_chunks. This keeps the
implementation dependency-light (no vector DB required) while remaining a
clean seam for a future migration to a dedicated vector store.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from config import settings
from models import Document, DocumentChunk
from providers.gemini import get_provider

logger = logging.getLogger("prepwise.rag")


def _normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def content_hash(pages: Iterable[Tuple[int, str]]) -> str:
    h = hashlib.sha256()
    for page_no, text in pages:
        h.update(f"[p{page_no}]".encode("utf-8"))
        h.update(text.encode("utf-8", errors="ignore"))
    return h.hexdigest()


def chunk_pages(
    pages: List[Tuple[int, str]],
    chunk_size: int = None,
    overlap: int = None,
) -> List[Dict]:
    """Split pages into overlapping chunks, preserving page numbers.

    Returns a list of {"page": int, "text": str, "chunk_index": int}.
    """
    chunk_size = chunk_size or settings.CHUNK_SIZE
    overlap = overlap or settings.CHUNK_OVERLAP
    if overlap >= chunk_size:
        overlap = chunk_size // 4

    chunks: List[Dict] = []
    idx = 0
    for page_no, raw in pages:
        text = _normalise(raw)
        if not text:
            continue
        start = 0
        n = len(text)
        while start < n:
            end = min(start + chunk_size, n)
            piece = text[start:end].strip()
            if piece:
                chunks.append({"page": page_no, "text": piece, "chunk_index": idx})
                idx += 1
            if end >= n:
                break
            start = end - overlap
    return chunks


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    denom = (np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0:
        return 0.0
    return float(np.dot(a, b) / denom)


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed texts in batches to respect per-request limits."""
    provider = get_provider()
    out: List[List[float]] = []
    batch_size = 32
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        out.extend(provider.embed(batch))
    return out


def store_document_chunks(
    db: Session,
    document: Document,
    chunks: List[Dict],
) -> int:
    """Embed and persist chunks for a document. Returns number stored."""
    if not chunks:
        return 0
    texts = [c["text"] for c in chunks]
    vectors = embed_texts(texts)
    model = settings.GEMINI_EMBEDDING_MODEL
    for chunk, vec in zip(chunks, vectors):
        db.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=chunk["chunk_index"],
                page=chunk["page"],
                text=chunk["text"],
                embedding=json.dumps([round(x, 6) for x in vec]),
                embedding_model=model,
            )
        )
    document.chunk_count = len(chunks)
    db.flush()
    return len(chunks)


def retrieve(
    db: Session,
    query: str,
    *,
    top_k: int = None,
    document_ids: Optional[List[int]] = None,
    min_score: float = None,
) -> List[Dict]:
    """Return the most relevant chunks for a query.

    Each result: {document_id, filename, page, text, score}.
    """
    top_k = top_k or settings.RAG_TOP_K
    min_score = settings.RAG_MIN_SCORE if min_score is None else min_score

    stmt = select(DocumentChunk).join(Document, DocumentChunk.document_id == Document.id)
    if document_ids:
        stmt = stmt.where(DocumentChunk.document_id.in_(document_ids))
    rows = db.execute(stmt).scalars().all()
    if not rows:
        return []

    query_vec = np.array(get_provider().embed([query])[0], dtype=np.float32)

    scored: List[Tuple[float, DocumentChunk]] = []
    for row in rows:
        try:
            vec = np.array(json.loads(row.embedding), dtype=np.float32)
        except (json.JSONDecodeError, TypeError):
            continue
        if vec.shape != query_vec.shape:
            continue
        score = _cosine(query_vec, vec)
        scored.append((score, row))

    scored.sort(key=lambda x: x[0], reverse=True)
    results: List[Dict] = []
    for score, row in scored[:top_k]:
        if score < min_score:
            continue
        doc = row.document
        results.append(
            {
                "document_id": doc.id,
                "filename": doc.filename,
                "page": row.page,
                "text": row.text,
                "score": round(score, 4),
            }
        )
    return results


def format_context(results: List[Dict]) -> str:
    """Turn retrieval results into a grounded context block for the prompt."""
    if not results:
        return ""
    parts = []
    for r in results:
        parts.append(
            f"[Source: {r['filename']} · page {r['page']}]\n{r['text']}"
        )
    return "\n\n---\n\n".join(parts)


def delete_document(db: Session, document_id: int) -> bool:
    doc = db.get(Document, document_id)
    if not doc:
        return False
    # Remove stored file if present
    try:
        from pathlib import Path
        p = Path(doc.stored_path)
        if p.exists():
            p.unlink()
    except Exception:  # noqa: BLE001
        pass
    db.delete(doc)
    db.commit()
    return True