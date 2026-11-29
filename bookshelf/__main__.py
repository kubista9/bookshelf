import argparse
import logging
import sys
from pathlib import Path

from .catalog import flag_emoji
from .library import Library
from .server import autofix, serve

USAGE = """bookshelf - a tiny local "Calibre" proof of concept for a book reader.

Usage:
  python3 -m bookshelf import  [--reader PATH]                  # back up reading DB + copy books (read-only on the book reader)
  python3 -m bookshelf report                                   # list books, reading state, missing covers
  python3 -m bookshelf autofix [--offline] [--only pdf|epub]    # cover for books without one (or a tiny one)
  python3 -m bookshelf build   [--only pdf|epub]               # write fixed books to library/out/
  python3 -m bookshelf enrich  [--again]                        # publisher, year, place, pages, author's country (online)
  python3 -m bookshelf flagged                                  # books you marked as wrong on the book reader
  python3 -m bookshelf export                                   # reading_state.csv + annotations.json
  python3 -m bookshelf serve   [--port 8765]                    # web UI
Add --library PATH to use another workspace folder (default: ./library).
"""


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bookshelf", description=USAGE,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["import", "report", "autofix", "build", "export", "serve", "enrich", "flagged"])
    ap.add_argument("--reader", "--kobo", dest="reader", default=None,
                    help="where the book reader is mounted; found automatically if not given (--kobo is a legacy alias)")
    ap.add_argument("--library", default="library")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--offline", action="store_true", help="autofix: text covers only, no internet")
    ap.add_argument("--open", action="store_true", help="serve: open the browser")
    ap.add_argument("--again", action="store_true", help="enrich: also books looked up before")
    ap.add_argument("--only", choices=["pdf", "epub"], help="autofix/build: only this format")
    a = ap.parse_args(argv)
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    lib = Library(Path(a.library))

    if a.command == "import":
        reader = Path(a.reader) if a.reader else lib.adapter.find_connected()
        if not reader or not lib.adapter.is_connected(reader):
            sys.exit("Book reader not found. Plug it in, tap Connect, or pass --reader PATH.")
        r = lib.import_from_reader(reader)
        print(f"{r['books']} books on the book reader ({r['pdf']} PDF; {r['added']} new, {r['updated']} refreshed).")
        print(f"Reading data backed up to: {r['db_backup'] or 'NOT FOUND'}")
        print("Nothing on the book reader was changed.")
    elif a.command == "report":
        rows = sorted(lib.books.values(), key=lambda b: (b.get("title") or "").lower())
        missing = 0
        for b in rows:
            r = b.get("reading") or {}
            cov = "NO COVER" if not lib.has_cover(b["id"]) else ("SMALL" if lib.needs_cover(b["id"]) else "cover")
            missing += cov != "cover"
            st = r.get("status", "?") + (f" {r.get('percent')}%" if r.get("status") == "reading" else "")
            notes = len(r.get("annotations", []))
            print(f"{b.get('format', 'epub'):4} {cov:9} {st:13} {notes:3} notes  {b['title'][:45]:45}  {', '.join(b.get('authors') or [])[:30]}")
        print(f"\n{len(rows)} books, {missing} need a cover (PDFs show page 1 until they get one).")
    elif a.command == "autofix":
        todo = [bid for bid, b in lib.books.items()
                if lib.needs_cover(bid) and (not a.only or b.get("format", "epub") == a.only)]
        for bid in todo:
            how = autofix(lib, bid, online=not a.offline)
            print(f"{how:6}  {lib.books[bid]['title']}")
        print(f"Done: {len(todo)} covers added.")
    elif a.command == "build":
        n = 0
        for bid, b in lib.books.items():
            if lib.needs_build(bid) and (not a.only or b.get("format", "epub") == a.only):
                try:
                    print("built", lib.build(bid).relative_to(lib.ws))
                    n += 1
                except Exception as e:
                    print("FAILED", b["device_path"], "-", str(e)[:120])
        print(f"{n} fixed books in {lib.ws / 'out'} (same file names/folders as on the book reader).")
    elif a.command == "enrich":
        n = 0
        for bid, b in lib.books.items():
            if b.get("online") and not a.again:
                continue
            try:
                r = lib.enrich(bid)
                c = (r.get("author_country") or {})
                print(f"ok   {b['title'][:50]:50} {r.get('year') or '':5} {flag_emoji(c.get('iso'))} {c.get('country') or ''}")
                n += 1
            except Exception as e:
                print(f"FAIL {b['title'][:50]:50} {str(e)[:60]}")
        print(f"{n} books looked up.")
    elif a.command == "flagged":
        rows = [b for b in lib.books.values() if b.get("flag") == "bad_on_reader"]
        for b in rows:
            print(f"{b['title'][:55]:55} {b['device_path'][:60]}  {b.get('flag_note') or ''}")
        print(f"{len(rows)} books marked as wrong on the book reader.")
    elif a.command == "export":
        c, j = lib.export_reading()
        print(f"Wrote {c}\nWrote {j}")
    elif a.command == "serve":
        serve(lib, a.port, a.reader, open_browser=a.open)


if __name__ == "__main__":
    main()
