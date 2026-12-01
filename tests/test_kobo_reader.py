from __future__ import annotations

import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from bookshelf.library import Library
from bookshelf.readers import KoboReader


class KoboReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "KOBOeReader"
        self.workspace = Path(self.temporary.name) / "library"
        self.adapter = KoboReader()
        self.root.mkdir()
        self._make_database()
        self._make_epub("Books/Example Book.epub")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    # Builds the smallest EPUB that bookshelf can inspect during an import.
    def _make_epub(self, relative_path: str) -> None:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
            archive.writestr(
                "META-INF/container.xml",
                "<?xml version='1.0'?><container xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
                "<rootfiles><rootfile full-path='OEBPS/content.opf'/></rootfiles></container>",
            )
            archive.writestr(
                "OEBPS/content.opf",
                "<package xmlns='http://www.idpf.org/2007/opf' version='3.0'>"
                "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>"
                "<dc:title>Example Book</dc:title><dc:creator>Example Author</dc:creator>"
                "</metadata><manifest></manifest></package>",
            )

    # Builds the Kobo tables needed to verify progress, notes, and collections.
    def _make_database(self) -> None:
        database = self.root / ".kobo" / "KoboReader.sqlite"
        database.parent.mkdir()
        connection = sqlite3.connect(database)
        connection.executescript(
            "CREATE TABLE content (ContentID TEXT, ContentType TEXT, Title TEXT, Attribution TEXT, "
            "ReadStatus INT, ___PercentRead INT, DateLastRead TEXT, ChapterIDBookmarked TEXT, "
            "ImageId TEXT, Publisher TEXT, ___NumPages INT);"
            "CREATE TABLE Bookmark (VolumeID TEXT, Text TEXT, Annotation TEXT, DateCreated TEXT, Type TEXT);"
            "CREATE TABLE ShelfContent (ShelfName TEXT, ContentId TEXT, _IsDeleted TEXT);"
        )
        content_id = self.adapter.book_id("Books/Example Book.epub")
        connection.execute(
            "INSERT INTO content VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (content_id, "6", "Reader Title", "Reader Author", 1, 42, "2026-11-20", "chapter-1",
             "image-1", "Reader Publisher", 250),
        )
        connection.execute(
            "INSERT INTO Bookmark VALUES (?,?,?,?,?)",
            (content_id, "quoted text", "a note", "2026-11-20", "highlight"),
        )
        connection.execute("INSERT INTO ShelfContent VALUES (?,?,?)", ("Favorites", content_id, "false"))
        connection.commit()
        connection.close()

    def test_backup_and_reading_state_preserve_kobo_metadata(self) -> None:
        backup = self.adapter.backup_reading_data(self.root, self.workspace)

        self.assertIsNotNone(backup)
        self.assertTrue(backup.exists())
        state = self.adapter.read_reading_state(backup)
        book = state[self.adapter.book_id("Books/Example Book.epub")]
        self.assertEqual(book["status"], "reading")
        self.assertEqual(book["percent"], 42)
        self.assertEqual(book["annotations"][0]["Text"], "quoted text")
        self.assertEqual(book["collections"], ["Favorites"])

    def test_backup_keeps_only_the_newest_twenty_folders(self) -> None:
        names = [f"2020010{i // 10}-0000{i % 10:02d}" for i in range(22)]
        for name in names:
            (self.workspace / "backups" / name).mkdir(parents=True)
        (self.workspace / "backups" / "notes").mkdir()

        backup = self.adapter.backup_reading_data(self.root, self.workspace)

        kept = sorted(p.name for p in (self.workspace / "backups").iterdir())
        self.assertEqual(sorted(names[3:] + [backup.parent.name, "notes"]), kept)

    def test_library_import_uses_the_reader_adapter(self) -> None:
        library = Library(self.workspace, self.adapter)

        result = library.import_from_reader(self.root)

        self.assertEqual(result["books"], 1)
        self.assertEqual(library.data["last_import"]["reader_type"], "kobo")
        book = next(iter(library.books.values()))
        self.assertEqual(book["title"], "Example Book")
        self.assertEqual(book["reading"]["percent"], 42)

    def test_thumbnail_invalidation_moves_files_to_a_backup(self) -> None:
        thumbnail = self.root / ".kobo-images" / "12" / "34" / "image-1 - N3_LIBRARY_FULL.parsed"
        thumbnail.parent.mkdir(parents=True)
        thumbnail.write_bytes(b"thumbnail")

        self.assertEqual(self.adapter.find_thumbnail(self.root, "image-1"), thumbnail)
        self.assertEqual(self.adapter.invalidate_thumbnail(self.root, "image-1"), 1)
        self.assertFalse(thumbnail.exists())
        self.assertEqual(len(list((self.root / ".bookshelf-thumb-backup").rglob("*.parsed"))), 1)


if __name__ == "__main__":
    unittest.main()
