from __future__ import annotations

import re
import unicodedata
from pathlib import Path


LIBRARY_TAGS = re.compile(r"\s*\((?:z-lib\.org|z-library|libgen(?:\.\w+)?|anna[’']?s archive|pdfdrive(?:\.com)?)\)", re.I)
JUNK_TITLE = re.compile(r"^(microsoft word|untitled|document\d*|book\d*|unknown|title)\b|\.(docx?|pdf|indd|qxd)$", re.I)


def _split_authors(text: str) -> list[str]:
    text = re.sub(r"\[[^\]]*\]", "", text)
    text = re.sub(r"\((?:editor|ed\.|eds\.|translator|trans\.)\)", "", text, flags=re.I)
    text = re.sub(r"\betc\.?", "", text, flags=re.I)
    parts = [p.strip(" .") for p in re.split(r",|;|&|\band\b", text) if p.strip(" .")]
    if len(parts) == 2 and all(" " not in p for p in parts):
        parts = [f"{parts[1]} {parts[0]}"]
    return parts


def _pop_trailing_group(s: str) -> tuple[str, str | None]:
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
    s = unicodedata.normalize("NFC", Path(name).name)
    s = re.sub(r"(\.kepub)?(\.pdf)?\.(epub|pdf|mobi|azw3)$", "", s, flags=re.I)
    s = LIBRARY_TAGS.sub("", s)
    s = re.sub(r"\)-\d+$", ")", s)
    s = LIBRARY_TAGS.sub("", s).strip()
    authors: list[str] = []
    extras: list[str] = []
    while True:
        s, inner = _pop_trailing_group(s)
        if inner is None:
            break
        if re.fullmatch(r"(19|20)\d{2}", inner):
            continue
        if re.search(r"edition|vol(ume)?\b|\bed\.", inner, re.I) or authors:
            extras.insert(0, f"({inner})")
        else:
            authors = _split_authors(inner)
    if not authors:
        if "_-_" in s:
            s, a = s.rsplit("_-_", 1)
            authors = _split_authors(a.replace("_", " "))
        elif re.search(r"\sby\s", s):
            parts = re.split(r"\sby\s", s)
            s, authors = parts[0], _split_authors(parts[-1])
    s = s.replace("__", ": ").replace("_", " ")
    if s.count("-") >= 3 and s.count(" ") <= 2:
        s = s.replace("-", " ")
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = re.sub(r",?\s*\b(19|20)\d{2}$", "", s.strip())
    s = re.sub(r"\s+(final|v\d+)$", "", s, flags=re.I)
    title = " ".join((s + " " + " ".join(extras)).split())
    return title or Path(name).stem, authors


def _fuller_authors(short: list[str], full: list[str]) -> list[str]:
    if short and full:
        text = " ".join(full).lower()
        if all(w.lower() in text for a in short for w in a.split()):
            return full
    return short


def clean_author(a: str) -> str:
    return re.sub(r"^by\s+", "", " ".join(a.split()), flags=re.I)


JUNK_PUBLISHER = re.compile(r"calibre|z-?lib|libgen|pdf ?candy|adobe|acrobat|microsoft|word|downloaded|"
                            r"unknown|www\.|https?:|indesign|quark|ghostscript|itext|pdf", re.I)


def _clean(v):
    v = " ".join(str(v).split()) if v else None
    return v or None
