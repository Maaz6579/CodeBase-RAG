import io
import zipfile

import pytest

from app.services.archive import ImportErrorSafe, extract_zip
from app.services.chunker import chunk_source


def test_chunks_preserve_source_locations():
    chunks = chunk_source("\n".join(f"line {i}" for i in range(1, 101)), chunk_lines=20, overlap=2)
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 20
    assert chunks[1].start_line == 19


def test_zip_rejects_path_traversal(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../../escape.py", "print('no')")
    with pytest.raises(ImportErrorSafe):
        extract_zip(buffer.getvalue(), tmp_path / "repo", 10000)

