"""Private file storage abstraction for uploaded resumes.

Designed to allow drop-in replacement with Cloudflare R2 or AWS S3 backends in future milestones.
Never generates public file URLs or exposes filesystem paths to API clients.
"""

from abc import ABC, abstractmethod
from pathlib import Path
import re
from uuid import uuid4

_SAFE_KEY_RE = re.compile(r"^[a-f0-9]{32}\.(pdf|docx)$")


class StorageError(Exception):
    """Raised when private resume storage operations fail."""


class ResumeStorageBackend(ABC):
    """Abstract storage contract for private resume objects."""

    @abstractmethod
    def save(self, content: bytes, file_type: str) -> str:
        """Persist bytes privately and return an opaque internal storage key."""

    @abstractmethod
    def read(self, storage_key: str) -> bytes:
        """Retrieve raw bytes for an internal storage key."""

    @abstractmethod
    def delete(self, storage_key: str) -> None:
        """Delete a stored object if it exists."""

    @abstractmethod
    def exists(self, storage_key: str) -> bool:
        """Return True if the internal storage key exists."""


class LocalPrivateStorageBackend(ResumeStorageBackend):
    """Stores resumes privately inside a non-public local directory with strict traversal guards."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir.resolve()
        self._base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_key_path(self, storage_key: str) -> Path:
        if not _SAFE_KEY_RE.match(storage_key):
            raise StorageError("Invalid internal storage key format.")
        target = (self._base_dir / storage_key).resolve()
        if target.parent != self._base_dir:
            raise StorageError("Storage path traversal attempt blocked.")
        return target

    def save(self, content: bytes, file_type: str) -> str:
        normalized_ext = file_type.lower().lstrip(".")
        if normalized_ext not in {"pdf", "docx"}:
            raise StorageError("Unsupported resume file type for storage.")

        self._base_dir.mkdir(parents=True, exist_ok=True)
        storage_key = f"{uuid4().hex}.{normalized_ext}"
        target = self._resolve_key_path(storage_key)
        target.write_bytes(content)
        return storage_key

    def read(self, storage_key: str) -> bytes:
        target = self._resolve_key_path(storage_key)
        if not target.is_file():
            raise StorageError("Stored resume file could not be found.")
        return target.read_bytes()

    def delete(self, storage_key: str) -> None:
        target = self._resolve_key_path(storage_key)
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError("Failed to delete stored resume file.") from exc

    def exists(self, storage_key: str) -> bool:
        try:
            target = self._resolve_key_path(storage_key)
        except StorageError:
            return False
        return target.is_file()
