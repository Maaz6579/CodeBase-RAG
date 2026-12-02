from pathlib import Path
import pathspec

EXCLUDED_DIRS = {".git", "node_modules", "vendor", "dist", "build", "target", ".next", ".venv", "venv", "__pycache__", ".pytest_cache"}
EXCLUDED_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tar", ".exe", ".dll", ".so", ".bin", ".pyc", ".lock"}
LANGUAGES = {"py": "Python", "ts": "TypeScript", "tsx": "TypeScript React", "js": "JavaScript", "jsx": "JavaScript React", "java": "Java", "go": "Go", "rs": "Rust", "rb": "Ruby", "php": "PHP", "cs": "C#", "cpp": "C++", "c": "C", "h": "C/C++ Header", "sql": "SQL", "html": "HTML", "css": "CSS", "md": "Markdown", "json": "JSON", "yaml": "YAML", "yml": "YAML"}

def build_spec(root: Path) -> pathspec.PathSpec:
    path = root / ".gitignore"
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines() if path.exists() else []
    return pathspec.PathSpec.from_lines("gitwildmatch", lines)

def detect_language(path: Path) -> str | None:
    return LANGUAGES.get(path.suffix.lower().lstrip("."))

def should_index(root: Path, path: Path, spec: pathspec.PathSpec) -> bool:
    relative = path.relative_to(root)
    return not any(part in EXCLUDED_DIRS for part in relative.parts) and path.suffix.lower() not in EXCLUDED_SUFFIXES and not spec.match_file(relative.as_posix()) and detect_language(path) is not None

