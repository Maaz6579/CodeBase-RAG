"""Runnable Phase 2 entrypoint. Use this when starting the upgraded API."""
import asyncio
import shutil
import time
from pathlib import Path
from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from .config import get_settings
from .services.archive import ImportErrorSafe, extract_zip, temporary_repository
from .services.embeddings import HashEmbeddingProvider
from .services.grounded import citation_payload
from .services.rag_store import delete_project, hybrid_search, index_repository

app = FastAPI(title="CodebaseGPT API — Phase 2", version="2.0.1")

class SearchRequest(BaseModel):
    project_id: str
    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=30)
    debug: bool = False

def db_path(): return get_settings().data_dir / "codebasegpt.sqlite3"
def provider(): return HashEmbeddingProvider()

@app.post("/api/v2/index/{project_id}")
async def index(project_id: str, file: UploadFile = File(...)):
    root = temporary_repository()
    try:
        extract_zip(await file.read(), root, get_settings().max_repository_bytes)
        return await asyncio.to_thread(index_repository, db_path(), project_id, Path(file.filename or "repository.zip").stem, f"ZIP upload: {file.filename}", root, get_settings().max_file_bytes, get_settings().max_repository_bytes, provider())
    except ImportErrorSafe as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        shutil.rmtree(root, ignore_errors=True)

@app.delete("/api/v2/projects/{project_id}")
def remove(project_id: str): delete_project(db_path(), project_id); return {"deleted": project_id}

@app.post("/api/v2/search")
def search(request: SearchRequest):
    started=time.perf_counter(); results=hybrid_search(db_path(),request.project_id,request.query,request.limit,provider()); response={"query":request.query,"results":citation_payload(results),"mode":"hybrid","latency_ms":round((time.perf_counter()-started)*1000,2)}
    if request.debug: response["debug"]={"retrieved_chunks":results,"embedding_provider":"hash"}
    return response
