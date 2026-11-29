from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request


USER_AGENT = "bookshelf/0.2 (personal ebook tool)"


def flag_emoji(code: str | None) -> str:
    if not code or len(code) != 2 or not code.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in code.upper())


def _get(url: str, timeout=15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def openlibrary_search(title: str, author: str | None, limit: int = 8) -> list[dict]:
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
    joined_want = "".join(_words_ordered(title.split(":")[0]))
    joined_got = "".join(_words_ordered(cand_title.split(":")[0]))
    if joined_want == joined_got:
        overlap, extra = 1.0, 0.0
    else:
        overlap = len(want & got) / len(want)
        extra = len(got - want) / max(1, len(got))
    if overlap < 0.7:
        return -10
    score = overlap * 3 - extra
    if author:
        last = author.split()[-1].lower()
        if any(last in a.lower() for a in cand_authors):
            score += 3
        elif cand_authors:
            score -= 2
    if NOT_THE_BOOK.search(cand_title) and not NOT_THE_BOOK.search(title):
        score -= 5
    score += min(editions, 50) / 50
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
        if c["score"] >= 2:
            ranked.append(c)
    return ranked[:limit]


def openlibrary_details(title: str, author: str | None, isbn: str | None = None) -> dict:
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

    for qid in ids:
        ent = ents.get(qid, {})
        if "Q5" in claim_ids(ent, "P31"):
            countries = [c for c in claim_ids(ent, "P27") if c]
            if not countries:
                return {"country": None, "author_qid": qid}
            cid = countries[-1]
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
    if len(data) < 1000:
        raise ValueError("no image at that URL")
    ext = ".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg"
    return data, ext
