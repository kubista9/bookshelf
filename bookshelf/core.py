"""Core logic: read a book reader (read-only), keep a local library, fix covers/metadata.

Nothing in this module writes to the book reader. All output goes to the local
workspace folder (default: ./library).
"""
from __future__ import annotations

import csv
import glob
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
import xml.etree.ElementTree as ET

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
ET.register_namespace("dc", DC_NS)
ET.register_namespace("opf", OPF_NS)
ET.register_namespace("dcterms", "http://purl.org/dc/terms/")
ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
ET.register_namespace("calibre", "http://calibre.kovidgoyal.net/2009/metadata")


BOOK_EXTS = (".epub", ".pdf", ".mobi", ".azw3")  # .epub also matches .kepub.epub; mobi/azw3: Kobo can't open
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}
READ_STATUS = {0: "unread", 1: "reading", 2: "finished"}
USER_AGENT = "bookshelf/0.2 (personal ebook tool)"
SMALL_COVER_PX = 200  # covers narrower than this look tiny on the book reader


# --------------------------------------------------------------------------- EPUB

def _opf_path(z: zipfile.ZipFile) -> str:
    root = ET.fromstring(z.read("META-INF/container.xml"))
    el = root.find(f".//{{{CONTAINER_NS}}}rootfile")
    if el is None:
        raise ValueError("no rootfile in container.xml")
    return el.attrib["full-path"]


def read_epub(path: Path) -> dict:
    """Return title, authors, cover href (zip path) and opf path of an EPUB."""
    info = {"title": None, "authors": [], "cover": None, "opf": None, "version": None, "error": None,
            "publisher": None, "date": None, "language": None, "isbn": None, "description": None, "chars": 0}
    try:
        with zipfile.ZipFile(path) as z:
            opf_path = _opf_path(z)
            info["opf"] = opf_path
            root = ET.fromstring(z.read(opf_path))
            info["version"] = root.attrib.get("version")
            md = root.find(f"{{{OPF_NS}}}metadata")
            manifest = root.find(f"{{{OPF_NS}}}manifest")
            if md is not None:
                t = md.find(f"{{{DC_NS}}}title")
                info["title"] = " ".join((t.text or "").split()) or None if t is not None else None
                info["authors"] = [" ".join(c.text.split()) for c in md.findall(f"{{{DC_NS}}}creator")
                                   if c.text and c.text.strip()]
                for key in ("publisher", "date", "language", "description"):
                    el = md.find(f"{{{DC_NS}}}{key}")
                    if el is not None and el.text and el.text.strip():
                        info[key] = " ".join(el.text.split())
                for el in md.findall(f"{{{DC_NS}}}identifier"):
                    digits = re.sub(r"[^0-9Xx]", "", el.text or "")
                    if len(digits) in (10, 13) and ("isbn" in (el.text or "").lower() or digits.startswith(("97", "0", "1"))):
                        info["isbn"] = digits
                        break
            items = manifest.findall(f"{{{OPF_NS}}}item") if manifest is not None else []
            base = posixpath.dirname(opf_path)
            href = None
            # EPUB 3: properties="cover-image"
            for it in items:
                if "cover-image" in it.attrib.get("properties", "").split():
                    href = it.attrib["href"]
                    break
            # EPUB 2: <meta name="cover" content="item-id">
            if href is None and md is not None:
                for m in md.iter():
                    if m.tag.endswith("meta") and m.attrib.get("name") == "cover":
                        cid = m.attrib.get("content")
                        for it in items:
                            if it.attrib.get("id") == cid:
                                href = it.attrib["href"]
                if href is not None and not href.lower().endswith(tuple(IMAGE_TYPES)):
                    href = None
            if href:
                full = posixpath.normpath(posixpath.join(base, urllib.parse.unquote(href)))
                info["cover"] = full if full in z.namelist() else None
            # rough length, for a page estimate (~1800 characters per printed page)
            for it in items:
                if "html" in it.attrib.get("media-type", ""):
                    name = posixpath.normpath(posixpath.join(base, urllib.parse.unquote(it.attrib["href"])))
                    if name in z.namelist():
                        raw = z.read(name).decode("utf-8", "ignore")
                        info["chars"] += len(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)))
    except Exception as e:  # broken files should not stop the scan
        info["error"] = str(e)
    return info


def epub_cover_bytes(path: Path, href: str) -> bytes | None:
    try:
        with zipfile.ZipFile(path) as z:
            return z.read(href)
    except Exception:
        return None


def _xml_escape(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def patch_opf(opf: str, title: str, authors: list[str], cover_href: str | None, cover_type: str) -> str:
    """Edit OPF text in place (no re-serialisation), so everything else stays byte-identical."""
    m = re.search(r'xmlns:(\w+)="http://purl.org/dc/elements/1.1/"', opf)
    dc = m.group(1) if m else "dc"
    mp = re.search(r"<(\w+:)?metadata\b", opf)
    p = mp.group(1) or "" if mp else ""  # opf: prefix on package elements, if any
    epub3 = bool(re.search(r'<(?:\w+:)?package\b[^>]*\bversion="3', opf))

    # creators: drop all, remember first opening tag (keeps its id for EPUB3 refines)
    creator_re = re.compile(rf"<{dc}:creator\b([^>]*?)(?:/>|>.*?</{dc}:creator>)\s*", re.S)
    first = creator_re.search(opf)
    first_attrs = first.group(1) if first else ("" if epub3 else ' opf:role="aut"')
    opf = creator_re.sub("", opf)
    new_creators = "".join(
        f"<{dc}:creator{first_attrs if i == 0 else ('' if epub3 else ' opf:role=' + chr(34) + 'aut' + chr(34))}>"
        f"{_xml_escape(a)}</{dc}:creator>\n    "
        for i, a in enumerate(authors))

    # title
    title_re = re.compile(rf"(<{dc}:title\b[^>]*>).*?(</{dc}:title>)", re.S)
    if title_re.search(opf):
        opf = title_re.sub(lambda mm: mm.group(1) + _xml_escape(title) + mm.group(2), opf, count=1)
        opf = re.sub(rf"(</{dc}:title>)", lambda mm: mm.group(1) + "\n    " + new_creators.rstrip(), opf, count=1)
    else:
        opf = re.sub(rf"(<{p}metadata\b[^>]*>)",
                     lambda mm: mm.group(1) + f"\n    <{dc}:title>{_xml_escape(title)}</{dc}:title>\n    "
                     + new_creators.rstrip(), opf, count=1)

    if cover_href:
        # un-mark the old cover
        def strip_prop(mm):
            props = mm.group(1).split()
            if "cover-image" not in props:
                return mm.group(0)
            props.remove("cover-image")
            return f' properties="{" ".join(props)}"' if props else ""
        opf = re.sub(r'\sproperties="([^"]*)"', strip_prop, opf)
        opf = re.sub(r'<(?:\w+:)?meta\b(?=[^>]*\bname="cover")[^>]*/>\s*', "", opf)
        props = ' properties="cover-image"' if epub3 else ""
        opf = re.sub(rf"(\s*)(</{p}manifest>)", lambda mm:
                     f'\n    <{p}item id="bookshelf-cover" href="{cover_href}" media-type="{cover_type}"{props}/>'
                     + mm.group(1) + mm.group(2), opf, count=1)
        opf = re.sub(rf"(\s*)(</{p}metadata>)", lambda mm:
                     f'\n    <{p}meta name="cover" content="bookshelf-cover"/>' + mm.group(1) + mm.group(2),
                     opf, count=1)
    if cover_href:
        opf = _put_cover_page_first(opf, p)
    ET.fromstring(opf.encode("utf-8"))  # sanity check: must still be valid XML
    return opf


COVER_PAGE_HREF = "bookshelf-cover.xhtml"


def _cover_page_xhtml(img_href: str) -> bytes:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Cover</title>
<style type="text/css">@page {{ margin: 0; }} body {{ margin: 0; padding: 0; text-align: center; }}
img {{ height: 100%; max-width: 100%; }}</style></head>
<body><div><img src="{img_href}" alt="Cover"/></div></body>
</html>
""".encode("utf-8")


def _put_cover_page_first(opf: str, p: str) -> str:
    """The book reader draws a sideloaded EPUB's thumbnail from the FIRST page of the book, not from the
    declared cover image. So make page one a plain page showing our cover: it replaces the old
    first page when that one is a cover/title page, otherwise it is inserted before it."""
    opf = re.sub(rf"(\s*)(</{p}manifest>)", lambda mm:
                 f'\n    <{p}item id="bookshelf-cover-page" href="{COVER_PAGE_HREF}" media-type="application/xhtml+xml"/>'
                 + mm.group(1) + mm.group(2), opf, count=1)
    m = re.search(r"<(?:\w+:)?spine\b[^>]*>\s*(<(?:\w+:)?itemref\b[^>]*?idref=\"([^\"]+)\"[^>]*/>)", opf)
    if not m:
        return opf
    first_tag, first_id = m.group(1), m.group(2)
    item = re.search(rf'<(?:\w+:)?item\b[^>]*\bid="{re.escape(first_id)}"[^>]*>', opf)
    href = re.search(r'href="([^"]+)"', item.group(0)).group(1) if item else ""
    new_ref = f'<{p}itemref idref="bookshelf-cover-page"/>'
    if re.search(r"cover|title", first_id + " " + href, re.I):
        return opf[:m.start(1)] + new_ref + opf[m.end(1):]      # replace old cover/title page
    return opf[:m.start(1)] + new_ref + "\n    " + first_tag + opf[m.end(1):]


def write_fixed_epub(src: Path, dst: Path, title: str, authors: list[str],
                     cover: bytes | None, cover_ext: str = ".jpg") -> None:
    """Copy an EPUB, setting title/author and (optionally) a declared cover image.

    Only the OPF file is changed and one image may be added; chapters stay
    byte-identical, so in-book positions keep pointing at the same places.
    """
    with zipfile.ZipFile(src) as zin:
        opf_path = _opf_path(zin)
        base = posixpath.dirname(opf_path)
        names = set(zin.namelist())
        href = new_name = None
        if cover is not None:
            i = 0
            while True:
                href = f"bookshelf-cover{'' if i == 0 else '-' + str(i)}{cover_ext}"
                new_name = posixpath.join(base, href) if base else href
                if new_name not in names:
                    break
                i += 1
        raw = zin.read(opf_path)
        text = raw.decode("utf-8-sig")
        opf_bytes = patch_opf(text, title, authors, href, IMAGE_TYPES.get(cover_ext, "image/jpeg")).encode("utf-8")

        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        with zipfile.ZipFile(tmp, "w") as zout:
            # mimetype must be first and stored uncompressed
            zout.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", zipfile.ZIP_STORED)
            for info in zin.infolist():
                if info.filename == "mimetype":
                    continue
                data = opf_bytes if info.filename == opf_path else zin.read(info.filename)
                zout.writestr(info, data, zipfile.ZIP_DEFLATED)
            if new_name:
                zout.writestr(new_name, cover, zipfile.ZIP_STORED)
                page = posixpath.join(base, COVER_PAGE_HREF) if base else COVER_PAGE_HREF
                zout.writestr(page, _cover_page_xhtml(href), zipfile.ZIP_DEFLATED)
        os.replace(tmp, dst)



# --------------------------------------------------------------------------- File-name cleaning

LIBRARY_TAGS = re.compile(r"\s*\((?:z-lib\.org|z-library|libgen(?:\.\w+)?|anna[’']?s archive|pdfdrive(?:\.com)?)\)", re.I)
JUNK_TITLE = re.compile(r"^(microsoft word|untitled|document\d*|book\d*|unknown|title)\b|\.(docx?|pdf|indd|qxd)$", re.I)


def _split_authors(text: str) -> list[str]:
    text = re.sub(r"\[[^\]]*\]", "", text)                      # "Hugh Wilford [Wilford, Hugh]"
    text = re.sub(r"\((?:editor|ed\.|eds\.|translator|trans\.)\)", "", text, flags=re.I)
    text = re.sub(r"\betc\.?", "", text, flags=re.I)
    parts = [p.strip(" .") for p in re.split(r",|;|&|\band\b", text) if p.strip(" .")]
    # "Clenow, Andreas" -> "Andreas Clenow"
    if len(parts) == 2 and all(" " not in p for p in parts):
        parts = [f"{parts[1]} {parts[0]}"]
    return parts


def _pop_trailing_group(s: str) -> tuple[str, str | None]:
    """Remove a trailing '( ... )' group, allowing nested parentheses."""
    s = s.rstrip()
    if not s.endswith(")"):
        return s, None
    depth = 0
    for i in range(len(s) - 1, -1, -1):
        if s[i] == ")":
            depth += 1
        elif s[i] == "(":
            depth -= 1
            if depth == 0:
                return s[:i].rstrip(), s[i + 1:-1].strip()
    return s, None


def title_from_filename(name: str) -> tuple[str, list[str]]:
    """Guess (title, authors) from download-style file names.

    'Frankenstein (Mary Shelley).pdf' -> ('Frankenstein', ['Mary Shelley'])
    'The_Art_of_War_-_Sun_Tzu.pdf'                                   -> ('The Art of War', ['Sun Tzu'])
    """
    s = unicodedata.normalize("NFC", Path(name).name)
    s = re.sub(r"(\.kepub)?(\.pdf)?\.(epub|pdf|mobi|azw3)$", "", s, flags=re.I)
    s = LIBRARY_TAGS.sub("", s)
    s = re.sub(r"\)-\d+$", ")", s)                                # "... (z-lib.org)-1"
    s = LIBRARY_TAGS.sub("", s).strip()
    authors: list[str] = []
    extras: list[str] = []
    while True:
        s, inner = _pop_trailing_group(s)
        if inner is None:
            break
        if re.fullmatch(r"(19|20)\d{2}", inner):
            continue                                             # "(2010)"
        if re.search(r"edition|vol(ume)?\b|\bed\.", inner, re.I) or authors:
            extras.insert(0, f"({inner})")
        else:
            authors = _split_authors(inner)
    if not authors:
        if "_-_" in s:                                           # "Title_-_Author"
            s, a = s.rsplit("_-_", 1)
            authors = _split_authors(a.replace("_", " "))
        elif re.search(r"\sby\s", s):                            # "Title by Author, Author"
            parts = re.split(r"\sby\s", s)
            s, authors = parts[0], _split_authors(parts[-1])
    s = s.replace("__", ": ").replace("_", " ")
    if s.count("-") >= 3 and s.count(" ") <= 2:                  # "The-Call-of-the-Wild"
        s = s.replace("-", " ")
    s = re.sub(r"\[[^\]]*\]", "", s)                             # "[RENTAL EDITION]"
    s = re.sub(r",?\s*\b(19|20)\d{2}$", "", s.strip())             # "Treasure Island, 1883"
    s = re.sub(r"\s+(final|v\d+)$", "", s, flags=re.I)
    title = " ".join((s + " " + " ".join(extras)).split())
    return title or Path(name).stem, authors


def _fuller_authors(short: list[str], full: list[str]) -> list[str]:
    """File names often carry only surnames ("(Abelson, Sussman)"). If the file's own metadata
    names the same people in full, use that instead."""
    if short and full:
        text = " ".join(full).lower()
        if all(w.lower() in text for a in short for w in a.split()):
            return full
    return short


def clean_author(a: str) -> str:
    return re.sub(r"^by\s+", "", " ".join(a.split()), flags=re.I)


# --------------------------------------------------------------------------- PDF

def _page1_size(reader) -> tuple[float, float]:
    box = reader.pages[0].mediabox
    w, h = float(box.width), float(box.height)
    if (reader.pages[0].get("/Rotate") or 0) % 180:
        w, h = h, w
    return w, h


def read_pdf(path: Path) -> dict:
    """Title/author from the PDF's own metadata, page-1 size, and whether it is encrypted."""
    info = {"title": None, "authors": [], "page_size": None, "pages": None, "encrypted": False, "error": None}
    try:
        from pypdf import PdfReader
    except ImportError:
        info["missing"] = "pypdf"  # a missing helper on this computer, not a damaged book
        return info
    try:
        r = PdfReader(str(path))
        info["encrypted"] = r.is_encrypted
        if r.is_encrypted and not r.decrypt(""):
            return info
        md = r.metadata or {}
        t = " ".join(str(md.get("/Title") or "").split())
        a = " ".join(str(md.get("/Author") or "").split())
        info["title"] = t if t and not JUNK_TITLE.search(t) and len(t) > 3 else None
        info["authors"] = _split_authors(a) if a and not JUNK_TITLE.search(a) else []
        info["pages"] = len(r.pages)
        info["page_size"] = list(_page1_size(r))
    except Exception as e:
        info["error"] = str(e)
    return info


def cover_page_image(cover: bytes, page_w: float, page_h: float, px_w: int = 1264) -> bytes:
    """Fit a cover image onto a white page with the PDF's own page proportions."""
    from PIL import Image
    px_h = int(px_w * page_h / page_w)
    page = Image.new("RGB", (px_w, px_h), "white")
    im = Image.open(io.BytesIO(cover)).convert("RGB")
    f = min(px_w / im.width, px_h / im.height)
    im = im.resize((max(1, int(im.width * f)), max(1, int(im.height * f))), Image.LANCZOS)
    page.paste(im, ((px_w - im.width) // 2, (px_h - im.height) // 2))
    buf = io.BytesIO()
    page.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def write_fixed_pdf(src: Path, dst: Path, title: str, authors: list[str], cover: bytes) -> None:
    """Copy a PDF with a new first page (the cover). Everything else is kept as is.

    Page numbers move by one; bookmarks/table of contents still point to the right pages.
    """
    from PIL import Image
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(src))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF is password protected")
    w, h = _page1_size(reader)
    # cover image -> one-page PDF -> scaled to exactly the size of page 1
    img = Image.open(io.BytesIO(cover_page_image(cover, w, h))).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=72.0 * img.width / w)
    writer = PdfWriter(clone_from=reader)
    writer.insert_page(PdfReader(buf).pages[0], 0)
    writer.pages[0].scale_to(w, h)  # scale after attaching (required by pypdf 7)
    meta = {k: str(v) for k, v in (reader.metadata or {}).items()}
    meta.update({"/Title": title, "/Author": ", ".join(authors)})
    writer.add_metadata(meta)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    with open(tmp, "wb") as f:
        writer.write(f)
    os.replace(tmp, dst)


# --------------------------------------------------------------------------- Book info

JUNK_PUBLISHER = re.compile(r"calibre|z-?lib|libgen|pdf ?candy|adobe|acrobat|microsoft|word|downloaded|"
                            r"unknown|www\.|https?:|indesign|quark|ghostscript|itext|pdf", re.I)
CHARS_PER_PAGE = 1800


def flag_emoji(code: str | None) -> str:
    if not code or len(code) != 2 or not code.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in code.upper())


def _clean(v):
    v = " ".join(str(v).split()) if v else None
    return v or None


# --------------------------------------------------------------------------- Kobo

def content_id(rel: str) -> str:
    """Kobo's ID for a sideloaded book is its path on the device."""
    # NFC: macOS file names are often decomposed (NFD), the book reader database is composed (NFC).
    return unicodedata.normalize("NFC", "file:///mnt/onboard/" + rel.replace(os.sep, "/"))


LINUX_MOUNTS = ("/media/*/KOBOeReader", "/run/media/*/KOBOeReader", "/media/KOBOeReader")


def find_reader() -> str | None:
    """Mount path of a plugged-in book reader, or None."""
    found = None
    if sys.platform == "darwin":
        found = "/Volumes/KOBOeReader"
    elif sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        old = k.SetErrorMode(1)  # no "no disk" pop-ups for empty card readers
        try:
            mask = k.GetLogicalDrives()
            for i in range(26):
                if mask >> i & 1:
                    root = f"{chr(65 + i)}:\\"
                    label = ctypes.create_unicode_buffer(261)
                    if k.GetVolumeInformationW(root, label, 261, None, None, None, None, 0) \
                            and label.value.lower() == "koboereader":
                        found = root
                        break
        finally:
            k.SetErrorMode(old)
    else:
        found = next(iter(sorted(m for p in LINUX_MOUNTS for m in glob.glob(p))), None)
    return found if found and os.path.isdir(os.path.join(found, ".kobo")) else None


def find_books(reader: Path) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(reader):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for f in filenames:
            if f.lower().endswith(BOOK_EXTS) and not f.startswith("."):
                out.append(os.path.relpath(os.path.join(dirpath, f), reader).replace(os.sep, "/"))
    return sorted(out)


def backup_reader_db(reader: Path, workspace: Path) -> Path | None:
    """Copy KoboReader.sqlite (and WAL/SHM side files) into workspace/backups."""
    db = reader / ".kobo" / "KoboReader.sqlite"
    if not db.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = workspace / "backups" / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db) + suffix)
        if p.exists():
            shutil.copy2(p, dest / p.name)
    return dest / db.name


def _columns(con, table) -> set[str]:
    try:
        return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def read_reading_state(db_copy: Path) -> dict[str, dict]:
    """Read reading status, progress, annotations and collections from a DB *copy*."""
    # Work on a private temp copy so the backup itself stays untouched.
    tmpdir = Path(tempfile.mkdtemp())
    for p in db_copy.parent.glob(db_copy.name + "*"):
        shutil.copy2(p, tmpdir / p.name)
    con = sqlite3.connect(tmpdir / db_copy.name)
    state: dict[str, dict] = {}
    try:
        cols = _columns(con, "content")
        want = [c for c in ("ContentID", "Title", "Attribution", "ReadStatus", "___PercentRead",
                            "DateLastRead", "ChapterIDBookmarked", "ImageId", "___NumPages", "Publisher",
                            "ISBN", "Language", "Description") if c in cols]
        if "ContentID" in want:
            q = f"SELECT {', '.join(want)} FROM content WHERE ContentType = 6 OR ContentType = '6'"
            for row in con.execute(q):
                r = dict(zip(want, row))
                state[unicodedata.normalize("NFC", r["ContentID"])] = {
                    "reader_title": r.get("Title"),
                    "reader_author": r.get("Attribution"),
                    "status": READ_STATUS.get(r.get("ReadStatus") or 0, str(r.get("ReadStatus"))),
                    "percent": r.get("___PercentRead") or 0,
                    "last_read": r.get("DateLastRead"),
                    "position": r.get("ChapterIDBookmarked"),
                    "image_id": r.get("ImageId"),
                    "reader_pages": r.get("___NumPages") or None,
                    "reader_publisher": r.get("Publisher"),
                    "isbn": r.get("ISBN"),
                    "language": r.get("Language"),
                    "description": r.get("Description"),
                    "annotations": [],
                    "collections": [],
                }
        bcols = _columns(con, "Bookmark")
        if {"VolumeID"} <= bcols:
            fields = [c for c in ("VolumeID", "Text", "Annotation", "DateCreated", "Type") if c in bcols]
            for row in con.execute(f"SELECT {', '.join(fields)} FROM Bookmark"):
                r = dict(zip(fields, row))
                vid = unicodedata.normalize("NFC", r["VolumeID"] or "")
                if vid in state:
                    state[vid]["annotations"].append(
                        {k: r.get(k) for k in ("Text", "Annotation", "DateCreated", "Type") if k in r})
        scols = _columns(con, "ShelfContent")
        if {"ShelfName", "ContentId"} <= scols:
            q = "SELECT ShelfName, ContentId FROM ShelfContent"
            if "_IsDeleted" in scols:
                q += " WHERE _IsDeleted = 'false' OR _IsDeleted = 0"
            for name, cid in con.execute(q):
                cid = unicodedata.normalize("NFC", cid or "")
                if cid in state:
                    state[cid]["collections"].append(name)
    finally:
        con.close()
        shutil.rmtree(tmpdir, ignore_errors=True)
    return state


# --------------------------------------------------------------------------- Library

class Library:
    """A local library kept in a folder: library.json + per-book files."""

    def __init__(self, workspace: Path):
        self.ws = Path(workspace)
        self.ws.mkdir(parents=True, exist_ok=True)
        self.file = self.ws / "library.json"
        self.data = json.loads(self.file.read_text()) if self.file.exists() else {"books": {}}
        self._relocate()
        self._upgrade_names()

    def _upgrade_names(self):
        """Libraries made before the rename used 'kobo' in their saved names. Rename those once
        (keys like kobo_thumb -> reader_thumb, and each book's kobo_thumb.jpg). Nothing is deleted."""
        if self.data.get("names") == 2:
            return
        def fix(v):
            if isinstance(v, dict):
                out = {}
                for k, x in v.items():
                    k2 = "reader" if k == "kobo" else re.sub(r"^kobo_", "reader_", k).replace("_kobo", "_reader")
                    out[k2] = fix(x)
                return out
            if isinstance(v, list):
                return [fix(x) for x in v]
            return "bad_on_reader" if v == "bad_on_kobo" else v
        self.data = fix(self.data)
        for bid in self.books:
            old, new = self.book_dir(bid) / "kobo_thumb.jpg", self.book_dir(bid) / "reader_thumb.jpg"
            if old.exists() and not new.exists():
                os.replace(old, new)
        self.data["names"] = 2
        if self.file.exists():
            self.save()

    def _relocate(self):
        """Paths in library.json are absolute. If the project folder was moved or renamed,
        point them to the new place."""
        old = self.data.get("ws")
        if not old:  # older libraries: work it out from the reading-database backup path
            db = (self.data.get("last_import") or {}).get("db_backup") or ""
            old = db.split("/backups/")[0] if "/backups/" in db else None
        new = str(self.ws)
        if old and old != new:
            def fix(v):
                if isinstance(v, str) and v.startswith((old + "/", old + "\\")):
                    return new + v[len(old):]
                if isinstance(v, dict):
                    return {k: fix(x) for k, x in v.items()}
                if isinstance(v, list):
                    return [fix(x) for x in v]
                return v
            self.data = fix(self.data)
        self.data["ws"] = new

    @property
    def books(self) -> dict:
        return self.data["books"]

    def save(self):
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False))
        os.replace(tmp, self.file)

    def book_dir(self, bid: str) -> Path:
        return self.ws / "books" / bid

    # -- import from Kobo (read-only on the device)
    def import_from_reader(self, reader: Path, copy_files: bool = True, progress=None) -> dict:
        """Back up the reading DB and record every book. EPUBs are copied; PDFs are
        read straight from the book reader when needed (they are large). Nothing is written to the book reader."""
        reader = Path(reader)
        db_backup = backup_reader_db(reader, self.ws)
        state = read_reading_state(db_backup) if db_backup else {}
        found = find_books(reader)
        added = updated = 0
        for i, rel in enumerate(found):
            if progress:
                progress(i, len(found))
            bid = hashlib.sha1(rel.encode()).hexdigest()[:12]
            src = reader / rel
            cid = content_id(rel)
            r = state.get(cid) or {}
            is_pdf = rel.lower().endswith(".pdf")
            is_mobi = rel.lower().endswith((".mobi", ".azw3"))
            b = self.books.get(bid)
            if b is None:
                b = self.books[bid] = {"id": bid, "edited": False}
                added += 1
            else:
                updated += 1
            d = self.book_dir(bid)
            d.mkdir(parents=True, exist_ok=True)
            fn_title, fn_authors = title_from_filename(rel)
            b.update({"device_path": rel, "content_id": cid, "reading": state.get(cid),
                      "format": "pdf" if is_pdf else ("mobi" if is_mobi else "epub"), "kepub": rel.lower().endswith(".kepub.epub"),
                      "filename_title": fn_title, "filename_authors": fn_authors})
            if is_mobi:
                meta = {"title": None, "authors": [], "error": "MOBI/AZW3: the book reader can't open this format"}
                b.update({"file_title": None, "file_authors": [], "file_cover": None, "error": meta["error"],
                          "cover_small": False})
                title, authors = fn_title, fn_authors
            elif is_pdf:
                meta = read_pdf(src)
                b.update({"file_title": meta["title"], "file_authors": meta["authors"], "file_cover": None,
                          "page_size": meta["page_size"], "pages": meta["pages"],
                          "encrypted": meta["encrypted"], "error": meta["error"], "cover_small": False})
                # The file name is usually better than PDF metadata, unless the name has no author in it.
                if fn_authors or not meta["title"]:
                    title, authors = fn_title, _fuller_authors(fn_authors, meta["authors"]) or meta["authors"]
                else:
                    title, authors = meta["title"], meta["authors"]
            else:
                meta = read_epub(src)
                if copy_files:
                    # Keep a clean copy of the ORIGINAL. Once we have replaced the book on the book reader,
                    # the file there is our fixed version, so take the backup from library/originals.
                    dst = d / "original.epub"
                    backup = self.ws / "originals" / rel
                    source = backup if backup.exists() else src
                    if not dst.exists() or (source == backup and dst.stat().st_size != backup.stat().st_size) \
                            or (source == src and not b.get("sent") and not b.get("built")
                                and dst.stat().st_size != src.stat().st_size):
                        shutil.copy2(source, dst)
                b.update({"file_title": meta["title"], "file_authors": meta["authors"],
                          "file_cover": meta["cover"], "epub_version": meta["version"], "error": meta["error"]})
                b["cover_small"] = self._cover_is_small(bid) if meta["cover"] else False
                title = meta["title"] or r.get("reader_title") or fn_title
                authors = [clean_author(x) for x in meta["authors"]] or \
                          ([r["reader_author"]] if r.get("reader_author") else fn_authors)
            if not b.get("edited"):
                b["title"], b["authors"] = title, authors
            # -- local book info (online lookups live in b["online"] and are kept)
            pub = meta.get("publisher") or r.get("reader_publisher")
            pages = b.get("pages") or r.get("reader_pages")
            est = False
            if not pages and meta.get("chars"):
                pages, est = max(1, round(meta["chars"] / CHARS_PER_PAGE)), True
            year = re.match(r"\d{4}", meta.get("date") or "")
            b["info"] = {
                "pages": pages, "pages_estimated": est,
                "publisher": _clean(pub) if pub and not JUNK_PUBLISHER.search(pub) else None,
                "year": year.group(0) if year and year.group(0) > "1000" else None,
                "language": meta.get("language") or r.get("language"),
                "isbn": meta.get("isbn") or (re.sub(r"[^0-9X]", "", r.get("isbn") or "") or None),
                "description": _clean(re.sub(r"<[^>]+>", " ", meta.get("description") or r.get("description") or "")),
            }
            if b["info"]["isbn"] and len(b["info"]["isbn"]) not in (10, 13):
                b["info"]["isbn"] = None
            # -- snapshot of the cover thumbnail the book reader itself shows (read-only)
            thumb = self._find_reader_thumb(reader, r.get("image_id"))
            if thumb:
                shutil.copyfile(thumb, d / "reader_thumb.tmp")
                os.replace(d / "reader_thumb.tmp", d / "reader_thumb.jpg")
            b["reader_thumb"] = bool(thumb)
            self.books[bid] = b
            try:
                b["reader_check"] = self.check_reader_thumb(bid)
            except Exception as e:
                b["reader_check"] = [f"check failed: {e}"]
        self.data["last_import"] = {"reader": str(reader), "at": datetime.now().isoformat(timespec="seconds"),
                                    "db_backup": str(db_backup) if db_backup else None,
                                    "books_on_device": len(found)}
        self.save()
        return {"added": added, "updated": updated, "db_backup": str(db_backup) if db_backup else None,
                "books": len(found), "pdf": sum(1 for x in found if x.lower().endswith(".pdf"))}

    def _cover_is_small(self, bid: str) -> bool:
        try:
            from PIL import Image
            c = self.cover_bytes(bid, ignore_custom=True)
            return bool(c) and Image.open(io.BytesIO(c[0])).width < SMALL_COVER_PX
        except Exception:
            return False

    def source_file(self, bid: str) -> Path:
        b = self.books[bid]
        nb = b.get("new_book")
        if nb and not nb.get("sent") and b.get("format") == "pdf":
            return Path(nb["file"])  # not on the book reader yet
        if b.get("format") == "pdf":
            src = Path(self.data["last_import"]["reader"]) / b["device_path"]
            if not src.exists():
                raise FileNotFoundError(f"PDFs are read from the book reader; connect it first ({src})")
            return src
        return self.book_dir(bid) / "original.epub"

    # -- cover helpers
    def custom_cover(self, bid: str) -> Path | None:
        for ext in IMAGE_TYPES:
            p = self.book_dir(bid) / f"cover{ext}"
            if p.exists():
                return p
        return None

    def cover_bytes(self, bid: str, ignore_custom: bool = False) -> tuple[bytes, str] | None:
        p = None if ignore_custom else self.custom_cover(bid)
        if p:
            return p.read_bytes(), IMAGE_TYPES[p.suffix]
        b = self.books[bid]
        if b.get("file_cover"):
            data = epub_cover_bytes(self.book_dir(bid) / "original.epub", b["file_cover"])
            if data:
                ext = posixpath.splitext(b["file_cover"])[1].lower()
                return data, IMAGE_TYPES.get(ext, "image/jpeg")
        return None

    def set_cover(self, bid: str, data: bytes, ext: str, source: str = "custom"):
        """Always stored as cover.jpg, written via rename (no deletes needed)."""
        if ext != ".jpg":
            from PIL import Image
            buf = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(buf, "JPEG", quality=92)
            data = buf.getvalue()
        dst = self.book_dir(bid) / "cover.jpg"
        tmp = dst.with_name("cover.jpg.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        self.books[bid]["cover_source"] = source
        self.save()

    def has_cover(self, bid: str) -> bool:
        """A PDF counts as having a cover only if we add one, or if its page 1 already is one."""
        b = self.books[bid]
        return bool(self.custom_cover(bid) or b.get("file_cover") or b.get("page1_is_cover"))

    def set_page1_is_cover(self, bid: str, value: bool = True):
        """Mark a PDF whose first page already is a proper cover: it is left alone."""
        b = self.books[bid]
        b["page1_is_cover"] = value
        c = self.custom_cover(bid)
        if value and c:  # park our generated cover (rename, nothing is deleted)
            os.replace(c, c.with_name("cover_unused" + c.suffix))
        self.save()

    def needs_cover(self, bid: str) -> bool:
        b = self.books[bid]
        if b.get("format") == "mobi":
            return False
        if self.custom_cover(bid) or b.get("page1_is_cover"):
            return False
        return not b.get("file_cover") or bool(b.get("cover_small"))

    def text_cover_size(self, bid: str) -> tuple[int, int]:
        """Match the PDF's page shape when it is a normal portrait page; otherwise a 3:4 cover
        (it is then centred on a white page of the PDF's size)."""
        ps = self.books[bid].get("page_size")
        if ps and 1.25 <= ps[1] / ps[0] <= 1.7:
            return 1264, int(1264 * ps[1] / ps[0])
        return 1264, 1680

    def make_text_cover(self, bid: str):
        b = self.books[bid]
        self.set_cover(bid, make_text_cover(b["title"], b.get("authors") or [], self.text_cover_size(bid)),
                       ".jpg", source="text")

    def update_meta(self, bid: str, title: str, authors: list[str]):
        b = self.books[bid]
        b["title"], b["authors"], b["edited"] = title.strip(), [x.strip() for x in authors if x.strip()], True
        if b.get("cover_source") == "text":  # keep a text cover in step with the new title
            self.make_text_cover(bid)
        self.save()

    def build(self, bid: str) -> Path:
        """Write a fixed copy to workspace/out/<same path and file name as on the book reader>."""
        b = self.books[bid]
        p = self.custom_cover(bid)
        out = self.ws / "out" / b["device_path"]
        if b.get("format") == "pdf":
            if not p:
                raise ValueError("set a cover first")
            write_fixed_pdf(self.source_file(bid), out, b["title"], b["authors"], p.read_bytes())
        else:
            cover, ext = (p.read_bytes(), p.suffix) if p else (None, ".jpg")
            write_fixed_epub(self.source_file(bid), out, b["title"], b["authors"], cover, ext)
        b["built"] = str(out)
        b["built_at"] = datetime.now().isoformat(timespec="seconds")
        self.save()
        return out

    # -- what the book reader shows
    @staticmethod
    def _find_reader_thumb(reader: Path, image_id: str | None, kind: str = "N3_LIBRARY_FULL") -> Path | None:
        if not image_id:
            return None
        import glob
        hits = glob.glob(str(reader / ".kobo-images" / "*" / "*" / f"{glob.escape(image_id)} - {kind}.parsed"))
        return Path(hits[0]) if hits else None

    def reader_thumb_file(self, bid: str) -> Path | None:
        p = self.book_dir(bid) / "reader_thumb.jpg"
        return p if p.exists() and self.books[bid].get("reader_thumb") else None

    def check_reader_thumb(self, bid: str) -> list[str]:
        """Automatic check of the thumbnail the book reader shows. Returns reasons it may be unreadable."""
        b = self.books[bid]
        f = self.reader_thumb_file(bid)
        if not f:
            return ["not drawn yet"]
        from PIL import Image, ImageOps, ImageStat
        g = Image.open(f).convert("L")
        st = ImageStat.Stat(g)
        mean, std = st.mean[0], st.stddev[0]
        box = ImageOps.invert(g).point(lambda v: 255 if v > 25 else 0).getbbox()
        fill = 0 if not box else (box[2] - box[0]) * (box[3] - box[1]) / (g.width * g.height)
        text_cover = b.get("cover_source") == "text" and b.get("built")
        why = []
        if std < 12:
            why.append("blank")
        elif fill < 0.55 and not text_cover:
            why.append("small picture on a white page")
        if mean < 70 and std < 45:
            why.append("very dark")
        return why

    def redraw_on_reader(self, bid: str) -> int:
        """Move this book's saved thumbnails on the book reader into a backup folder (nothing is deleted),
        so the book reader draws them again from the file. Returns the number of files moved."""
        import glob
        reader = Path(self.data["last_import"]["reader"])
        if not (reader / ".kobo").exists():
            raise FileNotFoundError("connect the book reader first")
        iid = (self.books[bid].get("reading") or {}).get("image_id")
        if not iid:
            raise ValueError("the book reader has no record of this book")
        moved = 0
        for f in glob.glob(str(reader / ".kobo-images" / "*" / "*" / f"{glob.escape(iid)} - *")):
            rel = Path(f).relative_to(reader)
            dst = reader / ".bookshelf-thumb-backup" / datetime.now().strftime("%Y%m%d-%H%M%S") / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(f, dst)
            moved += 1
        self.books[bid]["redraw_requested"] = datetime.now().isoformat(timespec="seconds")
        self.books[bid]["reader_thumb"] = False          # our snapshot is now out of date
        self.books[bid]["reader_check"] = ["not drawn yet"]
        self.save()
        return moved

    def set_flag(self, bid: str, flag: str | None, note: str = ""):
        """flag: 'bad_on_reader', 'ok' or None."""
        b = self.books[bid]
        b["flag"] = flag
        b["flag_note"] = note
        b["flag_at"] = datetime.now().isoformat(timespec="seconds") if flag else None
        self.save()

    def enrich(self, bid: str) -> dict:
        """Look up publisher, year, place, pages and the author's country online (Open Library + Wikidata)."""
        b = self.books[bid]
        author = (b.get("authors") or [None])[0]
        found = openlibrary_details(b["title"], author, (b.get("info") or {}).get("isbn"))
        if author:
            cache = self.data.setdefault("authors", {})
            if author not in cache:
                try:
                    cache[author] = wikidata_author_country(author)
                except Exception as e:
                    cache[author] = {"error": str(e)}
            found["author_country"] = cache[author]
        found["looked_up"] = datetime.now().isoformat(timespec="seconds")
        b["online"] = found
        self.save()
        return found

    def make_banded_cover(self, bid: str):
        """Keep the book's own cover picture, add a white band with a large title and author."""
        b = self.books[bid]
        c = self.cover_bytes(bid, ignore_custom=True) or self.cover_bytes(bid)
        if not c:
            return self.make_text_cover(bid)
        self.set_cover(bid, make_banded_cover(c[0], b["title"], b.get("authors") or [],
                                              self.text_cover_size(bid)), ".jpg", source="banded")

    # -- fix list: automatic suspects + your own choices
    def in_fix_list(self, bid: str) -> bool:
        """'Wrong on the book reader' (you) always counts; 'Looks fine' (you) never; otherwise the automatic check decides."""
        b = self.books[bid]
        if b.get("flag") == "bad_on_reader":
            return True
        if b.get("flag") == "ok":
            return False
        if b.get("error"):  # broken or unsupported files are listed under Problems instead
            return False
        fixed_at = b.get("fixed_from_list") or (b.get("built_at") if self.custom_cover(bid) else None)
        if fixed_at:  # already got a new cover: only back on the list if you mark it again afterwards
            return b.get("flag") == "bad_on_reader" and (b.get("flag_at") or "") > fixed_at
        check = b.get("reader_check") or []
        return bool(check) and check != ["not drawn yet"]  # no thumbnail yet = unknown, not unreadable

    def apply_fix(self, bid: str) -> Path:
        """Give a book on the fix list a readable cover (picture + big title) and build the fixed file."""
        b = self.books[bid]
        if b.get("format") == "pdf" and not self.cover_bytes(bid, ignore_custom=True):
            pic = self.reader_thumb_file(bid)  # a PDF's picture is its page 1, as the book reader shows it
            if pic and b.get("page1_is_cover"):
                self.set_cover(bid, make_banded_cover(pic.read_bytes(), b["title"], b.get("authors") or [],
                                                      self.text_cover_size(bid)), ".jpg", source="banded")
            else:
                self.make_text_cover(bid)
            b["page1_is_cover"] = False
        else:
            self.make_banded_cover(bid)
        b["fixed_from_list"] = datetime.now().isoformat(timespec="seconds")
        return self.build(bid)

    def send_to_reader(self, bid: str) -> str:
        """Copy the fixed file over the original on the book reader (same path = reading progress kept).
        The original is backed up first; the copy is checked byte for byte; old thumbnails are moved aside."""
        import hashlib, time
        b = self.books[bid]
        reader = Path(self.data["last_import"]["reader"])
        if not (reader / ".kobo").exists():
            raise FileNotFoundError("connect the book reader first")
        rel = b["device_path"]
        out, dst = self.ws / "out" / rel, reader / rel
        if not out.exists():
            raise ValueError("build the fixed book first")

        def md5(p):
            for _ in range(5):  # the book reader's USB drive sometimes needs a moment
                try:
                    return hashlib.md5(Path(p).read_bytes()).hexdigest()
                except FileNotFoundError:
                    time.sleep(1)
            raise FileNotFoundError(p)
        if md5(dst) == md5(out):
            b["sent"] = b.get("sent") or datetime.now().isoformat(timespec="seconds")
            self.save()
            return "already on the book reader"
        orig = self.ws / "originals" / rel
        if not orig.exists():
            orig.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, orig)
        shutil.copyfile(out, dst)
        if md5(dst) != md5(out):
            raise IOError("copy on the book reader does not match; the original is in " + str(orig))
        if (b.get("reading") or {}).get("image_id"):  # a book the book reader hasn't imported yet has no thumbnail
            self.redraw_on_reader(bid)
        b["sent"] = datetime.now().isoformat(timespec="seconds")
        self.save()
        return "sent"

    # -- simple model: each book shows either its original cover or a new (readable) cover on the book reader
    def wants_new_cover(self, bid: str) -> bool:
        return bool(self.books[bid].get("want_new_cover"))

    def set_want(self, bid: str, value: bool, source: str = "you"):
        b = self.books[bid]
        b["want_new_cover"], b["want_source"] = bool(value), source
        b["want_at"] = datetime.now().isoformat(timespec="seconds")
        if not value and not b.get("sent"):
            # the new cover never reached the book reader, so the book reader still has the original: nothing to copy
            c = self.custom_cover(bid)
            if c:
                os.replace(c, c.with_name("cover_unused" + c.suffix))
            b["built"] = None
        self.save()

    def auto_mark(self) -> int:
        """Books never decided on: keep covers you chose earlier. Covers are never changed
        automatically any more; you choose every new cover yourself."""
        n = 0
        for bid, b in self.books.items():
            if b.get("want_new_cover") is not None or b.get("error"):
                continue
            if self.custom_cover(bid) and b.get("built"):
                b["want_new_cover"], b["want_source"] = True, "earlier"
            elif b.get("flag") == "bad_on_reader":
                b["want_new_cover"], b["want_source"] = True, "you"
        self.save()
        return n

    def ensure_new_cover(self, bid: str) -> Path:
        b = self.books[bid]
        if not self.custom_cover(bid):
            pic = self.cover_bytes(bid, ignore_custom=True)
            thumb = self.reader_thumb_file(bid)
            if pic:
                self.make_banded_cover(bid)
            elif b.get("format") == "pdf" and b.get("page1_is_cover") and thumb:
                self.set_cover(bid, make_banded_cover(thumb.read_bytes(), b["title"], b.get("authors") or [],
                                                      self.text_cover_size(bid)), ".jpg", source="banded")
            else:
                self.make_text_cover(bid)
            b["page1_is_cover"] = False
            b["built"] = None
        out = self.ws / "out" / b["device_path"]
        if not b.get("built") or not out.exists():
            out = self.build(bid)
            b["sent"] = None
            self.save()
        return out

    def restore_original(self, bid: str) -> str:
        """Put the untouched original back on the book reader (from library/originals) and park our cover."""
        import hashlib
        b = self.books[bid]
        reader = Path(self.data["last_import"]["reader"])
        rel = b["device_path"]
        orig, dst = self.ws / "originals" / rel, reader / rel
        c = self.custom_cover(bid)
        if c:
            os.replace(c, c.with_name("cover_unused" + c.suffix))
        b["built"], b["sent"] = None, None
        if not orig.exists():
            self.save()
            return "original already on the book reader"
        md5 = lambda p: hashlib.md5(Path(p).read_bytes()).hexdigest()
        if md5(dst) == md5(orig):
            self.save()
            return "original already on the book reader"
        shutil.copyfile(orig, dst)
        if md5(dst) != md5(orig):
            raise IOError("restoring the original did not verify")
        self.redraw_on_reader(bid)
        self.save()
        return "original restored"

    def convert_book(self, bid: str, target: str) -> Path:
        """Make a converted copy (kept in library/converted until you click Apply to book reader)."""
        from . import convert
        b = self.books[bid]
        fmt = b.get("format", "epub")
        if target not in convert.targets_for(fmt, b["device_path"]):
            raise ValueError(f"can't convert this book to {target}")
        reader = Path(self.data["last_import"]["reader"])
        src = self.book_dir(bid) / "original.epub" if fmt == "epub" else \
            (self.source_file(bid) if fmt == "pdf" else reader / b["device_path"])
        if fmt == "epub" and (self.ws / "originals" / b["device_path"]).exists():
            src = self.ws / "originals" / b["device_path"]
        if not src.exists():
            raise FileNotFoundError("plug in the book reader first: this book is read from it")
        name = convert.output_name(b["device_path"], target)
        dst = self.ws / "converted" / name
        cover = None
        c = self.custom_cover(bid)
        if c and fmt == "pdf":
            cover = c.read_bytes()
        convert.convert(src, fmt, target, dst, b["title"], b.get("authors") or [], cover)
        b.setdefault("conversions", {})[target] = {
            "file": str(dst), "reader_path": name, "sent": None,
            "at": datetime.now().isoformat(timespec="seconds")}
        self.save()
        return dst

    def conversions_pending(self, bid: str) -> list[str]:
        return [t for t, c in (self.books[bid].get("conversions") or {}).items() if not c.get("sent")]

    def send_conversion(self, bid: str, target: str) -> str:
        """Copy a converted book onto the book reader as an extra file (the original stays)."""
        import hashlib
        b = self.books[bid]
        c = b["conversions"][target]
        reader = Path(self.data["last_import"]["reader"])
        src, rel = Path(c["file"]), c["reader_path"]
        dst = reader / rel
        md5 = lambda p: hashlib.md5(Path(p).read_bytes()).hexdigest()
        if dst.exists() and md5(dst) != md5(src):  # never overwrite another book
            stem, dot, ext = rel.partition(".")
            rel = f"{stem} (converted).{ext}" if dot else rel + " (converted)"
            dst = reader / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if md5(dst) != md5(src):
            raise IOError("the converted copy on the book reader does not match")
        c["sent"], c["reader_path"] = datetime.now().isoformat(timespec="seconds"), rel
        self.save()
        return rel

    def pending(self, bid: str) -> bool:
        """Something still has to be done on the book reader for this book."""
        if self.books[bid].get("delete"):
            return True
        return self.new_book_pending(bid) or self.cover_pending(bid) or bool(self.conversions_pending(bid))

    def set_delete(self, bid: str, value: bool):
        """Mark a book to be deleted from the book reader when you click Apply (or unmark it).
        A book you added but never put on the book reader is simply forgotten."""
        if value and self.new_book_pending(bid):
            self.remove_new_book(bid)
            return
        self.books[bid]["delete"] = bool(value)
        self.save()

    def delete_from_reader(self, bid: str) -> str:
        """Delete the book's file from the book reader. A copy is kept in library/deleted first and checked,
        so a deleted book can always be put back."""
        b = self.books[bid]
        reader = Path(self.data["last_import"]["reader"])
        if not (reader / ".kobo").exists():
            raise FileNotFoundError("connect the book reader first")
        rel = b["device_path"]
        src, keep = reader / rel, self.ws / "deleted" / rel
        md5 = lambda p: hashlib.md5(Path(p).read_bytes()).hexdigest()
        if src.exists():
            keep.parent.mkdir(parents=True, exist_ok=True)
            if not keep.exists() or md5(keep) != md5(src):
                shutil.copy2(src, keep)
            if md5(keep) != md5(src):
                raise IOError("the safety copy did not verify, so the book was not deleted")
            src.unlink()
        shutil.rmtree(self.book_dir(bid), ignore_errors=True)
        del self.books[bid]
        self.save()
        return str(keep)

    def new_book_pending(self, bid: str) -> bool:
        nb = self.books[bid].get("new_book")
        return bool(nb) and not nb.get("sent")

    # -- add a book from this computer; it is copied to the book reader when you click Apply
    ADD_TYPES = (".epub", ".pdf", ".mobi", ".azw3", ".azw")

    def add_book(self, name: str, data: bytes, reader: Path) -> str:
        """Keep the book in the library as a new book. MOBI/AZW3 are converted to EPUB first,
        because the book reader can't open them. Nothing is written to the book reader here."""
        from . import convert
        name = unicodedata.normalize("NFC", name.replace("\\", "/").split("/")[-1]).strip()
        name = re.sub(r'[\x00-\x1f:*?"<>|]', "", name).lstrip(". ")
        low = name.lower()
        if not low.endswith(self.ADD_TYPES):
            raise ValueError("Only EPUB, KEPUB, PDF, MOBI and AZW3 books can be added")
        if low.endswith(".pdf") and not data.startswith(b"%PDF"):
            raise ValueError("this is not a PDF file")
        if low.endswith(".epub") and not data.startswith(b"PK"):
            raise ValueError("this is not an EPUB file")
        incoming = self.ws / "incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        from_mobi = low.endswith((".mobi", ".azw3", ".azw"))
        if from_mobi:
            src = incoming / name
            src.write_bytes(data)
            title, authors = title_from_filename(name)
            out = incoming / (re.sub(r"\.(mobi|azw3?)$", "", name, flags=re.I) + ".epub")
            convert.convert(src, "mobi", "epub", out, title, authors)
            data, name = out.read_bytes(), out.name
            os.replace(out, incoming / (out.name + ".converted"))
        digest = hashlib.md5(data).hexdigest()
        stem, ext = (name[:-len(".kepub.epub")], ".kepub.epub") if name.lower().endswith(".kepub.epub") \
            else os.path.splitext(name)
        rel, n = name, 1
        while True:  # never replace a book that is already on the book reader or waiting to be added
            bid = hashlib.sha1(rel.encode()).hexdigest()[:12]
            on_reader = reader / rel
            if on_reader.exists() and hashlib.md5(on_reader.read_bytes()).hexdigest() == digest:
                raise ValueError("this book is already on your book reader")
            if any((o.get("new_book") or {}).get("md5") == digest for o in self.books.values()):
                raise ValueError("you already added this book")
            other = self.books.get(bid)
            if not on_reader.exists() and not other:
                break
            n += 1
            rel = f"{stem} ({n}){ext}"
        is_pdf = ext.lower() == ".pdf"
        d = self.book_dir(bid)
        d.mkdir(parents=True, exist_ok=True)
        f = d / ("new.pdf" if is_pdf else "original.epub")
        f.write_bytes(data)
        meta = read_pdf(f) if is_pdf else read_epub(f)
        fn_title, fn_authors = title_from_filename(rel)
        if is_pdf:
            title = fn_title if fn_authors or not meta["title"] else meta["title"]
            authors = _fuller_authors(fn_authors, meta["authors"]) or meta["authors"]
            pages, est = meta.get("pages"), False
        else:
            title = meta["title"] or fn_title
            authors = [clean_author(x) for x in meta["authors"]] or fn_authors
            pages = max(1, round(meta["chars"] / CHARS_PER_PAGE)) if meta.get("chars") else None
            est = bool(pages)
        year = re.match(r"\d{4}", meta.get("date") or "")
        self.books[bid] = {
            "id": bid, "edited": False, "device_path": rel, "content_id": content_id(rel), "reading": None,
            "format": "pdf" if is_pdf else "epub", "kepub": rel.lower().endswith(".kepub.epub"),
            "filename_title": fn_title, "filename_authors": fn_authors, "title": title, "authors": authors,
            "file_title": meta["title"], "file_authors": meta["authors"], "file_cover": meta.get("cover"),
            "page_size": meta.get("page_size"), "pages": meta.get("pages"), "encrypted": meta.get("encrypted"),
            "epub_version": meta.get("version"), "error": meta["error"], "cover_small": False,
            "info": {"pages": pages, "pages_estimated": est,
                     "publisher": _clean(meta["publisher"]) if meta.get("publisher") else None,
                     "year": year.group(0) if year else None, "language": meta.get("language"),
                     "isbn": meta.get("isbn"), "description": None},
            "new_book": {"file": str(f), "md5": digest, "added": datetime.now().isoformat(timespec="seconds"),
                         "sent": None, "from_mobi": from_mobi},
        }
        self.save()
        return bid

    def remove_new_book(self, bid: str):
        """Forget a book you added but haven't put on the book reader yet (only bookshelf's own copy is removed)."""
        if not self.new_book_pending(bid):
            raise ValueError("this book is already on your book reader; bookshelf doesn't delete books there")
        shutil.rmtree(self.book_dir(bid), ignore_errors=True)
        del self.books[bid]
        self.save()

    def send_new_book(self, bid: str) -> str:
        b = self.books[bid]
        nb = b["new_book"]
        reader = Path(self.data["last_import"]["reader"])
        src, dst = Path(nb["file"]), reader / b["device_path"]
        md5 = lambda p: hashlib.md5(Path(p).read_bytes()).hexdigest()
        if dst.exists() and md5(dst) != nb["md5"]:
            raise IOError(f"another file called {b['device_path']} is on the book reader now; it was not replaced")
        if not dst.exists():
            shutil.copyfile(src, dst)
        if md5(dst) != nb["md5"]:
            raise IOError("the copy on the book reader does not match")
        nb["sent"] = datetime.now().isoformat(timespec="seconds")
        self.save()
        return "added"

    def cover_pending(self, bid: str) -> bool:
        b = self.books[bid]
        if b.get("error"):
            return False
        if self.wants_new_cover(bid):
            return not b.get("sent")
        return b.get("want_new_cover") is False and bool(b.get("sent"))  # only if our cover is on the book reader

    def sync(self, only: str | None = None) -> dict:
        """Make the book reader match your choices. Originals are backed up and every copy is verified."""
        reader = Path(self.data["last_import"]["reader"])
        if not (reader / ".kobo").exists():
            return {"skipped": "book reader not connected"}
        res = {"new_cover": 0, "restored": 0, "errors": []}
        for bid, b in list(self.books.items()):
            if only and bid != only:
                continue
            if not self.pending(bid):
                continue
            try:
                if b.get("delete"):
                    self.delete_from_reader(bid)
                    res["deleted"] = res.get("deleted", 0) + 1
                    res.setdefault("books", []).append(bid)
                    continue
                if self.new_book_pending(bid):
                    self.send_new_book(bid)
                    res["added"] = res.get("added", 0) + 1
                if self.cover_pending(bid):
                    if self.wants_new_cover(bid):
                        self.ensure_new_cover(bid)
                        self.send_to_reader(bid)
                        res["new_cover"] += 1
                    else:
                        self.restore_original(bid)
                        res["restored"] += 1
                for target in self.conversions_pending(bid):
                    self.send_conversion(bid, target)
                    res["converted"] = res.get("converted", 0) + 1
                res.setdefault("books", []).append(bid)
            except Exception as e:
                res["errors"].append(f"{b['title'][:50]}: {e}")
        return res

    def use_own_cover(self, bid: str):
        """Take the cover image already inside an EPUB and make it the book reader-visible first page."""
        c = self.cover_bytes(bid, ignore_custom=True)
        if not c:
            raise ValueError("this book has no cover image inside")
        ext = ".png" if c[1] == "image/png" else ".jpg"
        self.set_cover(bid, c[0], ext, source="file")

    def needs_build(self, bid: str) -> bool:
        b = self.books[bid]
        if b.get("page1_is_cover") and not self.custom_cover(bid):
            return False
        return bool(b.get("edited") or self.custom_cover(bid))

    def export_reading(self) -> tuple[Path, Path]:
        csv_path = self.ws / "reading_state.csv"
        json_path = self.ws / "annotations.json"
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["title", "authors", "status", "percent", "last_read", "highlights_notes",
                        "collections", "device_path"])
            for b in sorted(self.books.values(), key=lambda x: (x.get("title") or "").lower()):
                r = b.get("reading") or {}
                w.writerow([b.get("title"), "; ".join(b.get("authors") or []), r.get("status", "unknown"),
                            r.get("percent", ""), r.get("last_read", ""), len(r.get("annotations", [])),
                            "; ".join(r.get("collections", [])), b["device_path"]])
        ann = {b["title"]: (b.get("reading") or {}).get("annotations", [])
               for b in self.books.values() if (b.get("reading") or {}).get("annotations")}
        json_path.write_text(json.dumps(ann, indent=2, ensure_ascii=False))
        return csv_path, json_path


# --------------------------------------------------------------------------- Online lookup

def _get(url: str, timeout=15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def openlibrary_search(title: str, author: str | None, limit: int = 8) -> list[dict]:
    """Search Open Library; return candidates with title, authors, year, cover URL."""
    params = {"title": title, "limit": str(limit),
              "fields": "title,author_name,first_publish_year,cover_i,key"}
    if author:
        params["author"] = author
    data = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params)))
    out = []
    for d in data.get("docs", []):
        cid = d.get("cover_i")
        out.append({
            "title": d.get("title"),
            "authors": d.get("author_name") or [],
            "year": d.get("first_publish_year"),
            "cover_url": f"https://covers.openlibrary.org/b/id/{cid}-L.jpg" if cid else None,
            "thumb_url": f"https://covers.openlibrary.org/b/id/{cid}-M.jpg" if cid else None,
        })
    return out


NUMBER_WORDS = {"1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven",
                "8": "eight", "9": "nine", "10": "ten", "12": "twelve", "21": "twenty-one", "48": "forty-eight"}
NOT_THE_BOOK = re.compile(r"\b(summary|summaries|study guide|guide to|workbook|analysis|notes on|cliffs?notes|"
                          r"sparknotes|quicklet|book review|key takeaways|a review|critique|insights from|"
                          r"conversation starters|trivia|quiz)\b", re.I)


def _words(s: str) -> set[str]:
    s = s.lower().replace("-", " ")
    for d, w in NUMBER_WORDS.items():
        s = re.sub(rf"\b{d}\b", w, s)
    return {w for w in re.findall(r"[a-z0-9]+", s) if w not in {"the", "a", "an", "of", "and", "to", "in"}}


def _words_ordered(s: str) -> list[str]:
    s = s.lower().replace("-", " ")
    for d, w in NUMBER_WORDS.items():
        s = re.sub(rf"\b{d}\b", w, s)
    return [w for w in re.findall(r"[a-z0-9]+", s) if w not in {"the", "a", "an", "of", "and", "to", "in"}]


def _score(cand_title: str, cand_authors: list[str], title: str, author: str | None, editions: int = 0) -> float:
    want, got = _words(title.split(":")[0]), _words(cand_title.split(":")[0])
    if not want or not got:
        return 0
    compact = lambda ws: "".join(sorted(ws))
    joined_want = "".join(_words_ordered(title.split(":")[0]))
    joined_got = "".join(_words_ordered(cand_title.split(":")[0]))
    if joined_want == joined_got:          # "Call of the Wild" == "The Call of the Wild"
        overlap, extra = 1.0, 0.0
    else:
        overlap = len(want & got) / len(want)
        extra = len(got - want) / max(1, len(got))
    if overlap < 0.7:
        return -10                          # a different book
    score = overlap * 3 - extra
    if author:
        last = author.split()[-1].lower()
        if any(last in a.lower() for a in cand_authors):
            score += 3
        elif cand_authors:
            score -= 2
    if NOT_THE_BOOK.search(cand_title) and not NOT_THE_BOOK.search(title):
        score -= 5
    score += min(editions, 50) / 50  # well-known editions first
    return score


def _ol_search(params: dict) -> list[dict]:
    params = {**params, "limit": "25",
              "fields": "title,author_name,first_publish_year,cover_i,edition_count,key"}
    data = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params)))
    out = []
    for d in data.get("docs", []):
        cid = d.get("cover_i")
        if cid:
            out.append({"title": d.get("title") or "", "authors": d.get("author_name") or [],
                        "year": d.get("first_publish_year"), "editions": d.get("edition_count") or 0,
                        "source": "Open Library",
                        "cover_url": f"https://covers.openlibrary.org/b/id/{cid}-L.jpg",
                        "thumb_url": f"https://covers.openlibrary.org/b/id/{cid}-M.jpg"})
    return out


def _google_search(title: str, author: str | None) -> list[dict]:
    q = f'intitle:{title.split(":")[0]}' + (f" inauthor:{author.split()[-1]}" if author else "")
    data = json.loads(_get("https://www.googleapis.com/books/v1/volumes?" + urllib.parse.urlencode(
        {"q": q, "maxResults": "20", "printType": "books"})))
    out = []
    for it in data.get("items", []):
        v = it.get("volumeInfo", {})
        img = (v.get("imageLinks") or {}).get("thumbnail") or (v.get("imageLinks") or {}).get("smallThumbnail")
        if not img:
            continue
        img = img.replace("http://", "https://").replace("&edge=curl", "")
        out.append({"title": v.get("title", "") + (": " + v["subtitle"] if v.get("subtitle") else ""),
                    "authors": v.get("authors") or [], "year": (v.get("publishedDate") or "")[:4] or None,
                    "editions": 0, "source": "Google Books",
                    "cover_url": re.sub(r"zoom=\d", "zoom=1", img) + "&fife=w800-h1200", "thumb_url": img})
    return out


def find_covers(title: str, author: str | None, limit: int = 6) -> list[dict]:
    """Search Open Library and Google Books with a few spellings of the title, drop summaries/study
    guides and other books, and return the best matches first."""
    short = title.split(":")[0].strip()
    variants = {short}
    words = short
    for d, w in NUMBER_WORDS.items():
        words = re.sub(rf"\b{d}\b", w.capitalize(), words)
    variants.add(words)
    found, errors = [], []
    for t in variants:
        for params in ([{"title": t, "author": author}] if author else []) + [{"title": t}]:
            try:
                found += _ol_search({k: v for k, v in params.items() if v})
            except Exception as e:
                errors.append(e)
    try:
        found += _google_search(short, author)
    except Exception as e:
        errors.append(e)
    if not found and errors:
        raise errors[0]
    seen, ranked = set(), []
    for c in sorted(found, key=lambda c: -_score(c["title"], c["authors"], title, author, c["editions"])):
        if c["cover_url"] in seen:
            continue
        seen.add(c["cover_url"])
        c["score"] = round(_score(c["title"], c["authors"], title, author, c["editions"]), 2)
        if c["score"] >= 2:  # must clearly be this book (title words + right author)
            ranked.append(c)
    return ranked[:limit]


def openlibrary_details(title: str, author: str | None, isbn: str | None = None) -> dict:
    """Publisher, first year, place, page count and cover of the best Open Library match."""
    fields = "title,author_name,first_publish_year,publisher,publish_place,number_of_pages_median,cover_i,key,isbn"
    params = {"fields": fields, "limit": "5"}
    if isbn:
        params["isbn"] = isbn
    else:
        params["title"] = title.split(":")[0]
        if author:
            params["author"] = author
    docs = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params))).get("docs", [])
    if not docs and isbn:
        return openlibrary_details(title, author, None)
    if not docs:
        return {"match": None}
    d = docs[0]
    return {
        "match": d.get("title"), "ol_key": d.get("key"),
        "year": d.get("first_publish_year"),
        "publisher": (d.get("publisher") or [None])[0],
        "place": (d.get("publish_place") or [None])[0],
        "pages": d.get("number_of_pages_median"),
        "cover_url": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-L.jpg" if d.get("cover_i") else None,
    }


def wikidata_author_country(name: str) -> dict:
    """Country of citizenship of a person on Wikidata, with ISO code for the flag."""
    api = "https://www.wikidata.org/w/api.php?"
    hits = json.loads(_get(api + urllib.parse.urlencode(
        {"action": "wbsearchentities", "search": name, "language": "en", "type": "item",
         "limit": "5", "format": "json"}))).get("search", [])
    ids = [h["id"] for h in hits]
    if not ids:
        return {"country": None}
    ents = json.loads(_get(api + urllib.parse.urlencode(
        {"action": "wbgetentities", "ids": "|".join(ids), "props": "claims", "format": "json"}))).get("entities", {})

    def claim_ids(ent, prop):
        return [c["mainsnak"].get("datavalue", {}).get("value", {}).get("id")
                for c in ent.get("claims", {}).get(prop, [])]

    for qid in ids:  # first search hit that is a human with a citizenship
        ent = ents.get(qid, {})
        if "Q5" in claim_ids(ent, "P31"):
            countries = [c for c in claim_ids(ent, "P27") if c]
            if not countries:
                return {"country": None, "author_qid": qid}
            cid = countries[-1]  # latest listed citizenship
            c = json.loads(_get(api + urllib.parse.urlencode(
                {"action": "wbgetentities", "ids": cid, "props": "claims|labels", "languages": "en",
                 "format": "json"})))["entities"][cid]
            iso = c.get("claims", {}).get("P297", [{}])[0].get("mainsnak", {}).get("datavalue", {}).get("value")
            return {"country": c.get("labels", {}).get("en", {}).get("value"), "iso": iso, "author_qid": qid}
    return {"country": None}


def download_image(url: str) -> tuple[bytes, str]:
    if not url.startswith(("https://covers.openlibrary.org/", "https://books.google.com/",
                           "https://books.googleusercontent.com/")):
        raise ValueError("only Open Library and Google Books cover URLs are allowed")
    data = _get(url)
    if len(data) < 1000:  # Open Library returns a tiny placeholder for missing images
        raise ValueError("no image at that URL")
    ext = ".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg"
    return data, ext


# --------------------------------------------------------------------------- Text cover

FONT_CANDIDATES = {
    True: ["/System/Library/Fonts/Supplemental/Georgia Bold.ttf", "/Library/Fonts/Georgia Bold.ttf", r"C:\Windows\Fonts\georgiab.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    False: ["/System/Library/Fonts/Supplemental/Georgia.ttf", "/Library/Fonts/Georgia.ttf", r"C:\Windows\Fonts\georgia.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
}


def _font(size, bold=True):
    from PIL import ImageFont
    for f in FONT_CANDIDATES[bold] + FONT_CANDIDATES[not bold]:
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size=size)


def _wrap(draw, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def make_banded_cover(picture: bytes, title: str, authors: list[str], size=(1264, 1680)) -> bytes:
    """Top: the original cover picture. Bottom: white band with the title and author in large type,
    so the book is recognisable and readable as a small e-ink thumbnail."""
    from PIL import Image, ImageDraw
    W, H = size
    img = Image.new("RGB", size, "white")
    band_top = int(H * 0.58)
    pic = Image.open(io.BytesIO(picture)).convert("RGB")
    # cover the top area (crop to fill, keep the centre)
    tw, th = W, band_top
    f = max(tw / pic.width, th / pic.height)
    pic = pic.resize((int(pic.width * f) + 1, int(pic.height * f) + 1), Image.LANCZOS)
    left, top = (pic.width - tw) // 2, (pic.height - th) // 3
    img.paste(pic.crop((left, top, left + tw, top + th)), (0, 0))
    d = ImageDraw.Draw(img)
    d.line([0, band_top, W, band_top], fill="black", width=6)
    margin = int(W * 0.08)
    main = title.partition(": ")[0]
    area_h = H * 0.27
    for fs in range(int(W * 0.11), 40, -4):
        font = _font(fs)
        lines = _wrap(d, main, font, W - 2 * margin)
        lh = int(fs * 1.15)
        if len(lines) * lh <= area_h and all(d.textlength(x, font=font) <= W - 2 * margin for x in lines):
            break
    y = band_top + int(H * 0.035)
    for ln in lines:
        d.text(((W - d.textlength(ln, font=font)) / 2, y), ln, font=font, fill="black")
        y += lh
    afont = _font(int(W * 0.05), bold=False)
    author = ", ".join(authors)
    ay = max(int(H * 0.92), y + 20)
    for ln in _wrap(d, author, afont, W - 2 * margin)[:1]:
        d.text(((W - d.textlength(ln, font=afont)) / 2, ay), ln, font=afont, fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def make_text_cover(title: str, authors: list[str], size=(1264, 1680)) -> bytes:
    """Plain white cover with the title and author: crisp on e-ink, easy to read as a thumbnail."""
    from PIL import Image, ImageDraw
    W, H = size
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    margin = int(W * 0.1)
    main, _, sub = title.partition(": ")
    if not sub and len(title) > 60 and " - " in title:
        main, _, sub = title.partition(" - ")
    # main title: largest size that fits in ~45% of the height
    for fs in range(int(W * 0.12), 40, -6):
        font = _font(fs)
        lines = _wrap(d, main, font, W - 2 * margin)
        line_h = int(fs * 1.18)
        if len(lines) * line_h <= H * 0.45 and all(d.textlength(x, font=font) <= W - 2 * margin for x in lines):
            break
    y = int(H * 0.2)
    for ln in lines:
        d.text(((W - d.textlength(ln, font=font)) / 2, y), ln, font=font, fill="black")
        y += line_h
    if sub:
        sfont = _font(max(40, int(fs * 0.42)), bold=False)
        y += int(fs * 0.3)
        for ln in _wrap(d, sub, sfont, W - 2 * margin)[:4]:
            d.text(((W - d.textlength(ln, font=sfont)) / 2, y), ln, font=sfont, fill=(70, 70, 70))
            y += int(sfont.size * 1.25)
    d.line([W * 0.4, y + 50, W * 0.6, y + 50], fill="black", width=3)
    afont = _font(int(W * 0.055), bold=False)
    ay = max(int(H * 0.82), y + 110)
    for ln in _wrap(d, ", ".join(authors), afont, W - 2 * margin)[:2]:
        d.text(((W - d.textlength(ln, font=afont)) / 2, ay), ln, font=afont, fill="black")
        ay += int(afont.size * 1.3)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()
