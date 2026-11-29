from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class ReaderAdapter(ABC):
    id: str
    display_name: str

    # Return a mounted reader root when one is available.
    @abstractmethod
    def find_connected(self) -> Path | None:
        ...

    # Return whether root belongs to this reader type.
    @abstractmethod
    def is_connected(self, root: Path) -> bool:
        ...

    # Return reader-relative paths for supported book files.
    @abstractmethod
    def list_books(self, root: Path) -> list[str]:
        ...

    # Return the stable identifier used by the reader for a book path.
    @abstractmethod
    def book_id(self, relative_path: str) -> str:
        ...

    # Copy reader-owned reading data before import, when available.
    @abstractmethod
    def backup_reading_data(self, root: Path, workspace: Path) -> Path | None:
        ...

    # Read progress, annotations, and collections from a backup.
    @abstractmethod
    def read_reading_state(self, backup: Path) -> dict[str, dict]:
        ...

    # Find the reader-rendered thumbnail for a book, when available.
    @abstractmethod
    def find_thumbnail(self, root: Path, image_id: str | None) -> Path | None:
        ...

    # Safely hide a stale reader thumbnail and return the number moved.
    @abstractmethod
    def invalidate_thumbnail(self, root: Path, image_id: str) -> int:
        ...
