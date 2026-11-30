from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from .readers import KoboReader, ReaderAdapter
from .catalog import openlibrary_details, wikidata_author_country
from .covers import make_banded_cover, make_text_cover
from .epub import IMAGE_TYPES, epub_cover_bytes, read_epub, write_fixed_epub
from .pdf import read_pdf, write_fixed_pdf
from .titles import JUNK_PUBLISHER, _clean, _fuller_authors, clean_author, title_from_filename


SMALL_COVER_PX = 200
CHARS_PER_PAGE = 1800


def _md5(p) -> str:
    for _ in range(5):
        try:
            return hashlib.md5(Path(p).read_bytes()).hexdigest()
        except FileNotFoundError:
            time.sleep(1)
    raise FileNotFoundError(p)


def _copy_checked(src, dst) -> None:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and not dst.name.isascii():
        shutil.copyfile(src, dst)
        if _md5(dst) != _md5(src):
            raise IOError(f"the copy of {dst.name} did not verify")
        return
    tmp = dst.parent / f".bookshelf-{os.getpid()}.tmp"
    shutil.copyfile(src, tmp)
    if _md5(tmp) != _md5(src):
        tmp.unlink(missing_ok=True)
        raise IOError(f"the copy of {dst.name} did not verify")
    os.replace(tmp, dst)


class Library:

    def __init__(self, workspace: Path, adapter: ReaderAdapter | None = None):
        self.ws = Path(workspace)
        self.adapter = adapter or KoboReader()
        self.ws.mkdir(parents=True, exist_ok=True)
        self.file = self.ws / "library.json"
        self.data = json.loads(self.file.read_text()) if self.file.exists() else {"books": {}}
        self._relocate()
        self._upgrade_names()

    def _upgrade_names(self):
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
        old = self.data.get("ws")
        if not old:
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

    def import_from_reader(self, reader: Path, copy_files: bool = True, progress=None) -> dict:
        reader = Path(reader)
        db_backup = self.adapter.backup_reading_data(reader, self.ws)
        state = self.adapter.read_reading_state(db_backup) if db_backup else {}
        found = self.adapter.list_books(reader)
        added = updated = 0
        for i, rel in enumerate(found):
            if progress:
                progress(i, len(found))
            bid = hashlib.sha1(rel.encode()).hexdigest()[:12]
            src = reader / rel
            cid = self.adapter.book_id(rel)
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
                      "format": "pdf" if is_pdf else ("mobi" if is_mobi else "epub"),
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
                if fn_authors or not meta["title"]:
                    title, authors = fn_title, _fuller_authors(fn_authors, meta["authors"]) or meta["authors"]
                else:
                    title, authors = meta["title"], meta["authors"]
            else:
                meta = read_epub(src)
                if copy_files:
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
            thumb = self.adapter.find_thumbnail(reader, r.get("image_id"))
            if thumb:
                shutil.copyfile(thumb, d / "reader_thumb.tmp")
                os.replace(d / "reader_thumb.tmp", d / "reader_thumb.jpg")
            b["reader_thumb"] = bool(thumb)
            self.books[bid] = b
            try:
                b["reader_check"] = self.check_reader_thumb(bid)
            except Exception as e:
                b["reader_check"] = [f"check failed: {e}"]
        removed = 0
        if found and db_backup:
            on_reader = {unicodedata.normalize("NFC", x) for x in found}
            for bid, b in list(self.books.items()):
                nb = b.get("new_book")
                if nb and not nb.get("sent"):
                    continue
                if unicodedata.normalize("NFC", b.get("device_path") or "") not in on_reader:
                    shutil.rmtree(self.book_dir(bid), ignore_errors=True)
                    del self.books[bid]
                    removed += 1
        self.data["last_import"] = {"reader": str(reader), "reader_type": self.adapter.id,
                                    "at": datetime.now().isoformat(timespec="seconds"),
                                    "db_backup": str(db_backup) if db_backup else None,
                                    "books_on_device": len(found)}
        self.save()
        return {"added": added, "updated": updated, "removed": removed, "db_backup": str(db_backup) if db_backup else None,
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
            return Path(nb["file"])
        if b.get("format") == "pdf":
            src = Path(self.data["last_import"]["reader"]) / b["device_path"]
            if not src.exists():
                raise FileNotFoundError(f"PDFs are read from the book reader; connect it first ({src})")
            return src
        return self.book_dir(bid) / "original.epub"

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
        b = self.books[bid]
        return bool(self.custom_cover(bid) or b.get("file_cover") or b.get("page1_is_cover"))

    def set_page1_is_cover(self, bid: str, value: bool = True):
        b = self.books[bid]
        b["page1_is_cover"] = value
        c = self.custom_cover(bid)
        if value and c:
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
        if b.get("cover_source") == "text":
            self.make_text_cover(bid)
        self.save()

    def build(self, bid: str) -> Path:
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

    def reader_thumb_file(self, bid: str) -> Path | None:
        p = self.book_dir(bid) / "reader_thumb.jpg"
        return p if p.exists() and self.books[bid].get("reader_thumb") else None

    def check_reader_thumb(self, bid: str) -> list[str]:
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
        reader = Path(self.data["last_import"]["reader"])
        if not self.adapter.is_connected(reader):
            raise FileNotFoundError("connect the book reader first")
        iid = (self.books[bid].get("reading") or {}).get("image_id")
        if not iid:
            raise ValueError("the book reader has no record of this book")
        moved = self.adapter.invalidate_thumbnail(reader, iid)
        self.books[bid]["redraw_requested"] = datetime.now().isoformat(timespec="seconds")
        self.books[bid]["reader_thumb"] = False
        self.books[bid]["reader_check"] = ["not drawn yet"]
        self.save()
        return moved

    def set_flag(self, bid: str, flag: str | None, note: str = ""):
        b = self.books[bid]
        b["flag"] = flag
        b["flag_note"] = note
        b["flag_at"] = datetime.now().isoformat(timespec="seconds") if flag else None
        self.save()

    def enrich(self, bid: str) -> dict:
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
        b = self.books[bid]
        c = self.cover_bytes(bid, ignore_custom=True) or self.cover_bytes(bid)
        if not c:
            return self.make_text_cover(bid)
        self.set_cover(bid, make_banded_cover(c[0], b["title"], b.get("authors") or [],
                                              self.text_cover_size(bid)), ".jpg", source="banded")

    def in_fix_list(self, bid: str) -> bool:
        b = self.books[bid]
        if b.get("flag") == "bad_on_reader":
            return True
        if b.get("flag") == "ok":
            return False
        if b.get("error"):
            return False
        fixed_at = b.get("fixed_from_list") or (b.get("built_at") if self.custom_cover(bid) else None)
        if fixed_at:
            return b.get("flag") == "bad_on_reader" and (b.get("flag_at") or "") > fixed_at
        check = b.get("reader_check") or []
        return bool(check) and check != ["not drawn yet"]

    def apply_fix(self, bid: str) -> Path:
        b = self.books[bid]
        if b.get("format") == "pdf" and not self.cover_bytes(bid, ignore_custom=True):
            pic = self.reader_thumb_file(bid)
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
        b = self.books[bid]
        reader = Path(self.data["last_import"]["reader"])
        if not self.adapter.is_connected(reader):
            raise FileNotFoundError("connect the book reader first")
        rel = b["device_path"]
        out, dst = self.ws / "out" / rel, reader / rel
        if not out.exists():
            raise ValueError("build the fixed book first")
        if _md5(dst) == _md5(out):
            b["sent"] = b.get("sent") or datetime.now().isoformat(timespec="seconds")
            self.save()
            return "already on the book reader"
        orig = self.ws / "originals" / rel
        if not orig.exists():
            _copy_checked(dst, orig)
        _copy_checked(out, dst)
        if (b.get("reading") or {}).get("image_id"):
            self.redraw_on_reader(bid)
        b["sent"] = datetime.now().isoformat(timespec="seconds")
        self.save()
        return "sent"

    def wants_new_cover(self, bid: str) -> bool:
        return bool(self.books[bid].get("want_new_cover"))

    def set_want(self, bid: str, value: bool, source: str = "you"):
        b = self.books[bid]
        b["want_new_cover"], b["want_source"] = bool(value), source
        b["want_at"] = datetime.now().isoformat(timespec="seconds")
        if not value and not b.get("sent"):
            c = self.custom_cover(bid)
            if c:
                os.replace(c, c.with_name("cover_unused" + c.suffix))
            b["built"] = None
        self.save()

    def auto_mark(self) -> int:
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
        if _md5(dst) == _md5(orig):
            self.save()
            return "original already on the book reader"
        _copy_checked(orig, dst)
        if (b.get("reading") or {}).get("image_id"):
            self.redraw_on_reader(bid)
        self.save()
        return "original restored"

    def convert_book(self, bid: str, target: str) -> Path:
        from . import convert
        b = self.books[bid]
        fmt = b.get("format", "epub")
        if target not in convert.TARGETS.get(fmt, []):
            raise ValueError(f"can't convert this book to {target}")
        src = self.book_dir(bid) / "original.epub" if fmt == "epub" else self.source_file(bid)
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
        b = self.books[bid]
        c = b["conversions"][target]
        reader = Path(self.data["last_import"]["reader"])
        src, rel = Path(c["file"]), c["reader_path"]
        dst = reader / rel
        if dst.exists() and _md5(dst) != _md5(src):
            stem, ext = posixpath.splitext(rel)
            n = 1
            while True:
                rel = f"{stem} (converted{'' if n == 1 else f' {n}'}){ext}"
                dst = reader / rel
                if not dst.exists() or _md5(dst) == _md5(src):
                    break
                n += 1
        _copy_checked(src, dst)
        c["sent"], c["reader_path"] = datetime.now().isoformat(timespec="seconds"), rel
        self.save()
        return rel

    def pending(self, bid: str) -> bool:
        if self.books[bid].get("delete"):
            return True
        return self.new_book_pending(bid) or self.cover_pending(bid) or bool(self.conversions_pending(bid))

    def set_delete(self, bid: str, value: bool):
        if value and self.new_book_pending(bid):
            self.remove_new_book(bid)
            return
        self.books[bid]["delete"] = bool(value)
        self.save()

    def delete_from_reader(self, bid: str) -> str:
        b = self.books[bid]
        reader = Path(self.data["last_import"]["reader"])
        if not self.adapter.is_connected(reader):
            raise FileNotFoundError("connect the book reader first")
        rel = b["device_path"]
        src, keep = reader / rel, self.ws / "deleted" / rel
        if src.exists():
            if not keep.exists() or _md5(keep) != _md5(src):
                _copy_checked(src, keep)
            src.unlink()
        shutil.rmtree(self.book_dir(bid), ignore_errors=True)
        del self.books[bid]
        self.save()
        return str(keep)

    def new_book_pending(self, bid: str) -> bool:
        nb = self.books[bid].get("new_book")
        return bool(nb) and not nb.get("sent")

    ADD_TYPES = (".epub", ".pdf")

    def add_book(self, name: str, data: bytes, reader: Path) -> str:
        name = unicodedata.normalize("NFC", name.replace("\\", "/").split("/")[-1]).strip()
        name = re.sub(r'[\x00-\x1f:*?"<>|]', "", name).lstrip(". ")
        low = name.lower()
        if not low.endswith(self.ADD_TYPES):
            raise ValueError("Only EPUB and PDF books can be added")
        if low.endswith(".pdf") and not data.startswith(b"%PDF"):
            raise ValueError("this is not a PDF file")
        if low.endswith(".epub") and not data.startswith(b"PK"):
            raise ValueError("this is not an EPUB file")
        digest = hashlib.md5(data).hexdigest()
        stem, ext = (name[:-len(".kepub.epub")], ".kepub.epub") if name.lower().endswith(".kepub.epub") \
            else os.path.splitext(name)
        rel, n = name, 1
        while True:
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
            "id": bid, "edited": False, "device_path": rel, "content_id": self.adapter.book_id(rel), "reading": None,
            "format": "pdf" if is_pdf else "epub",
            "filename_title": fn_title, "filename_authors": fn_authors, "title": title, "authors": authors,
            "file_title": meta["title"], "file_authors": meta["authors"], "file_cover": meta.get("cover"),
            "page_size": meta.get("page_size"), "pages": meta.get("pages"), "encrypted": meta.get("encrypted"),
            "epub_version": meta.get("version"), "error": meta["error"], "cover_small": False,
            "info": {"pages": pages, "pages_estimated": est,
                     "publisher": _clean(meta["publisher"]) if meta.get("publisher") else None,
                     "year": year.group(0) if year else None, "language": meta.get("language"),
                     "isbn": meta.get("isbn"), "description": None},
            "new_book": {"file": str(f), "md5": digest, "added": datetime.now().isoformat(timespec="seconds"),
                         "sent": None},
        }
        self.save()
        return bid

    def remove_new_book(self, bid: str):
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
        if dst.exists() and _md5(dst) != nb["md5"]:
            raise IOError(f"another file called {b['device_path']} is on the book reader now; it was not replaced")
        if not dst.exists():
            _copy_checked(src, dst)
        if _md5(dst) != nb["md5"]:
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
        return b.get("want_new_cover") is False and bool(b.get("sent"))

    def sync(self, only: str | None = None) -> dict:
        reader = Path(self.data["last_import"]["reader"])
        if not self.adapter.is_connected(reader):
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
