import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..db import db_connection
from .chunker import chunk_source
from .ignore import build_spec, detect_language, should_index
from .structure import index_structure

def index_repository(db_path: Path, root: Path, name: str, source: str, max_file_bytes: int, max_repo_bytes: int) -> dict:
    project_id = uuid.uuid4().hex[:12]
    file_count = chunk_count = total_bytes = 0
    with db_connection(db_path) as db:
        db.execute("INSERT INTO projects(id,name,source,created_at,status) VALUES(?,?,?,?,?)", (project_id, name, source, datetime.now(timezone.utc).isoformat(), "indexing"))
        spec = build_spec(root)
        for path in sorted(p for p in root.rglob("*") if p.is_file() and should_index(root, p, spec)):
            size = path.stat().st_size
            if size > max_file_bytes or total_bytes + size > max_repo_bytes:
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
            relative = path.relative_to(root).as_posix()
            language = detect_language(path) or "Text"
            file_id = db.execute("INSERT INTO files(project_id,path,language,size_bytes,line_count,content) VALUES(?,?,?,?,?,?)", (project_id, relative, language, size, len(content.splitlines()), content)).lastrowid
            for chunk in chunk_source(content):
                chunk_id = db.execute("INSERT INTO chunks(project_id,file_id,path,language,start_line,end_line,content,symbol) VALUES(?,?,?,?,?,?,?,?)", (project_id, file_id, relative, language, chunk.start_line, chunk.end_line, chunk.content, chunk.symbol)).lastrowid
                db.execute("INSERT INTO chunk_search(rowid,content,path,language,symbol) VALUES(?,?,?,?,?)", (chunk_id, chunk.content, relative, language, chunk.symbol or ""))
                chunk_count += 1
            file_count += 1
            total_bytes += size
        db.execute("UPDATE projects SET status='ready',file_count=?,chunk_count=?,total_bytes=? WHERE id=?", (file_count, chunk_count, total_bytes, project_id))
    structure = index_structure(db_path, project_id, root, max_file_bytes, max_repo_bytes)
    return {"id": project_id, "name": name, "source": source, "status": "ready", "file_count": file_count, "chunk_count": chunk_count, "total_bytes": total_bytes, "structure": structure}
