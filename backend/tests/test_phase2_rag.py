from pathlib import Path
import sqlite3

from app.services.embeddings import HashEmbeddingProvider
from app.services.grounded import citation_payload
from app.services.indexer import index_repository as index_phase1_repository
from app.services.rag_store import delete_project, hybrid_search, index_repository


def make_repo(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "auth.py").write_text(text, encoding="utf-8")
    return root


def test_embedding_persistence_and_unchanged_reindex(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "def authenticate_user(token):\n    return token is not None\n")
    provider = HashEmbeddingProvider()
    first = index_repository(db, "one", "one", "test", root, 10000, 100000, provider)
    second = index_repository(db, "one", "one", "test", root, 10000, 100000, provider)
    assert first["embedded"] == 1
    assert second["embedded"] == 0


def test_hybrid_search_is_repository_scoped_and_citable(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "def authenticate_user(token):\n    return token is not None\n")
    provider = HashEmbeddingProvider()
    index_repository(db, "one", "one", "test", root, 10000, 100000, provider)
    index_repository(db, "two", "two", "test", root, 10000, 100000, provider)
    results = hybrid_search(db, "one", "authenticate user", 5, provider)
    assert results and all(item["project_id"] == "one" for item in results)
    citations = citation_payload(results)
    assert citations[0]["path"] == "auth.py"
    assert citations[0]["start_line"] == 1


def test_hybrid_search_accepts_fts_punctuation(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "def authenticate_user(token):\n    return token is not None\n")
    provider = HashEmbeddingProvider()
    index_repository(db, "one", "one", "test", root, 10000, 100000, provider)

    results = hybrid_search(db, "one", "How does authenticate_user work?", 5, provider)

    assert results and results[0]["path"] == "auth.py"


def test_hybrid_search_falls_back_to_keyword_results_without_embeddings(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "def authenticate_user(token):\n    return token is not None\n")
    provider = HashEmbeddingProvider()
    index_repository(db, "one", "one", "test", root, 10000, 100000, provider)
    with sqlite3.connect(db) as connection:
        connection.execute("DELETE FROM rag_embeddings WHERE project_id=?", ("one",))

    results = hybrid_search(db, "one", "authenticate_user?", 5, provider)

    assert results and results[0]["retrieval_method"] == "keyword"


def test_phase1_project_is_backfilled_for_phase2_search(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "PRICING = {'basic': 10}\n\ndef get_pricing():\n    return PRICING\n")
    project = index_phase1_repository(db, root, "ShopSmart", "test", 10000, 100000)

    results = hybrid_search(db, project["id"], "pricing", 5, HashEmbeddingProvider())

    assert results and results[0]["path"] == "auth.py"
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(1) FROM rag_chunks WHERE project_id=?", (project["id"],)).fetchone()[0] == project["chunk_count"]
        assert connection.execute("SELECT provider,model,dimensions FROM rag_embeddings WHERE project_id=?", (project["id"],)).fetchone() == ("hash", "hash-v1", 128)


def test_delete_project_removes_only_selected_index(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "def hello():\n    return 'world'\n")
    provider = HashEmbeddingProvider()
    index_repository(db, "one", "one", "test", root, 10000, 100000, provider)
    index_repository(db, "two", "two", "test", root, 10000, 100000, provider)
    delete_project(db, "one")
    assert hybrid_search(db, "one", "hello", 5, provider) == []
    assert hybrid_search(db, "two", "hello", 5, provider)


def test_reindex_removes_deleted_files_and_reuses_unchanged_embeddings(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = tmp_path / "repo"
    root.mkdir()
    (root / "keep.py").write_text("def keep():\n    return True\n", encoding="utf-8")
    (root / "remove.py").write_text("def remove():\n    return True\n", encoding="utf-8")
    provider = HashEmbeddingProvider()

    first = index_repository(db, "one", "one", "test", root, 10000, 100000, provider)
    (root / "remove.py").unlink()
    second = index_repository(db, "one", "one", "test", root, 10000, 100000, provider)

    assert first["embedded"] == 2
    assert second["embedded"] == 0
    assert all(item["path"] == "keep.py" for item in hybrid_search(db, "one", "keep", 5, provider))
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM rag_chunks WHERE project_id=? AND path=?", ("one", "remove.py")).fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM rag_embeddings WHERE project_id=?", ("one",)).fetchone()[0] == 1


def test_failed_embedding_rolls_back_repository_changes(tmp_path):
    db = tmp_path / "db.sqlite3"
    root = make_repo(tmp_path, "def authenticate_user(token):\n    return token is not None\n")

    class FailingProvider(HashEmbeddingProvider):
        async def embed(self, texts):
            raise RuntimeError("provider unavailable")

    try:
        index_repository(db, "one", "one", "test", root, 10000, 100000, FailingProvider())
    except RuntimeError:
        pass
    else:
        raise AssertionError("failing provider should abort indexing")

    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM rag_projects").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM rag_chunks").fetchone()[0] == 0
