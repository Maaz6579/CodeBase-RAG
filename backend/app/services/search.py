from pathlib import Path
from ..db import db_connection

def search_chunks(db_path: Path, project_id: str, query: str, limit: int = 8) -> list[dict]:
    safe_query = " ".join(part for part in query.replace('"', "").split() if part)
    if not safe_query:
        return []
    with db_connection(db_path) as db:
        rows = db.execute("SELECT c.id,c.path,c.language,c.start_line,c.end_line,c.content,c.symbol,bm25(chunk_search) AS score FROM chunk_search JOIN chunks c ON c.id=chunk_search.rowid WHERE chunk_search MATCH ? AND c.project_id=? ORDER BY score LIMIT ?", (safe_query, project_id, limit)).fetchall()
    return [dict(row) for row in rows]

