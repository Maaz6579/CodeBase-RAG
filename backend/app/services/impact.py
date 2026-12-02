"""Deterministic, evidence-backed impact analysis.

This module deliberately treats imports as file/module relationships, not proof
of a call. Scores are ranking hints, never probabilities.
"""

import hashlib
import json
import re
import sqlite3
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import PurePosixPath
from pathlib import Path


IMPACT_SCHEMA = """
CREATE TABLE IF NOT EXISTS impact_analyses (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_ref TEXT NOT NULL,
    request_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_impact_analyses_project ON impact_analyses(project_id, created_at);
"""


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(IMPACT_SCHEMA)


def validate_relative_path(value: str) -> str:
    if not value or "\x00" in value or "\\" in value:
        raise ValueError("File paths must be repository-relative POSIX paths.")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("File path must remain inside the repository.")
    return path.as_posix()


def _snippet(db: sqlite3.Connection, project_id: str, path: str, start: int, end: int, limit: int = 1800) -> str:
    row = db.execute(
        "SELECT content FROM rag_chunks WHERE project_id=? AND path=? AND start_line<=? AND end_line>=? ORDER BY start_line LIMIT 1",
        (project_id, path, start, end),
    ).fetchone()
    if not row:
        return ""
    return str(row["content"] or "")[:limit]


def _relationship(row: sqlite3.Row, direct: bool, path_length: int) -> dict:
    relationship_type = row["relationship_type"]
    label = "Directly connected" if direct else ("Indirect dependency" if path_length > 1 else "Potentially affected")
    confidence = row["confidence"] or "unknown"
    factors = ["direct relationship" if direct else f"path length {path_length}", f"relationship={relationship_type}", f"confidence={confidence}"]
    score = (6 if direct else 3) + (2 if relationship_type in {"call", "inheritance", "implementation", "trait_use"} else 1) + (2 if confidence == "verified" else 1 if confidence == "best-effort" else 0) - max(0, path_length - 1)
    return {
        "relationship_id": row["id"], "symbol_id": row["source_symbol_id"],
        "file_path": row["source_file_path"], "target_name": row["target_name"],
        "relationship_type": relationship_type, "source_line": row["source_line"],
        "evidence": row["evidence"] or f"{row['source_file_path']}:{row['source_line']}",
        "confidence": confidence, "label": label, "score": score, "factors": factors,
    }


def _node(db: sqlite3.Connection, project_id: str, symbol_id: int | None, file_path: str | None, target_name: str = "") -> dict:
    if symbol_id is not None:
        row = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,start_line,end_line,metadata FROM structure_symbols WHERE project_id=? AND id=?", (project_id, symbol_id)).fetchone()
        if row:
            return {**dict(row), "metadata": json.loads(row["metadata"] or "{}")}
    return {"id": None, "file_path": file_path, "qualified_name": target_name or file_path, "symbol_name": target_name or file_path, "symbol_type": "file", "start_line": 1, "end_line": 1, "metadata": {}}


def analyze_impact(db: sqlite3.Connection, project_id: str, *, symbol_id: int | None = None, file_path: str | None = None, target: str | None = None, depth: int = 2, limit: int = 50, include_snippets: bool = True) -> dict:
    depth = max(1, min(depth, 5)); limit = max(1, min(limit, 100))
    target_row = None
    if symbol_id is not None:
        target_row = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,start_line,end_line,metadata FROM structure_symbols WHERE project_id=? AND id=?", (project_id, symbol_id)).fetchone()
        if not target_row:
            raise LookupError("Symbol not found in this repository.")
        target_kind, target_ref = "symbol", str(symbol_id)
        target_files = {target_row["file_path"]}
    elif file_path:
        file_path = validate_relative_path(file_path)
        if not db.execute("SELECT 1 FROM structure_files WHERE project_id=? AND path=?", (project_id, file_path)).fetchone():
            raise LookupError("File not found in this repository.")
        target_kind, target_ref, target_files = "file", file_path, {file_path}
    elif target:
        target_row = db.execute("SELECT id,file_path,qualified_name,symbol_name,symbol_type,start_line,end_line,metadata FROM structure_symbols WHERE project_id=? AND (qualified_name=? OR symbol_name=?) ORDER BY id LIMIT 1", (project_id, target, target)).fetchone()
        if not target_row:
            raise LookupError("Symbol target not found in this repository.")
        symbol_id = target_row["id"]; target_kind, target_ref = "symbol", str(symbol_id); target_files = {target_row["file_path"]}
    else:
        raise ValueError("Provide symbol_id, file_path, or target.")

    rows = db.execute("SELECT id,source_symbol_id,target_symbol_id,source_file_path,target_file_path,target_name,relationship_type,source_line,evidence,confidence FROM structure_relationships WHERE project_id=?", (project_id,)).fetchall()
    by_source = defaultdict(list); by_target = defaultdict(list)
    for row in rows:
        if row["source_symbol_id"] is not None: by_source[row["source_symbol_id"]].append(row)
        if row["target_symbol_id"] is not None: by_target[row["target_symbol_id"]].append(row)

    seeds = [symbol_id] if symbol_id else [r["id"] for r in db.execute("SELECT id FROM structure_symbols WHERE project_id=? AND file_path=?", (project_id, next(iter(target_files))))]
    impacted = {}
    paths = []
    if file_path:
        for row in rows:
            direction = None
            next_id = None
            if row["source_file_path"] in target_files:
                direction, next_id = "dependency", row["target_symbol_id"]
            elif row["target_file_path"] in target_files:
                direction, next_id = "dependent", row["source_symbol_id"]
            if not direction:
                continue
            item = _relationship(row, True, 1)
            item["direction"] = direction; item["path_length"] = 1
            item["symbol"] = _node(db, project_id, next_id, row["target_file_path"] or row["source_file_path"], row["target_name"])
            if include_snippets:
                item["snippet"] = _snippet(db, project_id, item["symbol"]["file_path"], item["symbol"]["start_line"], item["symbol"]["end_line"])
            key = next_id or f"file:{item['file_path']}:{row['target_name']}"
            impacted[key] = item
            paths.append({"relationship_id": row["id"], "direction": direction, "length": 1, "nodes": [item["file_path"], item["symbol"].get("id")], "relationship_type": row["relationship_type"], "evidence": item["evidence"]})
    seed_ids = {seed for seed in seeds if seed is not None}
    queue = deque((seed, 0, [seed]) for seed in seeds if seed is not None)
    seen = {(seed, 0) for seed in seed_ids}
    while queue and len(impacted) < limit:
        current, distance, symbol_path = queue.popleft()
        if distance >= depth: continue
        outgoing = by_source.get(current, [])
        incoming = by_target.get(current, [])
        for row, direction in [(r, "dependency") for r in outgoing] + [(r, "dependent") for r in incoming]:
            next_id = row["target_symbol_id"] if direction == "dependency" else row["source_symbol_id"]
            if next_id is None: continue
            if next_id in seed_ids: continue
            next_distance = distance + 1
            item = _relationship(row, next_distance == 1, next_distance)
            item["direction"] = direction; item["path_length"] = next_distance
            target_node = _node(db, project_id, next_id, row["target_file_path"] or row["source_file_path"], row["target_name"])
            item["symbol"] = target_node
            if include_snippets: item["snippet"] = _snippet(db, project_id, target_node["file_path"], target_node["start_line"], target_node["end_line"])
            key = next_id
            if key not in impacted or item["score"] > impacted[key]["score"]:
                impacted[key] = item
            if next_id not in symbol_path and (next_id, next_distance) not in seen:
                seen.add((next_id, next_distance)); queue.append((next_id, next_distance, [*symbol_path, next_id]))
            paths.append({"relationship_id": row["id"], "direction": direction, "length": next_distance, "nodes": [*symbol_path, next_id], "relationship_type": row["relationship_type"], "evidence": row["evidence"] or f"{row['source_file_path']}:{row['source_line']}"})

    results = sorted(impacted.values(), key=lambda item: (-item["score"], item["file_path"] or "", item["source_line"]))[:limit]
    suggestions = []
    suggested_paths = set()
    for item in results:
        path = item["file_path"] or ""
        if re.search(r"(^|/)(tests?|specs?)(/|$)|(^|/)test_|_test\.", path, re.I):
            normalized_path = path.replace("\\", "/").rstrip("/").casefold()
            if normalized_path in suggested_paths: continue
            suggested_paths.add(normalized_path)
            suggestions.append({"file_path": path, "reason": "The file is connected by indexed relationships and matches a test-file naming convention.", "evidence": item["evidence"]})
    evidence = []
    evidence_ids = {}
    for index, item in enumerate(results, 1):
        evidence_key = (item["file_path"], item["source_line"], item["relationship_type"], item["evidence"], item.get("snippet", ""))
        if evidence_key not in evidence_ids:
            evidence_ids[evidence_key] = f"E{len(evidence) + 1}"
            evidence.append({"id": evidence_ids[evidence_key], "file_path": item["file_path"], "line": item["source_line"], "relationship_type": item["relationship_type"], "confidence": item["confidence"], "text": item["evidence"], "snippet": item.get("snippet", "")})
        item["evidence_id"] = evidence_ids[evidence_key]
    target = _node(db, project_id, target_row["id"] if target_row else None, next(iter(target_files)), target or "")
    return {"project_id": project_id, "target": target, "target_type": target_kind, "depth": depth, "results": results, "paths": paths[:limit * 3], "evidence": evidence, "suggested_tests": suggestions[:20], "summary": {"direct": sum(x["path_length"] == 1 for x in results), "indirect": sum(x["path_length"] > 1 for x in results), "relationships": len(results)}, "mode": "structural", "uncertainty": "Relationships are parser evidence and ranking heuristics, not guarantees of breakage."}


def analysis_id(project_id: str, request: dict) -> str:
    return hashlib.sha256(json.dumps({"project_id": project_id, **request}, sort_keys=True).encode()).hexdigest()[:24]


def save_analysis(db: sqlite3.Connection, analysis_id_value: str, project_id: str, request: dict, result: dict) -> None:
    ensure_schema(db)
    db.execute("INSERT OR REPLACE INTO impact_analyses VALUES(?,?,?,?,?,?,?)", (analysis_id_value, project_id, result["target_type"], str(result["target"].get("id") or result["target"].get("file_path")), json.dumps(request), json.dumps(result), datetime.now(timezone.utc).isoformat()))
    db.commit()


def validate_evidence_ids(text: str, evidence_ids: set[str]) -> tuple[str, list[str]]:
    refs = set(re.findall(r"\bE\d+\b", text or ""))
    invalid = sorted(refs - evidence_ids)
    return text or "", invalid
