import io
import logging
import zipfile

from fastapi.testclient import TestClient

from app import main, main_v2
from app.config import Settings
from app.db import db_connection
from app.main_v2_compat import app
from app.services import structure_api


def repository_zip(*files: tuple[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files:
            archive.writestr(path, content)
    return buffer.getvalue()


def test_canonical_api_supports_phase1_and_phase2(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)

    with TestClient(app) as client:
        archive = repository_zip(("auth.py", "def authenticate_user(token):\n    return token is not None\n"))
        imported = client.post("/api/import/zip", files={"file": ("repo.zip", archive, "application/zip")})
        assert imported.status_code == 200
        project = imported.json()

        projects = client.get("/api/projects")
        assert projects.status_code == 200
        assert projects.json()[0]["id"] == project["id"]
        assert {"id", "name", "status", "file_count", "chunk_count"} <= projects.json()[0].keys()

        search = client.post("/api/search", json={"project_id": project["id"], "query": "authenticate_user"})
        assert search.status_code == 200
        assert search.json()["results"][0]["path"] == "auth.py"
        phase2_search = client.post("/api/v2/search", json={"project_id": project["id"], "query": "authenticate_user"})
        assert phase2_search.status_code == 200
        assert phase2_search.json()["results"][0]["path"] == "auth.py"

        file_response = client.get(f"/api/projects/{project['id']}/files/auth.py")
        assert file_response.status_code == 200
        assert "authenticate_user" in file_response.json()["content"]

        summary = client.get(f"/api/v2/projects/{project['id']}/structure/summary")
        assert summary.status_code == 200
        assert summary.json()["symbols"] == 1
        symbol_query = client.get(f"/api/v2/projects/{project['id']}/symbols?q=authenticate_user")
        assert symbol_query.status_code == 200
        assert symbol_query.json()["items"][0]["symbol_name"] == "authenticate_user"
        file_query = client.get(f"/api/v2/projects/{project['id']}/symbols?q=auth.py")
        assert file_query.status_code == 200
        assert file_query.json()["items"][0]["file_path"] == "auth.py"
        empty_query = client.get(f"/api/v2/projects/{project['id']}/symbols?q=does-not-exist")
        assert empty_query.status_code == 200
        assert empty_query.json()["items"] == []
        graph = client.get(f"/api/v2/projects/{project['id']}/graph?limit=50")
        assert graph.status_code == 200
        assert {"nodes", "edges", "project_id"} <= graph.json().keys()
        symbol_id = client.get(f"/api/v2/projects/{project['id']}/symbols?limit=10").json()["items"][0]["id"]
        assert client.get(f"/api/v2/projects/{project['id']}/symbols/{symbol_id}").status_code == 200
        php_archive = repository_zip(("index.php", "<?php\nnamespace Demo;\nclass Controller {\n  function index() {}\n}\n"))
        refreshed = client.post(f"/api/v2/projects/{project['id']}/structure/refresh", files={"file": ("php.zip", php_archive, "application/zip")})
        assert refreshed.status_code == 200
        assert refreshed.json()["project_id"] == project["id"]
        assert client.get(f"/api/v2/projects/{project['id']}/structure/summary").json()["symbols"] == 2
        assert len([item for item in client.get("/api/projects").json() if item["id"] == project["id"]]) == 1

        assert client.get("/api/v2/health").status_code == 200
        rag_archive = repository_zip(("rag.py", "def answer():\n    return 'evidence'\n"))
        indexed = client.post("/api/v2/index/rag-one", files={"file": ("rag.zip", rag_archive, "application/zip")})
        assert indexed.status_code == 200
        rag_search = client.post("/api/v2/search", json={"project_id": "rag-one", "query": "answer"})
        assert rag_search.status_code == 200
        assert rag_search.json()["results"][0]["path"] == "rag.py"
        rag_ask = client.post("/api/v2/ask", json={"project_id": "rag-one", "query": "How does answer() work?"})
        assert rag_ask.status_code == 200
        assert rag_ask.json()["citations"][0]["path"] == "rag.py"
        assert any(item["id"] == "rag-one" for item in client.get("/api/projects").json())
        assert client.get("/api/projects/rag-one/files").json()[0]["path"] == "rag.py"
        assert "answer" in client.get("/api/projects/rag-one/files/rag.py").json()["content"]


def test_canonical_api_rejects_invalid_archives(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)

    with TestClient(app) as client:
        response = client.post("/api/import/zip", files={"file": ("bad.zip", b"not a zip", "application/zip")})
        assert response.status_code == 400


def test_database_initialization_preserves_existing_phase1_projects(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path)
    with db_connection(settings.database_path) as connection:
        connection.execute("INSERT INTO projects(id,name,source,created_at,status) VALUES(?,?,?,?,?)", ("existing", "Existing", "fixture", "2026-01-01T00:00:00+00:00", "ready"))
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)

    with TestClient(app) as client:
        response = client.get("/api/projects")
        assert response.status_code == 200
        assert response.json()[0]["id"] == "existing"


def test_embedding_provider_failure_returns_useful_error(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "embedding_provider", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    with TestClient(app) as client:
        response = client.get("/api/v2/health")
        assert response.status_code == 502
        assert response.json()["detail"] == "The embedding provider is unavailable."


def test_ask_provider_failure_returns_meaningful_error_and_logs_cause(monkeypatch, tmp_path, caplog):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)

    class FailingProvider:
        name = "test"
        model = "failing"

        async def embed(self, texts):
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(main_v2, "embedding_provider", lambda: FailingProvider())
    with caplog.at_level(logging.ERROR, logger=main_v2.__name__):
        with TestClient(app) as client:
            response = client.post("/api/v2/ask", json={"project_id": "one", "query": "hello?"})

    assert response.status_code == 502
    assert response.json()["detail"] == "The embedding provider failed during retrieval."
    assert "Phase 2 retrieval failed for project one" in caplog.text
    assert "provider unavailable" in caplog.text


def test_structure_api_reports_missing_repository_and_symbol(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main_v2, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)

    with TestClient(app) as client:
        assert client.get("/api/v2/projects/missing/graph").status_code == 404
        assert client.get("/api/v2/projects/missing/symbols/1").status_code == 404
