# CodebaseGPT Phase 2

The canonical backend combines the existing Phase 1 API with the Phase 2 RAG API:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main_v2_compat:app --reload --port 8000
```

Use `http://localhost:3000` for the Phase 1 UI and `http://localhost:3000/phase2` for the RAG chat UI. Both use the backend at `http://localhost:8000`.

## Providers

The default `hash` provider is deterministic and lightweight for development/tests; it is not a semantic model. For useful semantic retrieval on Windows, configure an OpenAI-compatible API:

```dotenv
CODEBASEGPT_LLM_PROVIDER=openai
CODEBASEGPT_LLM_API_KEY=your-key
CODEBASEGPT_LLM_BASE_URL=https://api.openai.com/v1
CODEBASEGPT_LLM_MODEL=gpt-4o-mini
CODEBASEGPT_EMBEDDING_PROVIDER=openai
CODEBASEGPT_EMBEDDING_MODEL=text-embedding-3-small
CODEBASEGPT_EMBEDDING_BASE_URL=https://api.openai.com/v1
```

Keys remain backend-only. If no key is configured, indexing and hybrid search use the deterministic fallback and `/api/v2/ask` returns evidence without pretending an LLM answered. If an LLM call fails, retrieval evidence is still returned with `provider_error`.

Embeddings are stored in SQLite with project ID, chunk ID, content hash, provider/model, dimensions, and vector bytes. Re-indexing an unchanged repository reports `embedded: 0`; changed chunks alone are regenerated. `DELETE /api/v2/projects/{project_id}` removes only that project’s RAG rows.

## Debug and evaluation

Pass `debug: true` to `/api/v2/search` or `/api/v2/ask` to see retrieved chunks, RRF scores, retrieval method, embedding provider, and latency. See [backend/evaluation/README.md](backend/evaluation/README.md) and [backend/evaluation/questions.json](backend/evaluation/questions.json) for the 15-question evaluation protocol. No quality metric is claimed until the fixture is indexed and the evaluation is executed.
