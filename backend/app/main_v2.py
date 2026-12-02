import os
import asyncio
import logging
import shutil
import time
from pathlib import Path
from fastapi import APIRouter, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from .config import get_settings
from .services.archive import ImportErrorSafe, extract_zip, temporary_repository
from .services.embeddings import HashEmbeddingProvider, OpenAIEmbeddingProvider
from .services.grounded import LLMConfig, citation_payload, grounded_answer
from .services.rag_store import delete_project, hybrid_search, index_repository
from .services.structure_api import router as structure_router
from .services.impact_api import router as impact_router

logger = logging.getLogger(__name__)

app = FastAPI(title="CodebaseGPT API — Phase 2", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"], allow_headers=["*"])
router = APIRouter(prefix="/api/v2")

class SearchRequest(BaseModel):
    project_id: str
    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=30)
    debug: bool = False

def embedding_provider():
    settings = get_settings()
    if settings.llm_api_key and settings.embedding_provider.lower() == "openai":
        return OpenAIEmbeddingProvider(api_key=settings.llm_api_key, base_url=settings.embedding_base_url or settings.llm_base_url or "https://api.openai.com/v1", model=settings.embedding_model)
    return HashEmbeddingProvider()


def safe_embedding_provider():
    try:
        return embedding_provider()
    except Exception as exc:
        logger.exception("Embedding provider initialization failed")
        raise HTTPException(502, "The embedding provider is unavailable.") from exc

def llm_config():
    settings = get_settings()
    if not settings.llm_api_key or settings.llm_provider.lower() in {"", "none", "disabled"}:
        return None
    return LLMConfig(settings.llm_api_key, settings.llm_base_url or "https://api.openai.com/v1", settings.llm_model or "gpt-4o-mini")

def phase2_db() -> Path:
    return get_settings().data_dir / "codebasegpt.sqlite3"

@router.get("/health")
def health():
    provider = safe_embedding_provider()
    return {"status":"ok", "embedding_provider":provider.name, "embedding_model":provider.model, "llm_configured":llm_config() is not None, "mode":"hybrid"}

@router.post("/index/{project_id}")
async def index(project_id: str, file: UploadFile = File(...)):
    root = temporary_repository()
    try:
        extract_zip(await file.read(), root, get_settings().max_repository_bytes)
        try:
            provider = safe_embedding_provider()
            return await asyncio.to_thread(index_repository, phase2_db(), project_id, Path(file.filename or "repository.zip").stem, f"ZIP upload: {file.filename}", root, get_settings().max_file_bytes, get_settings().max_repository_bytes, provider)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(502, "The embedding provider failed while indexing.") from exc
    except ImportErrorSafe as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        shutil.rmtree(root, ignore_errors=True)

@router.delete("/projects/{project_id}")
def remove_project(project_id: str):
    delete_project(phase2_db(), project_id)
    return {"deleted": project_id}

@router.post("/search")
def search(request: SearchRequest):
    started = time.perf_counter()
    provider = safe_embedding_provider()
    try:
        results = hybrid_search(phase2_db(), request.project_id, request.query, request.limit, provider)
    except Exception as exc:
        logger.exception("Phase 2 retrieval failed for project %s", request.project_id)
        raise HTTPException(502, "The embedding provider failed during retrieval.") from exc
    response = {"query":request.query, "results":citation_payload(results), "mode":"hybrid", "latency_ms":round((time.perf_counter()-started)*1000,2)}
    if request.debug: response["debug"] = {"retrieved_chunks":results, "embedding_provider":provider.name}
    return response


@router.post("/ask")
async def ask(request: SearchRequest):
    started = time.perf_counter(); provider = safe_embedding_provider()
    try:
        results = await asyncio.to_thread(hybrid_search, phase2_db(), request.project_id, request.query, request.limit, provider)
    except Exception as exc:
        logger.exception("Phase 2 retrieval failed for project %s", request.project_id)
        raise HTTPException(502, "The embedding provider failed during retrieval.") from exc
    config = llm_config(); provider_error = None
    answer = "Search-only mode: an LLM provider is not configured. Review the retrieved evidence below."
    if config:
        try: answer = await grounded_answer(request.query, results, config)
        except Exception: provider_error = "The configured answer provider failed; showing retrieval evidence instead."; answer = provider_error
    response = {"answer":answer, "citations":citation_payload(results), "mode":"grounded" if config and not provider_error else "search-only", "latency_ms":round((time.perf_counter()-started)*1000,2)}
    if provider_error: response["provider_error"] = provider_error
    if request.debug: response["debug"] = {"retrieved_chunks":results, "embedding_provider":provider.name}
    return response


app.include_router(router)
app.include_router(structure_router)
app.include_router(impact_router)
