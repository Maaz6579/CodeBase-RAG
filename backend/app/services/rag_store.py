import hashlib
import json
import math
import re
import sqlite3
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .chunker import chunk_source
from .embeddings import EmbeddingProvider, HashEmbeddingProvider, pack_vector, unpack_vector
from .ignore import build_spec, detect_language, should_index
from .structure import ensure_schema as ensure_structure_schema
from .structure import index_structure
from .impact import ensure_schema as ensure_impact_schema


RAG_SCHEMA = """
CREATE TABLE IF NOT EXISTS rag_projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rag_chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, path TEXT NOT NULL, language TEXT NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, symbol TEXT, content TEXT NOT NULL, content_hash TEXT NOT NULL, UNIQUE(project_id,path,start_line,end_line,content_hash));
CREATE TABLE IF NOT EXISTS rag_embeddings (chunk_id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, content_hash TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, dimensions INTEGER NOT NULL, vector BLOB NOT NULL, created_at TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS rag_fts USING fts5(content, path, language, symbol, content='rag_chunks', content_rowid='id');
"""


def _db(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    return db


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(RAG_SCHEMA)
    ensure_structure_schema(db)
    ensure_impact_schema(db)


def _hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _cosine(left: list[float], right: list[float]) -> float:
    denominator = math.sqrt(sum(x * x for x in left)) * math.sqrt(sum(x * x for x in right))
    return sum(x * y for x, y in zip(left, right)) / denominator if denominator else 0.0


def _fts_query(query: str) -> str:
    """Turn user text into literal FTS5 terms, excluding query syntax punctuation."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    return " ".join(f'"{token}"' for token in tokens)


def index_repository(db_path: Path, project_id: str, name: str, source: str, root: Path, max_file_bytes: int, max_repo_bytes: int, provider: EmbeddingProvider | None = None) -> dict:
    provider = provider or HashEmbeddingProvider()
    spec = build_spec(root)
    candidates: list[tuple] = []
    total = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file() and should_index(root, p, spec)):
        size = path.stat().st_size
        if size > max_file_bytes or total + size > max_repo_bytes:
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        relative = path.relative_to(root).as_posix()
        language = detect_language(path) or "Text"
        for chunk in chunk_source(content):
            candidates.append((relative, language, chunk.start_line, chunk.end_line, chunk.symbol, chunk.content, _hash(chunk.content)))
        total += size
    db = _db(db_path)
    changed: list[tuple[int, str]] = []
    try:
        db.execute("BEGIN")
        db.execute("INSERT OR REPLACE INTO rag_projects(id,name,source,created_at) VALUES(?,?,?,?)", (project_id, name, source, datetime.now(timezone.utc).isoformat()))
        candidate_keys = {(item[0], item[2], item[3]) for item in candidates}
        stale_rows = db.execute("SELECT id,path,start_line,end_line FROM rag_chunks WHERE project_id=?", (project_id,)).fetchall()
        for stale in stale_rows:
            key = (stale["path"], stale["start_line"], stale["end_line"])
            if key not in candidate_keys:
                db.execute("DELETE FROM rag_fts WHERE rowid=?", (stale["id"],))
                db.execute("DELETE FROM rag_embeddings WHERE chunk_id=?", (stale["id"],))
                db.execute("DELETE FROM rag_chunks WHERE id=?", (stale["id"],))
        for relative, language, start, end, symbol, content, content_hash in candidates:
            row = db.execute("SELECT id,content_hash FROM rag_chunks WHERE project_id=? AND path=? AND start_line=? AND end_line=?", (project_id, relative, start, end)).fetchone()
            if row and row["content_hash"] == content_hash:
                continue
            if row:
                chunk_id = row["id"]
                db.execute("UPDATE rag_chunks SET language=?,symbol=?,content=?,content_hash=? WHERE id=?", (language, symbol, content, content_hash, chunk_id))
                db.execute("DELETE FROM rag_fts WHERE rowid=?", (chunk_id,))
                db.execute("DELETE FROM rag_embeddings WHERE chunk_id=?", (chunk_id,))
            else:
                chunk_id = db.execute("INSERT INTO rag_chunks(project_id,path,language,start_line,end_line,symbol,content,content_hash) VALUES(?,?,?,?,?,?,?,?)", (project_id, relative, language, start, end, symbol, content, content_hash)).lastrowid
            db.execute("INSERT INTO rag_fts(rowid,content,path,language,symbol) VALUES(?,?,?,?,?)", (chunk_id, content, relative, language, symbol or ""))
            changed.append((chunk_id, content))
        if changed:
            vectors = _run_embed(provider, [content for _, content in changed])
            if len(vectors) != len(changed):
                raise ValueError("Embedding provider returned an unexpected number of vectors.")
            for (chunk_id, content), vector in zip(changed, vectors):
                db.execute("INSERT OR REPLACE INTO rag_embeddings VALUES(?,?,?,?,?,?,?,?)", (chunk_id, project_id, _hash(content), provider.name, provider.model, len(vector), pack_vector(vector), datetime.now(timezone.utc).isoformat()))
        db.commit()
        structure = index_structure(db_path, project_id, root, max_file_bytes, max_repo_bytes)
        return {"project_id": project_id, "files": len({item[0] for item in candidates}), "chunks": len(candidates), "embedded": len(changed), "embedding_provider": provider.name, "embedding_model": provider.model, "structure": structure}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def index_phase1_project(db_path: Path, project_id: str, provider: EmbeddingProvider | None = None) -> dict | None:
    """Backfill Phase 2 rows from an existing Phase 1 project without re-importing its ZIP."""
    provider = provider or HashEmbeddingProvider()
    db = _db(db_path)
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "projects" not in tables or "chunks" not in tables:
            return None
        project = db.execute("SELECT id,name,source,created_at FROM projects WHERE id=?", (project_id,)).fetchone()
        if not project:
            return None
        if db.execute("SELECT 1 FROM rag_projects WHERE id=?", (project_id,)).fetchone():
            return {"project_id": project_id, "embedded": 0, "backfilled": False}
        rows = db.execute("SELECT path,language,start_line,end_line,symbol,content FROM chunks WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
        if not rows:
            return {"project_id": project_id, "embedded": 0, "backfilled": False}
        db.execute("BEGIN")
        db.execute("INSERT INTO rag_projects(id,name,source,created_at) VALUES(?,?,?,?)", tuple(project))
        changed: list[tuple[int, str]] = []
        for row in rows:
            content = row["content"]
            chunk_id = db.execute(
                "INSERT INTO rag_chunks(project_id,path,language,start_line,end_line,symbol,content,content_hash) VALUES(?,?,?,?,?,?,?,?)",
                (project_id, row["path"], row["language"], row["start_line"], row["end_line"], row["symbol"], content, _hash(content)),
            ).lastrowid
            db.execute("INSERT INTO rag_fts(rowid,content,path,language,symbol) VALUES(?,?,?,?,?)", (chunk_id, content, row["path"], row["language"], row["symbol"] or ""))
            changed.append((chunk_id, content))
        vectors = _run_embed(provider, [content for _, content in changed])
        if len(vectors) != len(changed):
            raise ValueError("Embedding provider returned an unexpected number of vectors.")
        for (chunk_id, content), vector in zip(changed, vectors):
            db.execute("INSERT INTO rag_embeddings VALUES(?,?,?,?,?,?,?,?)", (chunk_id, project_id, _hash(content), provider.name, provider.model, len(vector), pack_vector(vector), datetime.now(timezone.utc).isoformat()))
        db.commit()
        return {"project_id": project_id, "embedded": len(changed), "backfilled": True, "embedding_provider": provider.name, "embedding_model": provider.model}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _run_embed(provider: EmbeddingProvider, texts: list[str]) -> list[list[float]]:
    import asyncio
    return asyncio.run(provider.embed(texts))


def delete_project(db_path: Path, project_id: str) -> None:
    db = _db(db_path)
    db.execute("DELETE FROM rag_fts WHERE rowid IN (SELECT id FROM rag_chunks WHERE project_id=?)", (project_id,))
    db.execute("DELETE FROM rag_embeddings WHERE project_id=?", (project_id,))
    db.execute("DELETE FROM rag_chunks WHERE project_id=?", (project_id,))
    db.execute("DELETE FROM rag_projects WHERE id=?", (project_id,))
    db.commit(); db.close()


def hybrid_search(db_path: Path, project_id: str, query: str, limit: int = 8, provider: EmbeddingProvider | None = None, keyword_weight: int = 60, semantic_weight: int = 40) -> list[dict]:
    provider = provider or HashEmbeddingProvider()
    index_phase1_project(db_path, project_id, provider)
    db = _db(db_path)
    fts_query = _fts_query(query)
    keyword_rows = [] if not fts_query else db.execute("SELECT c.*, bm25(rag_fts) AS score FROM rag_fts JOIN rag_chunks c ON c.id=rag_fts.rowid WHERE rag_fts MATCH ? AND c.project_id=? ORDER BY score LIMIT ?", (fts_query, project_id, limit * 2)).fetchall()
    query_vector = _run_embed(provider, [query])[0]
    semantic_rows = []
    for row in db.execute("SELECT c.*,e.dimensions,e.vector FROM rag_chunks c JOIN rag_embeddings e ON e.chunk_id=c.id WHERE c.project_id=?", (project_id,)).fetchall():
        score = _cosine(query_vector, unpack_vector(row["vector"], row["dimensions"]))
        semantic_rows.append((score, row))
    semantic_rows.sort(key=lambda item: item[0], reverse=True)
    ranked: dict[int, dict] = {}
    for rank, row in enumerate(keyword_rows[:limit * 2], 1):
        ranked[row["id"]] = {**dict(row), "keyword_rank": rank, "semantic_rank": None, "retrieval_method": "keyword"}
    for rank, (_, row) in enumerate(semantic_rows[:limit * 2], 1):
        item = ranked.setdefault(row["id"], {**dict(row), "keyword_rank": None, "semantic_rank": rank, "retrieval_method": "semantic"})
        item["semantic_rank"] = rank
        item["retrieval_method"] = "hybrid" if item.get("keyword_rank") else "semantic"
    for item in ranked.values():
        item["rrf_score"] = (keyword_weight / (60 + item["keyword_rank"]) if item.get("keyword_rank") else 0) + (semantic_weight / (60 + item["semantic_rank"]) if item.get("semantic_rank") else 0)
    results = sorted(ranked.values(), key=lambda item: item["rrf_score"], reverse=True)[:limit]
    for result in results:
        result.pop("vector", None); result.pop("dimensions", None)
    db.close()
    return results
