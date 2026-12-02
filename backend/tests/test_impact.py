import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main_v2_compat import app
from app.services.impact import analyze_impact, validate_evidence_ids
from app.services.rag_store import ensure_schema
from app.services.structure import index_structure
from app.services import impact_api, structure_api
from app.services.structure import parse_source


def make_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"; root.mkdir()
    (root / "leaf.py").write_text("def leaf():\n    return 1\n\ndef solo():\n    return 2\n", encoding="utf-8")
    (root / "middle.py").write_text("from leaf import leaf\ndef middle():\n    return leaf()\n", encoding="utf-8")
    (root / "top.py").write_text("from middle import middle\ndef top():\n    return middle()\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_leaf.py").write_text("from leaf import leaf\ndef test_leaf():\n    leaf()\n\ndef test_leaf_again():\n    leaf()\n", encoding="utf-8")
    return root


def setup_db(tmp_path: Path):
    db_path = tmp_path / "impact.sqlite3"; root = make_repo(tmp_path)
    connection = sqlite3.connect(db_path); connection.row_factory = sqlite3.Row; ensure_schema(connection)
    connection.execute("INSERT INTO rag_projects VALUES(?,?,?,?)", ("repo-one", "Repo", "fixture", "now")); connection.commit(); connection.close()
    index_structure(db_path, "repo-one", root, 100000, 1000000)
    connection = sqlite3.connect(db_path); connection.row_factory = sqlite3.Row
    return db_path, root, connection


def test_structural_impact_has_direct_transitive_evidence_and_depth_limit(tmp_path):
    _, _, db = setup_db(tmp_path)
    leaf = db.execute("SELECT id FROM structure_symbols WHERE project_id=? AND symbol_name='leaf'", ("repo-one",)).fetchone()[0]
    result = analyze_impact(db, "repo-one", symbol_id=leaf, depth=2, limit=20, include_snippets=False)
    assert {item["symbol"]["symbol_name"] for item in result["results"]} >= {"middle", "test_leaf"}
    assert all(item["symbol"]["id"] != leaf for item in result["results"])
    assert all(item["label"] == ("Directly connected" if item["path_length"] == 1 else "Indirect dependency") for item in result["results"])
    assert result["summary"]["direct"] + result["summary"]["indirect"] == result["summary"]["relationships"]
    assert all(item["id"].startswith("E") for item in result["evidence"])
    assert all(item["relationship_type"] in {"call", "import"} for item in result["results"])
    assert max((path["length"] for path in result["paths"]), default=0) <= 2
    shallow = analyze_impact(db, "repo-one", symbol_id=leaf, depth=1, limit=20, include_snippets=False)
    assert all(item["path_length"] == 1 for item in shallow["results"])
    test_paths = [item["file_path"].replace("\\", "/").casefold() for item in result["suggested_tests"]]
    assert len(test_paths) == len(set(test_paths))
    db.close()


def test_isolated_target_returns_empty_evidence(tmp_path):
    _, _, db = setup_db(tmp_path)
    solo = db.execute("SELECT id FROM structure_symbols WHERE project_id=? AND symbol_name='solo'", ("repo-one",)).fetchone()[0]
    result = analyze_impact(db, "repo-one", symbol_id=solo, depth=2, limit=20, include_snippets=False)
    assert result["results"] == []
    assert result["evidence"] == []
    assert result["summary"] == {"direct": 0, "indirect": 0, "relationships": 0}
    db.close()


def test_imports_are_labeled_separately_from_calls_and_php_uncertainty_is_preserved(tmp_path):
    _, _, db = setup_db(tmp_path)
    assert db.execute("SELECT COUNT(*) FROM structure_relationships WHERE project_id=? AND relationship_type='import'", ("repo-one",)).fetchone()[0] > 0
    php_result = parse_source("a.php", "PHP", "<?php\nclass A { function run() {} }\n")
    assert php_result.parser == "php-best-effort"
    assert all(item.confidence == "best-effort" for item in php_result.relationships)
    db.close()


def test_paths_and_evidence_validation_are_safe(tmp_path):
    _, _, db = setup_db(tmp_path)
    with pytest.raises(ValueError): analyze_impact(db, "repo-one", file_path="../secret.py")
    with pytest.raises(LookupError): analyze_impact(db, "repo-one", symbol_id=999999)
    text, invalid = validate_evidence_ids("Observed [E1] and invented [E99].", {"E1"})
    assert text and invalid == ["E99"]
    db.close()


def test_impact_api_returns_structural_analysis_and_enforces_repository_scope(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, llm_provider="none", llm_api_key=None)
    root = make_repo(tmp_path)
    connection = sqlite3.connect(settings.database_path); connection.row_factory = sqlite3.Row; ensure_schema(connection)
    connection.execute("INSERT INTO rag_projects VALUES(?,?,?,?)", ("repo-one", "Repo", "fixture", "now")); connection.commit(); connection.close()
    index_structure(settings.database_path, "repo-one", root, 100000, 1000000)
    monkeypatch.setattr(impact_api, "get_settings", lambda: settings)
    monkeypatch.setattr(structure_api, "get_settings", lambda: settings)
    with TestClient(app) as client:
        symbol = client.get("/api/v2/projects/repo-one/symbols?q=leaf").json()["items"][0]["id"]
        response = client.post("/api/v2/projects/repo-one/impact", json={"symbol_id": symbol, "depth": 1})
        assert response.status_code == 200
        body = response.json(); assert body["mode"] == "structural"; assert body["analysis_id"]
        saved = client.get(f"/api/v2/projects/repo-one/impact/{body['analysis_id']}")
        assert saved.status_code == 200 and saved.json()["project_id"] == "repo-one"
        assert client.get(f"/api/v2/projects/other/impact/{body['analysis_id']}").status_code == 404


def test_impact_explanation_prompt_identifies_selected_target(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, llm_provider="openai", llm_api_key="test-key", llm_model="test-model")
    root = make_repo(tmp_path)
    connection = sqlite3.connect(settings.database_path); connection.row_factory = sqlite3.Row; ensure_schema(connection)
    connection.execute("INSERT INTO rag_projects VALUES(?,?,?,?)", ("repo-one", "Repo", "fixture", "now")); connection.commit(); connection.close()
    index_structure(settings.database_path, "repo-one", root, 100000, 1000000)
    monkeypatch.setattr(impact_api, "get_settings", lambda: settings)
    captured = {}

    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": "Changing leaf could affect callers [E1]."}}]}

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs): captured["payload"] = kwargs["json"]; return FakeResponse()

    monkeypatch.setattr(impact_api.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    db = sqlite3.connect(settings.database_path); db.row_factory = sqlite3.Row
    leaf = db.execute("SELECT id FROM structure_symbols WHERE project_id=? AND symbol_name='leaf'", ("repo-one",)).fetchone()[0]
    result = analyze_impact(db, "repo-one", symbol_id=leaf, depth=1, limit=20, include_snippets=False)
    db.close()
    explanation, invalid, provider_error = __import__("asyncio").run(impact_api._explain("What changes?", result))
    prompt = captured["payload"]["messages"][1]["content"]
    assert "Selected target: leaf" in prompt
    assert "do not substitute another symbol as the target" in prompt
    assert explanation and invalid == [] and provider_error is None
