import asyncio
import sqlite3
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from ..config import get_settings
from .archive import ImportErrorSafe, extract_zip, temporary_repository
from .rag_store import _db
from .structure import index_structure


router = APIRouter(prefix="/api/v2/projects/{project_id}")


def _database(project_id: str) -> sqlite3.Connection:
    db = _db(get_settings().data_dir / "codebasegpt.sqlite3")
    exists = db.execute("SELECT 1 FROM rag_projects WHERE id=?", (project_id,)).fetchone()
    if not exists:
        try:
            exists = db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone()
        except sqlite3.OperationalError:
            exists = None
    if not exists:
        db.close()
        raise HTTPException(404, "Repository not found.")
    return db


@router.get("/structure/summary")
def structure_summary(project_id: str) -> dict:
    db = _database(project_id)
    files = db.execute("SELECT COUNT(*) AS value FROM structure_files WHERE project_id=?", (project_id,)).fetchone()["value"]
    parsed = db.execute("SELECT COUNT(*) AS value FROM structure_files WHERE project_id=? AND status='parsed'", (project_id,)).fetchone()["value"]
    errors = db.execute("SELECT COUNT(*) AS value FROM structure_files WHERE project_id=? AND status='error'", (project_id,)).fetchone()["value"]
    unsupported = db.execute("SELECT COUNT(*) AS value FROM structure_files WHERE project_id=? AND status='unsupported'", (project_id,)).fetchone()["value"]
    best_effort = db.execute("SELECT COUNT(*) AS value FROM structure_files WHERE project_id=? AND status='parsed' AND language NOT IN ('Python')", (project_id,)).fetchone()["value"]
    symbols = db.execute("SELECT COUNT(*) AS value FROM structure_symbols WHERE project_id=?", (project_id,)).fetchone()["value"]
    relationships = db.execute("SELECT COUNT(*) AS value FROM structure_relationships WHERE project_id=?", (project_id,)).fetchone()["value"]
    languages = [row["language"] for row in db.execute("SELECT DISTINCT language FROM structure_files WHERE project_id=? ORDER BY language", (project_id,)).fetchall()]
    last_updated = db.execute("SELECT MAX(updated_at) AS value FROM structure_files WHERE project_id=?", (project_id,)).fetchone()["value"]
    db.close()
    return {"project_id": project_id, "files": files, "parsed_files": parsed, "best_effort_files": best_effort, "unsupported_files": unsupported, "parse_errors": errors, "symbols": symbols, "relationships": relationships, "languages": languages, "last_updated": last_updated, "best_effort_supported": True}


@router.get("/symbols")
def list_symbols(project_id: str, q: str | None = Query(default=None, max_length=200), limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)) -> dict:
    db = _database(project_id)
    if q:
        rows = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,parent_name,start_line,end_line,metadata FROM structure_symbols WHERE project_id=? AND (qualified_name LIKE ? OR file_path LIKE ?) ORDER BY file_path,start_line LIMIT ? OFFSET ?", (project_id, f"%{q}%", f"%{q}%", limit, offset)).fetchall()
    else:
        rows = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,parent_name,start_line,end_line,metadata FROM structure_symbols WHERE project_id=? ORDER BY file_path,start_line LIMIT ? OFFSET ?", (project_id, limit, offset)).fetchall()
    db.close()
    return {"project_id": project_id, "items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.get("/symbols/{symbol_id}")
def get_symbol(project_id: str, symbol_id: int) -> dict:
    db = _database(project_id)
    row = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,parent_name,start_line,end_line,metadata FROM structure_symbols WHERE project_id=? AND id=?", (project_id, symbol_id)).fetchone()
    if not row:
        db.close()
        raise HTTPException(404, "Symbol not found in this repository.")
    result = dict(row)
    result["metadata"] = __import__("json").loads(result["metadata"] or "{}")
    db.close()
    return result


@router.get("/symbols/{symbol_id}/dependencies")
def symbol_dependencies(project_id: str, symbol_id: int, direction: str = Query(default="out", pattern="^(out|in)$"), limit: int = Query(default=100, ge=1, le=500)) -> dict:
    db = _database(project_id)
    exists = db.execute("SELECT 1 FROM structure_symbols WHERE project_id=? AND id=?", (project_id, symbol_id)).fetchone()
    if not exists:
        db.close()
        raise HTTPException(404, "Symbol not found in this repository.")
    column = "r.source_symbol_id" if direction == "out" else "r.target_symbol_id"
    rows = db.execute(f"SELECT r.id,r.relationship_type,r.source_line,r.evidence,r.confidence,r.target_name,r.source_file_path,r.target_file_path,r.source_symbol_id,r.target_symbol_id FROM structure_relationships r WHERE r.project_id=? AND {column}=? ORDER BY r.source_line LIMIT ?", (project_id, symbol_id, limit)).fetchall()
    db.close()
    return {"project_id": project_id, "symbol_id": symbol_id, "direction": direction, "items": [dict(row) for row in rows]}


@router.get("/graph")
def graph(project_id: str, limit: int = Query(default=200, ge=1, le=1000), edge_limit: int = Query(default=500, ge=1, le=2000)) -> dict:
    db = _database(project_id)
    files = db.execute("SELECT path,language,status FROM structure_files WHERE project_id=? ORDER BY path LIMIT ?", (project_id, limit)).fetchall()
    symbols = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,start_line,end_line FROM structure_symbols WHERE project_id=? ORDER BY file_path,start_line LIMIT ?", (project_id, limit)).fetchall()
    nodes = [{"id": f"file:{row['path']}", "type": "file", "label": row["path"], "path": row["path"], "language": row["language"], "status": row["status"]} for row in files]
    nodes.extend({"id": f"symbol:{row['id']}", "type": row["symbol_type"], "label": row["qualified_name"], "path": row["file_path"], "start_line": row["start_line"], "end_line": row["end_line"], "symbol_id": row["id"]} for row in symbols)
    symbol_ids = {row["id"] for row in symbols}
    relationships = db.execute("SELECT id,source_symbol_id,target_symbol_id,source_file_path,target_file_path,target_name,relationship_type,source_line,evidence,confidence FROM structure_relationships WHERE project_id=? ORDER BY id LIMIT ?", (project_id, edge_limit)).fetchall()
    edges = []
    for row in relationships:
        source = f"symbol:{row['source_symbol_id']}" if row["source_symbol_id"] in symbol_ids else f"file:{row['source_file_path']}"
        target = f"symbol:{row['target_symbol_id']}" if row["target_symbol_id"] in symbol_ids else (f"file:{row['target_file_path']}" if row["target_file_path"] else f"external:{row['target_name']}")
        if target.startswith("external:") and not any(node["id"] == target for node in nodes):
            nodes.append({"id": target, "type": "external", "label": row["target_name"], "external": True})
        edges.append({"id": f"relationship:{row['id']}", "source": source, "target": target, "type": row["relationship_type"], "line": row["source_line"], "evidence": row["evidence"], "confidence": row["confidence"]})
    db.close()
    return {"project_id": project_id, "nodes": nodes, "edges": edges, "truncated": len(nodes) >= limit or len(edges) >= edge_limit}


@router.post("/structure/refresh")
async def refresh_structure(project_id: str, file: UploadFile = File(...)) -> dict:
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(400, "Upload a .zip repository archive.")
    existing = _database(project_id)
    existing.close()
    root = temporary_repository()
    try:
        extract_zip(await file.read(), root, get_settings().max_repository_bytes)
        return await asyncio.to_thread(index_structure, get_settings().data_dir / "codebasegpt.sqlite3", project_id, root, get_settings().max_file_bytes, get_settings().max_repository_bytes)
    except ImportErrorSafe as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
