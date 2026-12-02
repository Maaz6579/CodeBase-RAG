from dataclasses import dataclass
import re

@dataclass(frozen=True)
class CodeChunk:
    start_line: int
    end_line: int
    content: str
    symbol: str | None = None

SYMBOL_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class|function|interface|type|struct|func|fn|public\s+class)\s+([A-Za-z_$][\w$]*)")

def chunk_source(source: str, chunk_lines: int = 80, overlap: int = 12) -> list[CodeChunk]:
    lines = source.splitlines()
    chunks: list[CodeChunk] = []
    start = 0
    while start < len(lines):
        end = min(len(lines), start + chunk_lines)
        segment = lines[start:end]
        symbols = [match.group(1) for line in segment if (match := SYMBOL_RE.match(line))]
        chunks.append(CodeChunk(start + 1, end, "\n".join(segment), symbols[0] if symbols else None))
        if end == len(lines):
            break
        start = max(start + 1, end - overlap)
    return chunks

