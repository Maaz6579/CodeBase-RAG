"""Language-aware code structure extraction and SQLite persistence.

Python extraction uses the standard-library AST and is marked as verified. Other
supported text languages use conservative best-effort declarations/imports; call
relationships are intentionally only emitted for Python AST calls.
"""

import ast
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


STRUCTURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS structure_files (
    project_id TEXT NOT NULL,
    path TEXT NOT NULL,
    language TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(project_id, path)
);
CREATE TABLE IF NOT EXISTS structure_symbols (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    symbol_name TEXT NOT NULL,
    symbol_type TEXT NOT NULL,
    parent_name TEXT,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    UNIQUE(project_id, file_path, qualified_name, symbol_type, start_line)
);
CREATE TABLE IF NOT EXISTS structure_relationships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    source_symbol_id INTEGER,
    target_symbol_id INTEGER,
    source_file_path TEXT NOT NULL,
    target_file_path TEXT,
    target_name TEXT NOT NULL,
    relationship_type TEXT NOT NULL,
    source_line INTEGER NOT NULL,
    evidence TEXT NOT NULL,
    confidence TEXT NOT NULL,
    UNIQUE(project_id, source_symbol_id, source_file_path, target_name, relationship_type, source_line, evidence)
);
CREATE INDEX IF NOT EXISTS idx_structure_symbols_project_name ON structure_symbols(project_id, symbol_name);
CREATE INDEX IF NOT EXISTS idx_structure_symbols_project_file ON structure_symbols(project_id, file_path);
CREATE INDEX IF NOT EXISTS idx_structure_relationships_project_source ON structure_relationships(project_id, source_symbol_id);
CREATE INDEX IF NOT EXISTS idx_structure_relationships_project_target ON structure_relationships(project_id, target_symbol_id);
CREATE INDEX IF NOT EXISTS idx_structure_relationships_project_files ON structure_relationships(project_id, source_file_path, target_file_path);
"""


@dataclass
class ParsedSymbol:
    qualified_name: str
    symbol_name: str
    symbol_type: str
    start_line: int
    end_line: int
    parent_name: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class ParsedRelationship:
    source_symbol: str | None
    target_name: str
    relationship_type: str
    source_line: int
    evidence: str
    confidence: str
    target_file_path: str | None = None


@dataclass
class ParseResult:
    path: str
    language: str
    status: str
    symbols: list[ParsedSymbol] = field(default_factory=list)
    relationships: list[ParsedRelationship] = field(default_factory=list)
    error: str | None = None
    parser: str = "unsupported"
    warnings: list[str] = field(default_factory=list)


LANGUAGE_ALIASES = {"Python": "python", "JavaScript": "javascript", "TypeScript": "typescript", "TypeScript React": "typescript", "JavaScript React": "javascript", "Java": "java", "Go": "go", "Rust": "rust", "C#": "csharp", "C++": "cpp", "C": "c", "C/C++ Header": "cpp", "PHP": "php"}
DECLARATION_RE = re.compile(r"^\s*(?:(?:export|public|private|protected|static|async|final)\s+)*(class|interface|function|fn|func|struct)\s+([A-Za-z_$][\w$]*)")
IMPORT_PATTERNS = {
    "javascript": re.compile(r"^\s*(?:import\s+.*?\s+from\s+|import\s*\(|require\s*\()\s*[\"']([^\"']+)") ,
    "php": re.compile(r"^\s*(?:use|require(?:_once)?|include(?:_once)?)\s*[\(]?[\"']?([^\s\"';\)]+)")
}


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(STRUCTURE_SCHEMA)


def _qualified(stack: list[str], name: str) -> str:
    return ".".join([*stack, name]) if stack else name


class _PythonExtractor(ast.NodeVisitor):
    def __init__(self, source: str):
        self.source_lines = source.splitlines()
        self.symbols: list[ParsedSymbol] = []
        self.relationships: list[ParsedRelationship] = []
        self.stack: list[str] = []
        self.class_stack: list[str] = []

    def _end_line(self, node: ast.AST) -> int:
        return getattr(node, "end_lineno", getattr(node, "lineno", 1))

    def _current(self) -> str | None:
        return ".".join(self.stack) if self.stack else None

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualified = _qualified(self.stack, node.name)
        parents = [self._display_expression(base) for base in node.bases]
        self.symbols.append(ParsedSymbol(qualified, node.name, "class", node.lineno, self._end_line(node), self._current(), {"bases": parents, "parser": "python-ast"}))
        for base in parents:
            self.relationships.append(ParsedRelationship(qualified, base, "inheritance", node.lineno, f"class {node.name}({base})", "verified"))
        self.stack.append(node.name)
        self.class_stack.append(qualified)
        self.generic_visit(node)
        self.class_stack.pop()
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node, "function")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node, "method" if self.class_stack else "function")

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef, symbol_type: str) -> None:
        qualified = _qualified(self.stack, node.name)
        if self.class_stack:
            symbol_type = "method"
        self.symbols.append(ParsedSymbol(qualified, node.name, symbol_type, node.lineno, self._end_line(node), self._current(), {"parser": "python-ast"}))
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.relationships.append(ParsedRelationship(self._current(), alias.name, "import", node.lineno, f"import {alias.name}", "verified"))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        for alias in node.names:
            target = f"{module}.{alias.name}" if module else alias.name
            self.relationships.append(ParsedRelationship(self._current(), target, "import", node.lineno, f"from {module} import {alias.name}", "verified"))

    def visit_Call(self, node: ast.Call) -> None:
        target = self._display_expression(node.func)
        if target:
            evidence = self._line(node.lineno)
            self.relationships.append(ParsedRelationship(self._current(), target, "call", node.lineno, evidence, "verified"))
        self.generic_visit(node)

    def _line(self, line: int) -> str:
        return self.source_lines[line - 1].strip() if 0 < line <= len(self.source_lines) else ""

    def _display_expression(self, node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            left = self._display_expression(node.value)
            return f"{left}.{node.attr}" if left else node.attr
        return ""


def parse_source(path: str, language: str, source: str) -> ParseResult:
    normalized = LANGUAGE_ALIASES.get(language, language.lower())
    if normalized == "python":
        try:
            tree = ast.parse(source, filename=path)
        except (SyntaxError, ValueError, TypeError) as exc:
            return ParseResult(path, language, "error", error=f"Python syntax error: {exc}", parser="python-ast")
        extractor = _PythonExtractor(source)
        extractor.visit(tree)
        return ParseResult(path, language, "parsed", extractor.symbols, extractor.relationships, parser="python-ast")
    if normalized == "php":
        return _parse_php(path, language, source)
    if normalized not in {"javascript", "typescript", "java", "go", "rust", "csharp", "cpp", "php"}:
        return ParseResult(path, language, "unsupported")
    return _parse_best_effort(path, language, normalized, source)


PHP_DECLARATION_RE = re.compile(r"^\s*(?:(?:abstract|final|readonly)\s+)?(class|interface|trait)\s+([A-Za-z_][A-Za-z0-9_]*)(?P<rest>[^\{]*)")
PHP_FUNCTION_RE = re.compile(r"^\s*(?:(?:public|protected|private|static|final|abstract)\s+)*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
PHP_STANDALONE_FUNCTION_RE = re.compile(r"^\s*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
PHP_CLOSURE_RE = re.compile(r"\bfunction\s*\(")
PHP_DYNAMIC_CALL_RE = re.compile(r"(?:\$[A-Za-z_][A-Za-z0-9_]*\s*->\s*\$[A-Za-z_][A-Za-z0-9_]*|\$[A-Za-z_][A-Za-z0-9_]*)\s*\(")


def _php_name(namespace: str, name: str) -> str:
    name = name.strip().lstrip("\\")
    return f"{namespace}\\{name}" if namespace else name


def _brace_delta(line: str) -> int:
    return line.count("{") - line.count("}")


def _php_block_end(lines: list[str], start_line: int) -> int:
    depth = 0
    opened = False
    for index in range(start_line - 1, len(lines)):
        depth += _brace_delta(lines[index])
        if "{" in lines[index]:
            opened = True
        if opened and depth <= 0:
            return index + 1
    return start_line


def _parse_php(path: str, language: str, source: str) -> ParseResult:
    lines = source.splitlines()
    symbols: list[ParsedSymbol] = []
    relationships: list[ParsedRelationship] = []
    warnings: list[str] = []
    namespace = ""
    class_context: list[tuple[str, int]] = []
    brace_depth = 0
    malformed = False
    for line_number, line in enumerate(lines, 1):
        namespace_match = re.match(r"^\s*namespace\s+([^;{]+)", line)
        if namespace_match and not class_context:
            namespace = namespace_match.group(1).strip().strip("\\")
        import_match = IMPORT_PATTERNS["php"].match(line)
        if import_match:
            target = import_match.group(1).rstrip("\\")
            relationships.append(ParsedRelationship(class_context[-1][0] if class_context else None, target, "trait_use" if class_context else "import", line_number, line.strip(), "best-effort"))
        declaration = PHP_DECLARATION_RE.match(line)
        if declaration:
            kind, name = declaration.group(1), declaration.group(2)
            qualified = _php_name(namespace, name)
            rest = declaration.group("rest")
            symbol_type = kind
            symbols.append(ParsedSymbol(qualified, name, symbol_type, line_number, line_number, class_context[-1][0] if class_context else None, {"parser": "best-effort", "confidence": "best-effort", "namespace": namespace}))
            extends = re.search(r"\bextends\s+([A-Za-z_\\][A-Za-z0-9_\\]*)", rest)
            if extends:
                relationships.append(ParsedRelationship(qualified, extends.group(1), "inheritance", line_number, line.strip(), "best-effort"))
            implements = re.search(r"\bimplements\s+(.+)$", rest)
            if implements:
                for parent in re.split(r",\s*", implements.group(1).strip()):
                    relationships.append(ParsedRelationship(qualified, parent.strip(), "implementation", line_number, line.strip(), "best-effort"))
            class_context.append((qualified, brace_depth + 1))
        function = PHP_FUNCTION_RE.match(line)
        if function:
            name = function.group(1)
            if class_context:
                parent = class_context[-1][0]
                qualified = f"{parent}::{name}"
                symbols.append(ParsedSymbol(qualified, name, "method", line_number, line_number, parent, {"parser": "best-effort", "confidence": "best-effort", "namespace": namespace}))
            else:
                qualified = _php_name(namespace, name)
                symbols.append(ParsedSymbol(qualified, name, "function", line_number, line_number, None, {"parser": "best-effort", "confidence": "best-effort", "namespace": namespace}))
        elif PHP_CLOSURE_RE.search(line):
            warnings.append(f"Line {line_number}: anonymous closure is not indexed as a named symbol.")
        if re.search(r"\bnew\s+class\b", line):
            warnings.append(f"Line {line_number}: anonymous class is not indexed as a named symbol.")
        if PHP_DYNAMIC_CALL_RE.search(line):
            warnings.append(f"Line {line_number}: dynamic call is not emitted as a relationship.")
        brace_depth += _brace_delta(line)
        while class_context and brace_depth < class_context[-1][1]:
            class_context.pop()
    if brace_depth != 0 or sum(1 for line in lines for _ in re.finditer(r"\(", line)) != sum(1 for line in lines for _ in re.finditer(r"\)", line)):
        malformed = True
        warnings.append("Unbalanced PHP delimiters; structure results are not trusted.")
    if any(re.search(r"\bfunction\s+[A-Za-z_][A-Za-z0-9_]*\s*\([^)]*:\s*", line) for line in lines):
        malformed = True
        warnings.append("Malformed PHP function declaration detected.")
    if malformed:
        return ParseResult(path, language, "error", error="PHP syntax could not be validated safely.", parser="php-best-effort", warnings=warnings)
    for symbol in symbols:
        symbol.end_line = _php_block_end(lines, symbol.start_line)
    return ParseResult(path, language, "parsed", symbols, relationships, parser="php-best-effort", warnings=warnings)


def _parse_best_effort(path: str, language: str, normalized: str, source: str) -> ParseResult:
    symbols: list[ParsedSymbol] = []
    relationships: list[ParsedRelationship] = []
    for line_number, line in enumerate(source.splitlines(), 1):
        match = DECLARATION_RE.match(line)
        if match:
            kind, name = match.groups()
            symbol_type = "class" if kind in {"class", "interface", "struct"} else "function"
            symbols.append(ParsedSymbol(name, name, symbol_type, line_number, line_number, None, {"parser": "best-effort", "confidence": "best-effort"}))
        import_match = IMPORT_PATTERNS.get(normalized, re.compile(r"^\s*(?:import|use|#include)\s+[\"']?([^\s\"']+)" )).search(line)
        if import_match:
            relationships.append(ParsedRelationship(None, import_match.group(1), "import", line_number, line.strip(), "best-effort"))
    return ParseResult(path, language, "parsed" if symbols or relationships else "parsed", symbols, relationships, parser="best-effort")


def _hash(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def index_structure(db_path: Path, project_id: str, root: Path, max_file_bytes: int, max_repo_bytes: int) -> dict:
    from .ignore import build_spec, detect_language, should_index

    spec = build_spec(root)
    candidates: list[tuple[str, str, str, ParseResult]] = []
    total = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file() and should_index(root, p, spec)):
        size = path.stat().st_size
        if size > max_file_bytes or total + size > max_repo_bytes:
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        relative = path.relative_to(root).as_posix()
        language = detect_language(path) or "Text"
        candidates.append((relative, language, content, parse_source(relative, language, content)))
        total += size
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    try:
        db.execute("BEGIN")
        paths = {item[0] for item in candidates}
        stale = db.execute("SELECT path FROM structure_files WHERE project_id=?", (project_id,)).fetchall()
        for row in stale:
            if row["path"] not in paths:
                old_ids = [item["id"] for item in db.execute("SELECT id FROM structure_symbols WHERE project_id=? AND file_path=?", (project_id, row["path"]))]
                db.execute("DELETE FROM structure_relationships WHERE project_id=? AND source_file_path=?", (project_id, row["path"]))
                for old_id in old_ids:
                    db.execute("DELETE FROM structure_relationships WHERE project_id=? AND (source_symbol_id=? OR target_symbol_id=?)", (project_id, old_id, old_id))
                db.execute("DELETE FROM structure_symbols WHERE project_id=? AND file_path=?", (project_id, row["path"]))
                db.execute("DELETE FROM structure_files WHERE project_id=? AND path=?", (project_id, row["path"]))
        parsed_files = errors = symbol_count = relationship_count = 0
        pending_relationships: list[tuple[str, ParsedRelationship, int | None]] = []
        for relative, language, content, result in candidates:
            old_ids = [item["id"] for item in db.execute("SELECT id FROM structure_symbols WHERE project_id=? AND file_path=?", (project_id, relative))]
            db.execute("DELETE FROM structure_relationships WHERE project_id=? AND source_file_path=?", (project_id, relative))
            for old_id in old_ids:
                db.execute("DELETE FROM structure_relationships WHERE project_id=? AND (source_symbol_id=? OR target_symbol_id=?)", (project_id, old_id, old_id))
            db.execute("DELETE FROM structure_symbols WHERE project_id=? AND file_path=?", (project_id, relative))
            db.execute("INSERT OR REPLACE INTO structure_files(project_id,path,language,content_hash,status,error,updated_at) VALUES(?,?,?,?,?,?,?)", (project_id, relative, language, _hash(content), result.status, result.error, datetime.now(timezone.utc).isoformat()))
            symbol_ids: dict[str, int] = {}
            for symbol in result.symbols:
                symbol_id = db.execute("INSERT INTO structure_symbols(project_id,file_path,qualified_name,symbol_name,symbol_type,parent_name,start_line,end_line,metadata) VALUES(?,?,?,?,?,?,?,?,?)", (project_id, relative, symbol.qualified_name, symbol.symbol_name, symbol.symbol_type, symbol.parent_name, symbol.start_line, symbol.end_line, json.dumps(symbol.metadata))).lastrowid
                symbol_ids[symbol.qualified_name] = symbol_id
                symbol_count += 1
            for relation in result.relationships:
                source_id = symbol_ids.get(relation.source_symbol or "")
                pending_relationships.append((relative, relation, source_id))
            if result.status == "parsed":
                parsed_files += 1
            if result.status == "error":
                errors += 1
        for relative, relation, source_id in pending_relationships:
            target = db.execute("SELECT id,file_path FROM structure_symbols WHERE project_id=? AND (qualified_name=? OR symbol_name=?) ORDER BY CASE WHEN qualified_name=? THEN 0 ELSE 1 END, id LIMIT 1", (project_id, relation.target_name, relation.target_name, relation.target_name)).fetchone()
            db.execute("INSERT OR IGNORE INTO structure_relationships(project_id,source_symbol_id,target_symbol_id,source_file_path,target_file_path,target_name,relationship_type,source_line,evidence,confidence) VALUES(?,?,?,?,?,?,?,?,?,?)", (project_id, source_id, target["id"] if target else None, relative, target["file_path"] if target else relation.target_file_path, relation.target_name, relation.relationship_type, relation.source_line, relation.evidence, relation.confidence))
            relationship_count += 1
        db.commit()
        return {"project_id": project_id, "files": len(candidates), "parsed_files": parsed_files, "errors": errors, "symbols": symbol_count, "relationships": relationship_count}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
