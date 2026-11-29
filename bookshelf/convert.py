from __future__ import annotations

import html
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from pathlib import Path

TARGETS = {"epub": ["pdf"], "pdf": ["epub"]}
LABELS = {"epub": "EPUB", "pdf": "PDF"}
EXPERIMENTAL = {("pdf", "epub")}


def output_name(device_path: str, target: str) -> str:
    base = re.sub(r"(\.kepub)?\.(epub|pdf)$", "", device_path, flags=re.I)
    return base + {"epub": ".epub", "pdf": ".pdf"}[target]



def _xhtml(title: str, body: str) -> str:
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>' + html.escape(title) +
            '</title><style>body{font-family:serif;line-height:1.5;margin:0 4%;} p{margin:0 0 .8em;text-indent:0;}'
            ' h1{font-size:1.4em;text-align:center;margin:2em 0 1em;} img{max-width:100%;}</style></head><body>'
            + body + '</body></html>')


def build_epub(dst: Path, title: str, authors: list[str], chapters: list[tuple[str, str]],
               cover: bytes | None = None, lang: str = "en"):
    book_id = "urn:uuid:" + str(uuid.uuid4())
    items, spine, nav = [], [], []
    for i, (ctitle, _) in enumerate(chapters, 1):
        items.append(f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="c{i}"/>')
        nav.append(f'<li><a href="c{i}.xhtml">{html.escape(ctitle or f"Part {i}")}</a></li>')
    meta_cover = ""
    if cover:
        items.append('<item id="cover-img" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>')
        items.append('<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>')
        spine.insert(0, '<itemref idref="cover"/>')
        meta_cover = '<meta name="cover" content="cover-img"/>'
    creators = "".join(f"<dc:creator>{html.escape(a)}</dc:creator>" for a in authors)
    opf = f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="id">{book_id}</dc:identifier><dc:title>{html.escape(title)}</dc:title>{creators}
    <dc:language>{lang}</dc:language><meta property="dcterms:modified">2000-01-01T00:00:00Z</meta>{meta_cover}
  </metadata>
  <manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>{"".join(items)}</manifest>
  <spine>{"".join(spine)}</spine>
</package>'''
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    with zipfile.ZipFile(tmp, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile '
                   'full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
                   zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", _xhtml("Contents", '<nav xmlns:epub="http://www.idpf.org/2007/ops" '
                   'epub:type="toc"><ol>' + "".join(nav) + "</ol></nav>").replace(
                   '<html xmlns="http://www.w3.org/1999/xhtml">',
                   '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'),
                   zipfile.ZIP_DEFLATED)
        for i, (ctitle, body) in enumerate(chapters, 1):
            z.writestr(f"OEBPS/c{i}.xhtml", _xhtml(ctitle or title, body), zipfile.ZIP_DEFLATED)
        if cover:
            z.writestr("OEBPS/cover.jpg", cover, zipfile.ZIP_STORED)
            z.writestr("OEBPS/cover.xhtml", _xhtml("Cover", '<div style="text-align:center"><img src="cover.jpg" '
                       'alt="Cover" style="height:100%"/></div>'), zipfile.ZIP_DEFLATED)
    os.replace(tmp, dst)



CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]


def _chrome() -> str:
    win = [os.path.join(base, rel)
           for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if (base := os.environ.get(var))
           for rel in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe")]
    for p in CHROME_PATHS + win:
        if os.path.exists(p):
            return p
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                 "microsoft-edge", "chrome", "msedge"):
        if p := shutil.which(name):
            return p
    raise RuntimeError("EPUB to PDF needs Google Chrome (or Chromium/Edge) installed")


def epub_to_pdf(src: Path, dst: Path, title: str) -> Path:
    import xml.etree.ElementTree as ET
    work = Path(tempfile.mkdtemp())
    try:
        with zipfile.ZipFile(src) as z:
            z.extractall(work)
        container = ET.parse(work / "META-INF/container.xml").getroot()
        opf_rel = container.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile").attrib["full-path"]
        opf = ET.parse(work / opf_rel).getroot()
        ns = "{http://www.idpf.org/2007/opf}"
        manifest = {i.attrib["id"]: i.attrib["href"] for i in opf.iter(ns + "item")}
        base = posixpath.dirname(opf_rel)
        parts = []
        for ref in opf.iter(ns + "itemref"):
            href = manifest.get(ref.attrib.get("idref"))
            if not href:
                continue
            path = work / base / href
            if not path.exists():
                continue
            raw = path.read_text(encoding="utf-8", errors="ignore")
            body = re.search(r"<body[^>]*>(.*)</body>", raw, re.S | re.I)
            body = body.group(1) if body else raw
            body = re.sub(r"<script\b.*?</script\s*>|<script\b[^>]*/>", "", body, flags=re.S | re.I)
            folder = posixpath.dirname(posixpath.join(base, href))
            body = re.sub(r'((?:src|xlink:href)=")(?!https?:|data:|/)([^"]+)"',
                          lambda mm: f'{mm.group(1)}{posixpath.normpath(posixpath.join(folder, mm.group(2)))}"', body)
            styles = re.findall(r'<link[^>]+href="([^"]+\.css)"', raw)
            for css in styles:
                parts.append(f'<link rel="stylesheet" href="{posixpath.normpath(posixpath.join(folder, css))}">')
            parts.append(f'<section style="page-break-after:always">{body}</section>')
        page = work / "_book.html"
        page.write_text("<!DOCTYPE html><html><head><meta charset='utf-8'><title>" + html.escape(title) +
                        "</title><style>@page{size:A5;margin:16mm 14mm} body{font-family:Georgia,serif;font-size:11pt;"
                        "line-height:1.45} img,svg{max-width:100%;height:auto}</style></head><body>"
                        + "".join(parts) + "</body></html>", encoding="utf-8")
        out = work / "_book.pdf"
        subprocess.run([_chrome(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={out}", page.as_uri()],
                       check=True, capture_output=True, timeout=600)
        if not out.exists() or out.stat().st_size < 1000:
            raise RuntimeError("Chrome did not produce a PDF")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out, dst)
        return dst
    finally:
        shutil.rmtree(work, ignore_errors=True)



def pdf_to_epub(src: Path, dst: Path, title: str, authors: list[str], cover: bytes | None = None) -> Path:
    from pypdf import PdfReader
    r = PdfReader(str(src))
    if r.is_encrypted and not r.decrypt(""):
        raise RuntimeError("the PDF is password protected")
    pages = []
    for p in r.pages:
        try:
            pages.append(p.extract_text() or "")
        except Exception:
            pages.append("")
    text_chars = sum(len(t.strip()) for t in pages)
    if text_chars < 200 * max(1, len(pages) // 20):
        raise RuntimeError("this PDF is made of scanned images (no text inside), so it can't be turned into an EPUB")
    chapters, chunk = [], []
    for i, t in enumerate(pages, 1):
        chunk.append(_paragraphs(t))
        if i % 20 == 0 or i == len(pages):
            start = i - len(chunk) + 1
            chapters.append((f"Pages {start}-{i}", "".join(chunk)))
            chunk = []
    build_epub(dst, title, authors, chapters, cover=cover)
    return dst


def _paragraphs(text: str) -> str:
    lines = [l.strip() for l in text.splitlines()]
    paras, cur = [], []
    for l in lines:
        if not l:
            if cur:
                paras.append(" ".join(cur)); cur = []
            continue
        if re.fullmatch(r"\d{1,4}", l):
            continue
        if cur and cur[-1].endswith("-") and l[:1].islower():
            cur[-1] = cur[-1][:-1] + l
        else:
            cur.append(l)
        if l.endswith((".", "?", "!", "”", '"', ":")) and len(l) < 60:
            paras.append(" ".join(cur)); cur = []
    if cur:
        paras.append(" ".join(cur))
    return "".join(f"<p>{html.escape(p)}</p>" for p in paras if p)


def convert(src: Path, fmt: str, target: str, dst: Path, title: str, authors: list[str],
            cover: bytes | None = None) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "epub" and target == "pdf":
        return epub_to_pdf(src, dst, title)
    if fmt == "pdf" and target == "epub":
        return pdf_to_epub(src, dst, title, authors, cover)
    raise ValueError(f"can't convert {fmt} to {target}")
