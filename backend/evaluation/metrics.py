from statistics import mean

def recall_at_k(rows: list[dict], k: int = 5) -> float:
    return mean(bool(set(row.get("expected_paths", [])) & set(row.get("retrieved_paths", [])[:k])) for row in rows) if rows else 0.0

def mean_reciprocal_rank(rows: list[dict]) -> float:
    values=[]
    for row in rows:
        expected=set(row.get("expected_paths", [])); rank=next((i for i,path in enumerate(row.get("retrieved_paths", []),1) if path in expected),0)
        values.append(1/rank if rank else 0)
    return mean(values) if values else 0.0

def citation_file_line_correct(citations: list[dict], source_files: dict[str, list[str]]) -> float:
    if not citations: return 0.0
    correct=0
    for citation in citations:
        lines=source_files.get(citation["path"],[]); start=citation["start_line"]; end=citation["end_line"]
        correct += bool(lines and 1 <= start <= end <= len(lines))
    return correct/len(citations)
