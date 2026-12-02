import shutil
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .db import db_connection
from .models import ImportUrlRequest, SearchRequest
from .services.archive import ImportErrorSafe, download_github, extract_zip, temporary_repository
from .services.indexer import index_repository
from .services.providers import provider_status
from .services.search import search_chunks
from .services.rag_store import ensure_schema as ensure_rag_schema

app = FastAPI(title="CodebaseGPT API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def initialize_database() -> None:
    with db_connection(settings().database_path) as db:
        ensure_rag_schema(db)

def settings():
    return get_settings()

@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "provider": provider_status(settings().llm_provider, settings().llm_api_key).__dict__}

@app.get("/api/projects")
def projects() -> list[dict]:
    with db_connection(settings().database_path) as db:
        rows = {row["id"]: dict(row) for row in db.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()}
        for row in db.execute("SELECT id,name,source,created_at FROM rag_projects ORDER BY created_at DESC").fetchall():
            rows.setdefault(row["id"], {**dict(row), "status": "ready", "file_count": 0, "chunk_count": 0, "total_bytes": 0})
        return list(rows.values())

def finish_import(root: Path, name: str, source: str) -> dict:
    try:
        return index_repository(settings().database_path, root, name, source, settings().max_file_bytes, settings().max_repository_bytes)
    finally:
        shutil.rmtree(root, ignore_errors=True)

@app.post("/api/import/zip")
async def import_zip(file: UploadFile = File(...)) -> dict:
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(400, "Upload a .zip repository archive.")
    root = temporary_repository()
    try:
        extract_zip(await file.read(), root, settings().max_repository_bytes)
        return finish_import(root, Path(file.filename).stem, f"ZIP upload: {file.filename}")
    except ImportErrorSafe as exc:
        shutil.rmtree(root, ignore_errors=True)
        raise HTTPException(400, str(exc)) from exc

@app.post("/api/import/github")
async def import_github(request: ImportUrlRequest) -> dict:
    root = temporary_repository()
    try:
        archive = await download_github(str(request.url), settings().github_timeout_seconds)
        extract_zip(archive, root, settings().max_repository_bytes)
        name = str(request.url).rstrip("/").split("/")[-1]
        return finish_import(root, name, str(request.url))
    except ImportErrorSafe as exc:
        shutil.rmtree(root, ignore_errors=True)
        raise HTTPException(400, str(exc)) from exc

@app.get("/api/projects/{project_id}/files")
def files(project_id: str) -> list[dict]:
    with db_connection(settings().database_path) as db:
        files = [dict(row) for row in db.execute("SELECT path,language,size_bytes,line_count FROM files WHERE project_id=? ORDER BY path", (project_id,)).fetchall()]
        if not files:
            files = [dict(row) for row in db.execute("SELECT path,language,SUM(length(content)) AS size_bytes,MAX(end_line) AS line_count FROM rag_chunks WHERE project_id=? GROUP BY path,language ORDER BY path", (project_id,)).fetchall()]
        return files

@app.get("/api/projects/{project_id}/files/{file_path:path}")
def file_content(project_id: str, file_path: str) -> dict:
    with db_connection(settings().database_path) as db:
        row = db.execute("SELECT path,language,content,line_count FROM files WHERE project_id=? AND path=?", (project_id, file_path)).fetchone()
        if not row:
            chunks = db.execute("SELECT language,content FROM rag_chunks WHERE project_id=? AND path=? ORDER BY start_line", (project_id, file_path)).fetchall()
            if chunks:
                content = "\n".join(chunk["content"] for chunk in chunks)
                row = {"path": file_path, "language": chunks[0]["language"], "content": content, "line_count": len(content.splitlines())}
    if not row:
        raise HTTPException(404, "File not found in this project.")
    return dict(row)

@app.post("/api/search")
def search(request: SearchRequest) -> dict:
    return {"query": request.query, "results": search_chunks(settings().database_path, request.project_id, request.query, request.limit), "mode": "keyword"}

@app.post("/api/ask")
def ask(request: SearchRequest) -> dict:
    results = search_chunks(settings().database_path, request.project_id, request.query, request.limit)
    status = provider_status(settings().llm_provider, settings().llm_api_key)
    return {"answer": "I found the following evidence. An LLM provider is not configured, so this is search-only mode." if not status.configured else "Evidence retrieved; provider synthesis is ready to connect.", "evidence": results, "mode": "search-only" if not status.configured else "retrieval"}
