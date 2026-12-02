# CodebaseGPT — Phase 1

CodebaseGPT is a local-first developer tool for importing a repository, indexing safe source files, searching implementation details, and reviewing evidence with file and line references. Phase 1 uses Next.js + TypeScript for the UI, FastAPI + Python for the API, and SQLite FTS5 for keyword retrieval.

Phase 3 adds Code Intelligence at `/code-intelligence`: Python AST-backed symbols, imports, calls, inheritance, structure summaries, and an interactive repository graph. PHP, JavaScript, TypeScript, Java, Go, Rust, C#, and C/C++ receive conservative best-effort declaration/import extraction; Python call relationships are the verified relationship type. Syntax failures are retained as parse errors and do not block the rest of indexing.

## Windows setup

Open two PowerShell terminals in the project folder.

```powershell
# Terminal 1 — backend
cd backend
..\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main_v2_compat:app --reload --port 8000
```

```powershell
# Terminal 2 — frontend
cd frontend
npm install
npm run dev
```

Open http://localhost:3000 for Phase 1 or http://localhost:3000/phase2 for Phase 2. Both use http://localhost:8000. Node.js 20+ and Python 3.11+ are recommended. If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

## What works immediately

- ZIP repository upload with archive traversal checks and configurable compressed/uncompressed size limits.
- Public GitHub repository import through the GitHub archive endpoint. Private repositories and authenticated downloads are not supported.
- `.gitignore` handling plus exclusions for VCS metadata, dependencies, build output, caches, binaries, lockfiles, and unsupported extensions.
- Language detection, source-relative paths, file metadata, overlapping line-based chunks, SQLite persistence, and FTS5 keyword search.
- File explorer, line-numbered code viewer, evidence panel, loading/error/empty states, and responsive dark developer UI.
- Search-only question mode when no AI provider is configured. The API never fabricates citations; each result comes from an indexed chunk.
- Structure indexing runs alongside ZIP/GitHub imports and Phase 2 indexing. Use Code Intelligence to select a repository, search symbols, inspect source locations, limit graph size, and refresh structure from a ZIP without regenerating embeddings.

## AI providers

The backend has a provider status abstraction and keeps provider settings server-side. Phase 1 intentionally ships a reliable search-only mode. Set `CODEBASEGPT_LLM_PROVIDER` and `CODEBASEGPT_LLM_API_KEY` in `backend/.env` when wiring an approved provider implementation; no key is required to use import and search.

## Tests

```powershell
cd backend
..\.venv\Scripts\Activate.ps1
pytest
```

The suite uses temporary databases for structure and API tests. The application database is never used as a test fixture.

Tests cover source line locations and unsafe ZIP paths. The SQLite schema is initialized automatically at `backend/data/codebasegpt.sqlite3` on first API use.

## Phase 4 impact analysis

The `/impact-analysis` page analyzes a selected repository symbol or relative file path using the existing indexed structure relationships. It reports direct and indirect connections, bounded dependency paths, relationship types, parser confidence, source locations, evidence IDs, and suggested test files. Scores are transparent ranking hints rather than probabilities. Imports are not treated as proof of a function call, and PHP relationships remain best-effort.

Impact analysis works without an LLM. If `CODEBASEGPT_LLM_PROVIDER`, `CODEBASEGPT_LLM_API_KEY`, `CODEBASEGPT_LLM_BASE_URL`, and `CODEBASEGPT_LLM_MODEL` are configured, the backend may add a grounded explanation using only the supplied evidence. Provider failures preserve the structural result.

The canonical backend entrypoint remains `app.main_v2_compat:app`; the frontend defaults to `http://localhost:8000` and can be changed with `NEXT_PUBLIC_API_URL`. Start the feature with the same Windows commands above, then open `http://localhost:3000/impact-analysis`.
