from __future__ import annotations

import os
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
ET.register_namespace("dc", DC_NS)
ET.register_namespace("opf", OPF_NS)
ET.register_namespace("dcterms", "http://purl.org/dc/terms/")
ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
ET.register_namespace("calibre", "http://calibre.kovidgoyal.net/2009/metadata")
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}


def _opf_path(z: zipfile.ZipFile) -> str:
    root = ET.fromstring(z.read("META-INF/container.xml"))
    el = root.find(f".//{{{CONTAINER_NS}}}rootfile")
    if el is None:
        raise ValueError("no rootfile in container.xml")
    return el.attrib["full-path"]


def read_epub(path: Path) -> dict:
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
            for it in items:
                if "cover-image" in it.attrib.get("properties", "").split():
                    href = it.attrib["href"]
                    break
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
            for it in items:
                if "html" in it.attrib.get("media-type", ""):
                    name = posixpath.normpath(posixpath.join(base, urllib.parse.unquote(it.attrib["href"])))
                    if name in z.namelist():
                        raw = z.read(name).decode("utf-8", "ignore")
                        info["chars"] += len(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)))
    except Exception as e:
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
    m = re.search(r'xmlns:(\w+)="http://purl.org/dc/elements/1.1/"', opf)
    dc = m.group(1) if m else "dc"
    mp = re.search(r"<(\w+:)?metadata\b", opf)
    p = mp.group(1) or "" if mp else ""
    epub3 = bool(re.search(r'<(?:\w+:)?package\b[^>]*\bversion="3', opf))

    creator_re = re.compile(rf"<{dc}:creator\b([^>]*?)(?:/>|>.*?</{dc}:creator>)\s*", re.S)
    first = creator_re.search(opf)
    first_attrs = first.group(1) if first else ("" if epub3 else ' opf:role="aut"')
    opf = creator_re.sub("", opf)
    new_creators = "".join(
        f"<{dc}:creator{first_attrs if i == 0 else ('' if epub3 else ' opf:role=' + chr(34) + 'aut' + chr(34))}>"
        f"{_xml_escape(a)}</{dc}:creator>\n    "
        for i, a in enumerate(authors))

    title_re = re.compile(rf"(<{dc}:title\b[^>]*>).*?(</{dc}:title>)", re.S)
    if title_re.search(opf):
        opf = title_re.sub(lambda mm: mm.group(1) + _xml_escape(title) + mm.group(2), opf, count=1)
        opf = re.sub(rf"(</{dc}:title>)", lambda mm: mm.group(1) + "\n    " + new_creators.rstrip(), opf, count=1)
    else:
        opf = re.sub(rf"(<{p}metadata\b[^>]*>)",
                     lambda mm: mm.group(1) + f"\n    <{dc}:title>{_xml_escape(title)}</{dc}:title>\n    "
                     + new_creators.rstrip(), opf, count=1)

    if cover_href:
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
    ET.fromstring(opf.encode("utf-8"))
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
        return opf[:m.start(1)] + new_ref + opf[m.end(1):]
    return opf[:m.start(1)] + new_ref + "\n    " + first_tag + opf[m.end(1):]


def write_fixed_epub(src: Path, dst: Path, title: str, authors: list[str],
                     cover: bytes | None, cover_ext: str = ".jpg") -> None:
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
