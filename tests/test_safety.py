from __future__ import annotations

import http.client
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse
from urllib.request import url2pathname

import make_mock_kobo
from bookshelf import convert
from bookshelf.library import Library, _copy_checked
from bookshelf.server import make_handler


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_host_check(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Library(self.root / "lib")))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def call(method, host):
            c = http.client.HTTPConnection("127.0.0.1", port)
            c.putrequest(method, "/api/reset" if method == "POST" else "/api/status", skip_host=True)
            c.putheader("Host", host)
            c.putheader("X-Bookshelf", "1")
            c.putheader("Content-Length", "0")
            c.endheaders()
            code = c.getresponse().status
            c.close()
            return code
        self.assertEqual(call("GET", f"127.0.0.1:{port}"), 200)
        self.assertEqual(call("GET", f"evil.example:{port}"), 403)
        self.assertEqual(call("POST", f"evil.example:{port}"), 403)

    def test_epub_scripts_removed(self):
        epub = self.root / "b.epub"
        convert.build_epub(epub, "T", ["A"], [("c", "<p>hi</p><script>alert(1)</script>")])
        seen = {}

        def fake_run(args, **kw):
            seen["args"] = args
            seen["page"] = Path(url2pathname(urlparse(args[-1]).path)).read_text(encoding="utf-8")
            pdf = next(a for a in args if a.startswith("--print-to-pdf="))
            Path(pdf.split("=", 1)[1]).write_bytes(b"x" * 2000)
        with mock.patch.object(convert.subprocess, "run", fake_run), mock.patch.object(convert, "_chrome", lambda: "chrome"):
            convert.epub_to_pdf(epub, self.root / "o.pdf", "T")
        self.assertIn("hi", seen["page"])
        self.assertNotIn("<script", seen["page"])
        self.assertNotIn("--allow-file-access-from-files", seen["args"])

    def test_backup_verified(self):
        reader = self.root / "reader"
        (reader / ".kobo").mkdir(parents=True)
        (reader / ".kobo/KoboReader.sqlite").write_bytes(b"")
        (reader / "b.epub").write_bytes(b"old")
        lib = Library(self.root / "lib")
        lib.data["last_import"] = {"reader": str(reader)}
        lib.books["x"] = {"device_path": "b.epub"}
        (lib.ws / "out").mkdir(parents=True, exist_ok=True)
        (lib.ws / "out/b.epub").write_bytes(b"new")

        def truncated(src, dst):
            Path(dst).write_bytes(b"o")
        with mock.patch.object(shutil, "copyfile", truncated):
            with self.assertRaises(IOError):
                lib.send_to_reader("x")
        self.assertEqual((reader / "b.epub").read_bytes(), b"old")
        self.assertFalse((lib.ws / "originals/b.epub").exists())

        lib.send_to_reader("x")
        self.assertEqual((lib.ws / "originals/b.epub").read_bytes(), b"old")
        self.assertEqual((reader / "b.epub").read_bytes(), b"new")
        self.assertEqual(list(lib.ws.rglob("*tmp")), [])

    def test_vanished_books_removed(self):
        reader = self.root / "reader"
        reader.mkdir()
        make_mock_kobo.main(reader)
        lib = Library(self.root / "lib")
        lib.import_from_reader(reader)
        gone = next(b for b in lib.books.values() if b["format"] == "epub")
        (reader / gone["device_path"]).unlink()
        total = len(lib.books)
        self.assertEqual(lib.import_from_reader(reader)["removed"], 1)
        self.assertNotIn(gone["id"], lib.books)
        self.assertFalse(lib.book_dir(gone["id"]).exists())
        empty = self.root / "empty"
        (empty / ".kobo").mkdir(parents=True)
        shutil.copy(reader / ".kobo/KoboReader.sqlite", empty / ".kobo")
        self.assertEqual(lib.import_from_reader(empty)["removed"], 0)
        self.assertEqual(len(lib.books), total - 1)

    def test_interrupted_copy(self):
        src, dst = self.root / "src", self.root / "dst"
        src.write_bytes(b"new")
        dst.write_bytes(b"old")
        with mock.patch.object(shutil, "copyfile", lambda s, d: Path(d).write_bytes(b"n")):
            with self.assertRaises(IOError):
                _copy_checked(src, dst)
        self.assertEqual(dst.read_bytes(), b"old")
        _copy_checked(src, dst)
        self.assertEqual(dst.read_bytes(), b"new")
        self.assertEqual(list(self.root.glob(".bookshelf-*.tmp")), [])

    def test_accented_name_replaced_in_place(self):
        src, dst = self.root / "src", self.root / "Exupéry.epub"
        src.write_bytes(b"new")
        dst.write_bytes(b"old")
        _copy_checked(src, dst)
        self.assertEqual(dst.read_bytes(), b"new")
        self.assertEqual(list(self.root.glob(".bookshelf-*.tmp")), [])

    def test_converted_name_never_overwrites(self):
        reader = self.root / "reader"
        reader.mkdir()
        (reader / "A. B.pdf").write_bytes(b"one")
        (reader / "A. B (converted).pdf").write_bytes(b"two")
        src = self.root / "c.pdf"
        src.write_bytes(b"three")
        lib = Library(self.root / "lib")
        lib.data["last_import"] = {"reader": str(reader)}
        lib.books["x"] = {"conversions": {"pdf": {"file": str(src), "reader_path": "A. B.pdf", "sent": None}}}
        self.assertEqual(lib.send_conversion("x", "pdf"), "A. B (converted 2).pdf")
        self.assertEqual((reader / "A. B (converted 2).pdf").read_bytes(), b"three")
        self.assertEqual((reader / "A. B.pdf").read_bytes(), b"one")
        self.assertEqual((reader / "A. B (converted).pdf").read_bytes(), b"two")
        self.assertEqual(lib.books["x"]["conversions"]["pdf"]["reader_path"], "A. B (converted 2).pdf")


if __name__ == "__main__":
    unittest.main()
