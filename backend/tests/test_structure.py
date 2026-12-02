import sqlite3
from pathlib import Path

import pytest

from app.config import Settings
from app.db import db_connection
from app.services.rag_store import ensure_schema as ensure_rag_schema
from app.services.structure import index_structure, parse_source


FIXTURES = Path(__file__).parent / "fixtures" / "php"

PYTHON_SOURCE = """import helper
from base import Base

class Child(Base):
    def method(self):
        def nested():
            return helper.run()
        return nested()
"""


def test_python_parser_extracts_nested_symbols_imports_calls_and_inheritance():
    result = parse_source("child.py", "Python", PYTHON_SOURCE)
    names = {symbol.qualified_name for symbol in result.symbols}
    relationships = {(item.relationship_type, item.target_name, item.confidence) for item in result.relationships}

    assert result.status == "parsed"
    assert {"Child", "Child.method", "Child.method.nested"} <= names
    assert ("import", "helper", "verified") in relationships
    assert ("inheritance", "Base", "verified") in relationships
    assert ("call", "helper.run", "verified") in relationships
    assert all(symbol.start_line <= symbol.end_line for symbol in result.symbols)


def test_parser_reports_syntax_errors_and_unsupported_languages():
    broken = parse_source("broken.py", "Python", "def broken(:\n  pass")
    unsupported = parse_source("notes.md", "Markdown", "# no symbols")

    assert broken.status == "error"
    assert "syntax error" in (broken.error or "").lower()
    assert unsupported.status == "unsupported"


def test_php_parser_is_explicitly_best_effort():
    source = (FIXTURES / "structure.php").read_text(encoding="utf-8")
    result = parse_source("structure.php", "PHP", source)
    assert result.status == "parsed"
    assert result.parser == "php-best-effort"
    assert {symbol.symbol_name for symbol in result.symbols} >= {"Contract", "TracksCalls", "Controller", "render", "closureExample", "standalone"}
    assert any(item.relationship_type == "import" and item.target_name == "App\\Contracts\\Renderable" for item in result.relationships)
    assert any(item.relationship_type == "inheritance" and item.target_name == "BaseController" for item in result.relationships)
    assert any(item.relationship_type == "implementation" and item.target_name == "Renderable" for item in result.relationships)
    assert all(item.relationship_type and item.evidence for item in result.relationships)
    assert any("anonymous closure" in warning for warning in result.warnings)
    assert any("anonymous class" in warning for warning in result.warnings)
    assert any("dynamic call" in warning for warning in result.warnings)
    assert not any(item.relationship_type == "call" for item in result.relationships)


def test_malformed_php_is_not_marked_as_valid_structure():
    source = (FIXTURES / "malformed.php").read_text(encoding="utf-8")
    result = parse_source("malformed.php", "PHP", source)
    assert result.status == "error"
    assert result.error


def test_structure_index_is_isolated_and_cleans_modified_and_deleted_files(tmp_path: Path):
    db = tmp_path / "structure.sqlite3"
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def old_name():\n    return 1\n", encoding="utf-8")
    (repo / "b.py").write_text("class Removed:\n    pass\n", encoding="utf-8")
    (repo / "broken.py").write_text("def broken(:\n", encoding="utf-8")

    first = index_structure(db, "one", repo, 10000, 100000)
    assert first["symbols"] == 2
    assert first["errors"] == 1

    (repo / "a.py").write_text("def new_name():\n    return 2\n", encoding="utf-8")
    (repo / "b.py").unlink()
    second = index_structure(db, "one", repo, 10000, 100000)
    assert second["symbols"] == 1

    with sqlite3.connect(db) as connection:
        names = {row[0] for row in connection.execute("SELECT qualified_name FROM structure_symbols WHERE project_id=?", ("one",))}
        assert names == {"new_name"}
        assert connection.execute("SELECT COUNT(*) FROM structure_symbols WHERE project_id=? AND file_path=?", ("one", "b.py")).fetchone()[0] == 0

    other = tmp_path / "other"
    other.mkdir()
    (other / "other.py").write_text("def isolated():\n    return 3\n", encoding="utf-8")
    index_structure(db, "two", other, 10000, 100000)
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM structure_symbols WHERE project_id=? AND symbol_name=?", ("one", "isolated")).fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM structure_symbols WHERE project_id=? AND symbol_name=?", ("two", "isolated")).fetchone()[0] == 1


def test_structure_schema_migration_preserves_phase1_and_phase2_data(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    with db_connection(settings.database_path) as db:
        db.execute("INSERT INTO projects(id,name,source,created_at,status) VALUES(?,?,?,?,?)", ("phase1", "Phase 1", "fixture", "2026-01-01", "ready"))
    with sqlite3.connect(settings.database_path) as connection:
        ensure_rag_schema(connection)
        connection.execute("INSERT INTO rag_projects(id,name,source,created_at) VALUES(?,?,?,?)", ("phase2", "Phase 2", "fixture", "2026-01-01"))
        connection.commit()
    with db_connection(settings.database_path) as db:
        ensure_rag_schema(db)
        assert db.execute("SELECT name FROM projects WHERE id='phase1'").fetchone()[0] == "Phase 1"
        assert db.execute("SELECT name FROM rag_projects WHERE id='phase2'").fetchone()[0] == "Phase 2"
