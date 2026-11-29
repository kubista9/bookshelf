from __future__ import annotations

import io
import os
from pathlib import Path

from .titles import JUNK_TITLE, _split_authors



def _page1_size(reader) -> tuple[float, float]:
    box = reader.pages[0].mediabox
    w, h = float(box.width), float(box.height)
    if (reader.pages[0].get("/Rotate") or 0) % 180:
        w, h = h, w
    return w, h


def read_pdf(path: Path) -> dict:
    info = {"title": None, "authors": [], "page_size": None, "pages": None, "encrypted": False, "error": None}
    try:
        from pypdf import PdfReader
    except ImportError:
        info["missing"] = "pypdf"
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
    from PIL import Image
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(src))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF is password protected")
    w, h = _page1_size(reader)
    img = Image.open(io.BytesIO(cover_page_image(cover, w, h))).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=72.0 * img.width / w)
    writer = PdfWriter(clone_from=reader)
    writer.insert_page(PdfReader(buf).pages[0], 0)
    writer.pages[0].scale_to(w, h)
    meta = {k: str(v) for k, v in (reader.metadata or {}).items()}
    meta.update({"/Title": title, "/Author": ", ".join(authors)})
    writer.add_metadata(meta)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    with open(tmp, "wb") as f:
        writer.write(f)
    os.replace(tmp, dst)
