"""Build demo/KOBOeReader: a fake book reader with real, freely licensed programming books.

    python3 scripts/make_demo.py            # needs demo/books/*.epub|pdf (see demo/LICENSES.md)

It creates the files a book reader has (books, .kobo/KoboReader.sqlite, .kobo-images thumbnails) and a
shelf of unread books, so bookshelf can be tried without a book reader:

  * Pro Git (EPUB, has a cover)
  * Structure and Interpretation of Computer Programs (PDF, small picture on a white page)
  * Eloquent JavaScript (EPUB) and Think Python (PDF), if their files are in demo/books
"""
from __future__ import annotations

import io
import re
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BOOKS = ROOT / "demo" / "books"
READER = ROOT / "demo" / "KOBOeReader"
THUMBS = ROOT / "demo" / "thumbs"  # saved thumbnails, so the demo also builds on Macs without pdftoppm

SHELF = [  # file on the demo Kobo, source, title, author, read status, percent
    ("Pro Git (Scott Chacon, Ben Straub).epub", "progit.epub", "Pro Git", "Scott Chacon, Ben Straub", 0, 0),
    ("Structure and Interpretation of Computer Programs (Abelson, Sussman).pdf", "sicp.pdf",
     "Structure and Interpretation of Computer Programs", "Harold Abelson, Gerald Jay Sussman", 0, 0),
    ("Eloquent JavaScript (Marijn Haverbeke).epub", "eloquent-javascript.epub", "Eloquent JavaScript",
     "Marijn Haverbeke", 0, 0),
    ("Think Python (Allen B. Downey).pdf", "thinkpython2.pdf", "Think Python", "Allen B. Downey", 0, 0),
]


def image_id(content_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-()]", "_", content_id.replace("file:///", "file____"))


def thumb_from_pdf(pdf: Path) -> Image.Image | None:
    if shutil.which("pdftoppm"):
        out = READER / "_t"
        subprocess.run(["pdftoppm", "-r", "40", "-png", "-singlefile", "-f", "1", "-l", "1", str(pdf), str(out)],
                       capture_output=True)
        p = out.with_suffix(".png")
        if p.exists():
            im = Image.open(p).convert("RGB")
            p.unlink()
            return im
    return None


def thumb_from_epub(epub: Path) -> Image.Image | None:
    with zipfile.ZipFile(epub) as z:
        for n in z.namelist():
            if re.search(r"cover.*\.(png|jpe?g)$", n, re.I):
                return Image.open(io.BytesIO(z.read(n))).convert("RGB")
    return None


def placeholder(title: str) -> Image.Image:
    im = Image.new("RGB", (355, 473), "white")
    ImageDraw.Draw(im).text((20, 200), title[:40], fill="black")
    return im


def main():
    if READER.exists():
        shutil.rmtree(READER)
    (READER / ".kobo").mkdir(parents=True)
    shelf = [row for row in SHELF if (BOOKS / row[1]).exists()]
    for row in SHELF:
        if row not in shelf:
            print("skipped (not in demo/books):", row[1])
    for row in shelf:
        shutil.copyfile(BOOKS / row[1], READER / row[0])

    con = sqlite3.connect(READER / ".kobo" / "KoboReader.sqlite")
    con.executescript("""
      CREATE TABLE content (ContentID TEXT, ContentType TEXT, Title TEXT, Attribution TEXT, ReadStatus INT,
        ___PercentRead INT, DateLastRead TEXT, ChapterIDBookmarked TEXT, ImageId TEXT, Publisher TEXT,
        ___NumPages INT, ISBN TEXT, Language TEXT, Description TEXT);
      CREATE TABLE Bookmark (BookmarkID TEXT, VolumeID TEXT, Text TEXT, Annotation TEXT, DateCreated TEXT, Type TEXT);
      CREATE TABLE ShelfContent (ShelfName TEXT, ContentId TEXT, _IsDeleted TEXT);
    """)
    for rel, src, title, author, status, pct in shelf:
        cid = "file:///mnt/onboard/" + rel
        iid = image_id(cid)
        con.execute("INSERT INTO content VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, "6", title, author, status, pct, "2026-11-20T21:00:00Z" if status else None,
                     None, iid, None, None, None, "en", None))
        path = READER / rel
        saved = THUMBS / f"{iid}.jpg"
        thumb = thumb_from_epub(path) if rel.endswith(".epub") else thumb_from_pdf(path)
        if thumb:
            THUMBS.mkdir(parents=True, exist_ok=True)
            thumb.save(saved, "JPEG", quality=85)
        elif saved.exists():
            thumb = Image.open(saved).convert("RGB")
        thumb = thumb or placeholder(title)
        d = READER / ".kobo-images" / "12" / "34"
        d.mkdir(parents=True, exist_ok=True)
        for kind, size in (("N3_LIBRARY_FULL", (355, 473)), ("N3_LIBRARY_GRID", (149, 198))):
            t = thumb.copy()
            t.thumbnail(size)
            t.save(d / f"{iid} - {kind}.parsed", "JPEG", quality=85)
    git = "file:///mnt/onboard/" + SHELF[0][0]
    con.execute("INSERT INTO ShelfContent VALUES ('Programming',?,'false')", (git,))
    con.commit()
    con.close()
    print("demo Kobo ready:", READER)


if __name__ == "__main__":
    sys.exit(main())
