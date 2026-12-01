from __future__ import annotations

import glob
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path

from .base import ReaderAdapter


BOOK_EXTS = (".epub", ".pdf", ".mobi", ".azw3")
READ_STATUS = {0: "unread", 1: "reading", 2: "finished"}
LINUX_MOUNTS = ("/media/*/KOBOeReader", "/run/media/*/KOBOeReader", "/media/KOBOeReader")


class KoboReader(ReaderAdapter):
    id = "kobo"
    display_name = "Kobo"

    def find_connected(self) -> Path | None:
        found = None
        if sys.platform == "darwin":
            found = "/Volumes/KOBOeReader"
        elif sys.platform == "win32":
            import ctypes

            kernel = ctypes.windll.kernel32
            old = kernel.SetErrorMode(1)
            try:
                mask = kernel.GetLogicalDrives()
                for i in range(26):
                    if mask >> i & 1:
                        root = f"{chr(65 + i)}:\\"
                        label = ctypes.create_unicode_buffer(261)
                        if (
                            kernel.GetVolumeInformationW(root, label, 261, None, None, None, None, 0)
                            and label.value.lower() == "koboereader"
                        ):
                            found = root
                            break
            finally:
                kernel.SetErrorMode(old)
        else:
            found = next(iter(sorted(m for pattern in LINUX_MOUNTS for m in glob.glob(pattern))), None)
        root = Path(found) if found else None
        return root if root and self.is_connected(root) else None

    def is_connected(self, root: Path) -> bool:
        return root.is_dir() and (root / ".kobo" / "KoboReader.sqlite").is_file()

    def list_books(self, root: Path) -> list[str]:
        books = []
        for directory, directories, filenames in os.walk(root):
            directories[:] = [name for name in directories if not name.startswith(".")]
            for name in filenames:
                if name.lower().endswith(BOOK_EXTS) and not name.startswith("."):
                    books.append(os.path.relpath(os.path.join(directory, name), root).replace(os.sep, "/"))
        return sorted(books)

    def book_id(self, relative_path: str) -> str:
        return unicodedata.normalize("NFC", "file:///mnt/onboard/" + relative_path.replace(os.sep, "/"))

    def backup_reading_data(self, root: Path, workspace: Path) -> Path | None:
        database = root / ".kobo" / "KoboReader.sqlite"
        if not database.exists():
            return None
        destination = workspace / "backups" / datetime.now().strftime("%Y%m%d-%H%M%S")
        destination.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(database) + suffix)
            if source.exists():
                shutil.copy2(source, destination / source.name)
        stale = sorted(p for p in destination.parent.iterdir()
                       if p.is_dir() and re.fullmatch(r"\d{8}-\d{6}", p.name))[:-20]
        for old in stale:
            shutil.rmtree(old)
        return destination / database.name

    def read_reading_state(self, backup: Path) -> dict[str, dict]:
        temporary = Path(tempfile.mkdtemp())
        for source in backup.parent.glob(backup.name + "*"):
            shutil.copy2(source, temporary / source.name)
        connection = sqlite3.connect(temporary / backup.name)
        state: dict[str, dict] = {}
        try:
            columns = _columns(connection, "content")
            wanted = [name for name in ("ContentID", "Title", "Attribution", "ReadStatus", "___PercentRead",
                                        "DateLastRead", "ChapterIDBookmarked", "ImageId", "___NumPages",
                                        "Publisher", "ISBN", "Language", "Description") if name in columns]
            if "ContentID" in wanted:
                query = f"SELECT {', '.join(wanted)} FROM content WHERE ContentType = 6 OR ContentType = '6'"
                for row in connection.execute(query):
                    values = dict(zip(wanted, row))
                    state[unicodedata.normalize("NFC", values["ContentID"])] = {
                        "reader_title": values.get("Title"),
                        "reader_author": values.get("Attribution"),
                        "status": READ_STATUS.get(values.get("ReadStatus") or 0, str(values.get("ReadStatus"))),
                        "percent": values.get("___PercentRead") or 0,
                        "last_read": values.get("DateLastRead"),
                        "position": values.get("ChapterIDBookmarked"),
                        "image_id": values.get("ImageId"),
                        "reader_pages": values.get("___NumPages") or None,
                        "reader_publisher": values.get("Publisher"),
                        "isbn": values.get("ISBN"),
                        "language": values.get("Language"),
                        "description": values.get("Description"),
                        "annotations": [],
                        "collections": [],
                    }
            bookmark_columns = _columns(connection, "Bookmark")
            if {"VolumeID"} <= bookmark_columns:
                fields = [name for name in ("VolumeID", "Text", "Annotation", "DateCreated", "Type")
                          if name in bookmark_columns]
                for row in connection.execute(f"SELECT {', '.join(fields)} FROM Bookmark"):
                    values = dict(zip(fields, row))
                    volume_id = unicodedata.normalize("NFC", values["VolumeID"] or "")
                    if volume_id in state:
                        state[volume_id]["annotations"].append(
                            {name: values.get(name) for name in ("Text", "Annotation", "DateCreated", "Type")
                             if name in values})
            shelf_columns = _columns(connection, "ShelfContent")
            if {"ShelfName", "ContentId"} <= shelf_columns:
                query = "SELECT ShelfName, ContentId FROM ShelfContent"
                if "_IsDeleted" in shelf_columns:
                    query += " WHERE _IsDeleted = 'false' OR _IsDeleted = 0"
                for name, content_id in connection.execute(query):
                    content_id = unicodedata.normalize("NFC", content_id or "")
                    if content_id in state:
                        state[content_id]["collections"].append(name)
        finally:
            connection.close()
            shutil.rmtree(temporary, ignore_errors=True)
        return state

    def find_thumbnail(self, root: Path, image_id: str | None) -> Path | None:
        if not image_id:
            return None
        pattern = root / ".kobo-images" / "*" / "*" / f"{glob.escape(image_id)} - N3_LIBRARY_FULL.parsed"
        hits = glob.glob(str(pattern))
        return Path(hits[0]) if hits else None

    def invalidate_thumbnail(self, root: Path, image_id: str) -> int:
        pattern = root / ".kobo-images" / "*" / "*" / f"{glob.escape(image_id)} - *"
        backup = root / ".bookshelf-thumb-backup" / datetime.now().strftime("%Y%m%d-%H%M%S")
        moved = 0
        for filename in glob.glob(str(pattern)):
            source = Path(filename)
            destination = backup / source.relative_to(root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, destination)
            moved += 1
        return moved


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()
