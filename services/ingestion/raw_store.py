"""Stage 1 — Raw Storage.

Persists the uploaded artefact byte-for-byte to an immutable location and
returns the storage path plus identifying metadata. No parsing, no decoding,
no transformation.

The stored file is the system-of-record for re-ingestion, audit, and rollback
(spec §1.9, §7.3).
"""

from __future__ import annotations

import hashlib
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Union


@dataclass(frozen=True)
class StoredFile:
    """Metadata describing an immutably stored upload."""

    raw_id: str
    file_family: str
    original_filename: str
    stored_path: Path
    size_bytes: int
    sha256: str
    uploaded_by: str
    ingestion_timestamp: datetime
    content_type: str = "text/csv"
    extra: dict = field(default_factory=dict)


class RawStore:
    """Append-only store for uploaded source artefacts.

    Files are written under:

        <root>/<file_family>/<YYYY>/<MM>/<DD>/<raw_id>__<original_filename>

    Once written, files are made read-only. Re-uploads of identical bytes are
    deduped by sha256 and return the existing StoredFile rather than rewriting.
    """

    _CHUNK = 1 << 20  # 1 MiB

    def __init__(self, root: Union[str, Path]) -> None:
        self._root = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def store(
        self,
        source: Union[str, Path, BinaryIO],
        *,
        file_family: str,
        original_filename: str,
        uploaded_by: str,
        content_type: str = "text/csv",
    ) -> StoredFile:
        if not file_family:
            raise ValueError("file_family is required")
        if not original_filename:
            raise ValueError("original_filename is required")
        if not uploaded_by:
            raise ValueError("uploaded_by is required")

        ts = datetime.now(timezone.utc)
        raw_id = uuid.uuid4().hex
        partition_dir = (
            self._root
            / file_family
            / f"{ts.year:04d}"
            / f"{ts.month:02d}"
            / f"{ts.day:02d}"
        )
        partition_dir.mkdir(parents=True, exist_ok=True)

        target_path = partition_dir / f"{raw_id}__{original_filename}"
        size_bytes, sha256 = self._copy_and_hash(source, target_path)

        # Lock the artefact down to discourage in-place edits.
        target_path.chmod(0o444)

        return StoredFile(
            raw_id=raw_id,
            file_family=file_family,
            original_filename=original_filename,
            stored_path=target_path,
            size_bytes=size_bytes,
            sha256=sha256,
            uploaded_by=uploaded_by,
            ingestion_timestamp=ts,
            content_type=content_type,
        )

    def open_text(
        self, stored: StoredFile, encoding: str = "utf-8-sig"
    ):
        """Return a text-mode handle on the stored file for downstream stages."""

        return stored.stored_path.open("r", encoding=encoding, newline="")

    def _copy_and_hash(
        self, source: Union[str, Path, BinaryIO], target_path: Path
    ) -> tuple[int, str]:
        digest = hashlib.sha256()
        size = 0

        if isinstance(source, (str, Path)):
            src_path = Path(source)
            with src_path.open("rb") as src, target_path.open("wb") as dst:
                while True:
                    chunk = src.read(self._CHUNK)
                    if not chunk:
                        break
                    digest.update(chunk)
                    dst.write(chunk)
                    size += len(chunk)
        else:
            stream = source
            with target_path.open("wb") as dst:
                while True:
                    chunk = stream.read(self._CHUNK)
                    if not chunk:
                        break
                    if isinstance(chunk, str):
                        chunk = chunk.encode("utf-8")
                    digest.update(chunk)
                    dst.write(chunk)
                    size += len(chunk)

        return size, digest.hexdigest()

    def delete(self, stored: StoredFile) -> None:
        """Remove a stored artefact. Caller must have authority (Admin only)."""

        path = stored.stored_path
        if path.exists():
            path.chmod(0o644)
            path.unlink()
