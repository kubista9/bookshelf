"""Create a fake Kobo drive (EPUBs + KoboReader.sqlite) for testing."""
import io
import sqlite3
import sys
import zipfile
from pathlib import Path

from PIL import Image

CONTAINER = """<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""


def opf(version, title, author, cover_mode):
    items = '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
    meta = ""
    if cover_mode == "epub3":
        items += '<item id="img" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>'
    elif cover_mode == "epub2":
        items += '<item id="cov" href="cover.jpg" media-type="image/jpeg"/>'
        meta = '<meta name="cover" content="cov"/>'
    creator = f'<dc:creator opf:role="aut">{author}</dc:creator>' if author else ""
    t = f"<dc:title>{title}</dc:title>" if title else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:opf="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    {t}
    {creator}
    <dc:identifier id="id">urn:uuid:{abs(hash(title or 'x'))}</dc:identifier>
    <dc:language>en</dc:language>
    {meta}
  </metadata>
  <manifest>
    {items}
  </manifest>
  <spine><itemref idref="c1"/></spine>
</package>"""


def epub(path, version, title, author, cover_mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf(version, title, author, cover_mode))
        z.writestr("OEBPS/ch1.xhtml", f"<html xmlns='http://www.w3.org/1999/xhtml'><body><h1>Table of contents</h1><p>{title}</p></body></html>")
        if cover_mode:
            buf = io.BytesIO()
            Image.new("RGB", (600, 800), (120, 30, 30)).save(buf, "JPEG")
            z.writestr("OEBPS/cover.jpg", buf.getvalue())


BOOKS = [  # path, version, title, author, cover, status, percent
    ("Moby Dick - Herman Melville.epub", "3.0", "Moby Dick", "Herman Melville", "epub3", 1, 34),
    ("Books/Pride and Prejudice.epub", "2.0", "Pride and Prejudice", "Jane Austen", "epub2", 0, 0),
    ("Walden.epub", "2.0", "Walden", "Henry David Thoreau", None, 2, 100),
    ("Books/treasure-island-rls.epub", "2.0", "Treasure Island", "Robert Louis Stevenson", None, 1, 12),
    ("random_download_8812.kepub.epub", "2.0", "", "", None, 0, 0),
]


def pdf(path, pages=3, size=(612, 792), title=None):
    from pypdf import PdfReader, PdfWriter
    imgs = [Image.new("RGB", (size[0], size[1]), "white") for _ in range(pages)]
    from PIL import ImageDraw
    for i, im in enumerate(imgs):
        ImageDraw.Draw(im).text((50, 50), f"Page {i + 1}", fill="black")
    buf = io.BytesIO()
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:], resolution=72)
    w = PdfWriter(clone_from=PdfReader(buf))
    w.add_outline_item("Chapter 2", 1)
    if title:
        w.add_metadata({"/Title": title, "/Author": "Some Author"})
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        w.write(f)


PDFS = [("Frankenstein (Mary Shelley).pdf", None, 1, 20),
        ("The_Art_of_War_-_Sun_Tzu.pdf", None, 0, 0),
        ("Books/SmithAStudyOfRivers2004112.pdf", "A Study of Rivers", 0, 0)]


def image_id(cid):
    import re
    return re.sub(r"[^A-Za-z0-9_\-()]", "_", cid.replace("file:///", "file____"))


def thumb(root, iid):
    d = root / ".kobo-images" / "12" / "34"
    d.mkdir(parents=True, exist_ok=True)
    for kind in ("N3_LIBRARY_FULL", "N3_LIBRARY_GRID"):
        Image.new("RGB", (150, 200), (230, 230, 230)).save(d / f"{iid} - {kind}.parsed", "JPEG")


def main(root):
    root = Path(root)
    for rel, v, t, a, c, *_ in BOOKS:
        epub(root / rel, v, t, a, c)
    for rel, title, *_ in PDFS:
        pdf(root / rel, title=title)
    (root / ".kobo").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(root / ".kobo" / "KoboReader.sqlite")
    con.executescript("""
      CREATE TABLE content (ContentID TEXT, ContentType TEXT, Title TEXT, Attribution TEXT, ReadStatus INT,
                            ___PercentRead INT, DateLastRead TEXT, ChapterIDBookmarked TEXT, ImageId TEXT,
                            Publisher TEXT, ___NumPages INT);
      CREATE TABLE Bookmark (BookmarkID TEXT, VolumeID TEXT, Text TEXT, Annotation TEXT, DateCreated TEXT, Type TEXT);
      CREATE TABLE ShelfContent (ShelfName TEXT, ContentId TEXT, _IsDeleted TEXT);
    """)
    for rel, v, t, a, c, st, pct in BOOKS:
        cid = "file:///mnt/onboard/" + rel
        con.execute("INSERT INTO content VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, "6", t or Path(rel).stem, a, st, pct, "2026-11-20T21:00:00Z" if st else None,
                     "OEBPS/ch1.xhtml#reader.1.1", image_id(cid), "calibre 5.0", None))
        thumb(root, image_id(cid))
    for rel, title, st, pct in PDFS:
        cid = "file:///mnt/onboard/" + rel
        con.execute("INSERT INTO content VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, "6", Path(rel).stem, None, st, pct, None, None, image_id(cid), None, 3))
        thumb(root, image_id(cid))
    pid = "file:///mnt/onboard/" + BOOKS[0][0]
    con.execute("INSERT INTO Bookmark VALUES ('b1',?,'the medium is the metaphor','key idea','2026-11-19','highlight')", (pid,))
    con.execute("INSERT INTO Bookmark VALUES ('b2',?,'Huxley feared...',NULL,'2026-11-20','highlight')", (pid,))
    con.execute("INSERT INTO ShelfContent VALUES ('Philosophy',?,'false')", (pid,))
    con.commit()
    con.close()
    print("mock Kobo at", root)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/mockreader")
