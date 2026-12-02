import io
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import httpx


class ImportErrorSafe(ValueError):
    pass


def safe_member_path(name: str) -> PurePosixPath:
    if "\x00" in name:
        raise ImportErrorSafe("Archive contains a NUL byte in a path.")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts) or re.match(r"^[A-Za-z]:", name):
        raise ImportErrorSafe(f"Unsafe archive path: {name}")
    return path


def extract_zip(data: bytes, destination: Path, max_bytes: int) -> None:
    if len(data) > max_bytes:
        raise ImportErrorSafe("Repository archive exceeds the configured size limit.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            total = 0
            for member in archive.infolist():
                path = safe_member_path(member.filename)
                if member.is_dir():
                    continue
                total += member.file_size
                if total > max_bytes:
                    raise ImportErrorSafe("Uncompressed repository exceeds the configured size limit.")
                target = destination.joinpath(*path.parts).resolve()
                if destination.resolve() not in target.parents:
                    raise ImportErrorSafe(f"Unsafe archive path: {member.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
    except zipfile.BadZipFile as exc:
        raise ImportErrorSafe("The uploaded file is not a valid ZIP archive.") from exc


def github_archive_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        raise ImportErrorSafe("Only public github.com repository URLs are supported.")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2 or parts[0].startswith(".") or parts[1].startswith("."):
        raise ImportErrorSafe("Use a public GitHub URL like https://github.com/owner/repository.")
    return f"https://github.com/{parts[0]}/{parts[1]}/archive/refs/heads/HEAD.zip"


async def download_github(url: str, timeout: float) -> bytes:
    archive_url = github_archive_url(url)
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
            response = await client.get(archive_url, headers={"Accept": "application/zip"})
            response.raise_for_status()
            return response.content
    except httpx.HTTPError as exc:
        raise ImportErrorSafe("Could not download that public GitHub repository.") from exc


def temporary_repository() -> Path:
    return Path(tempfile.mkdtemp(prefix="codebasegpt-"))

