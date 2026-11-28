"""Local web page for bookshelf (http://127.0.0.1:8765). Standard library only.

The page always shows covers as the book reader shows them. When the book reader is plugged in, bookshelf reads it
automatically (read-only) and copies any cover changes you made, so there is nothing to import or send.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import convert as conv
from . import core

UI_DIR = Path(__file__).parent / "ui"
UI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
LOCK = threading.RLock()
CACHE = {}
BOOT = str(time.time())  # changes on every (re)start, so open pages reload themselves
HTTPD = None
STATE = {"demo": False, "real_reader_plugged": False, "boot": BOOT, "progress": None, "version": 0, "reader": "", "connected": False, "busy": None, "last_sync": None, "message": "", "missing": []}


def missing_parts() -> list[str]:
    out = []
    for mod, name in (("PIL", "Pillow"), ("pypdf", "pypdf"), ("mobi", "mobi")):
        try:
            __import__(mod)
        except ImportError:
            out.append(name)
    return out


def bump(message: str | None = None):
    STATE["version"] += 1
    if message is not None:
        STATE["message"] = message


def info_view(b: dict) -> dict:
    loc, on = b.get("info") or {}, b.get("online") or {}
    ac = on.get("author_country") or {}
    est = bool(loc.get("pages_estimated") and not on.get("pages"))
    return {
        "pages": (lambda p: p if isinstance(p, int) and p > 0 else None)(
            loc.get("pages") if not loc.get("pages_estimated") else (on.get("pages") or loc.get("pages"))),
        "pages_estimated": est,
        "publisher": on.get("publisher") or loc.get("publisher"),
        "year": on.get("year") or loc.get("year"),
        "place": on.get("place"),
        "language": loc.get("language"), "isbn": loc.get("isbn"),
        "description": (loc.get("description") or "")[:500],
        "country": ac.get("country"), "flag": core.flag_emoji(ac.get("iso")),
    }


def book_view(lib: core.Library, b: dict) -> dict:
    r = b.get("reading") or {}
    bid = b["id"]
    return {
        "id": bid, "title": b.get("title"), "authors": b.get("authors") or [],
        "format": b.get("format", "epub"), "device_path": b["device_path"],
        "status": r.get("status", "unknown"), "percent": r.get("percent", 0),
        "annotations": len(r.get("annotations", [])), "reader_title": r.get("reader_title"),
        "reader_thumb": bool(lib.reader_thumb_file(bid)),
        "redraw_pending": bool(b.get("redraw_requested")) and not lib.reader_thumb_file(bid),
        "file_cover": bool(lib.custom_cover(bid) or b.get("file_cover")),
        "new_cover": lib.wants_new_cover(bid),
        "want_source": b.get("want_source"),
        "on_reader": bool(b.get("sent")) if lib.wants_new_cover(bid) else not lib.pending(bid),
        "pending": lib.pending(bid),
        "cover_pending": lib.cover_pending(bid),
        "cover_source": b.get("cover_source"),
        "convert_targets": [{"to": t, "label": conv.LABELS[t], "experimental": (b.get("format"), t) in conv.EXPERIMENTAL}
                            for t in conv.targets_for(b.get("format", "epub"), b["device_path"])],
        "conversions": [{"to": t, "label": conv.LABELS[t], "on_reader": bool(c.get("sent")), "file": c.get("file")}
                        for t, c in (b.get("conversions") or {}).items()],
        "problem": b.get("error"),
        "delete": bool(b.get("delete")),
        "new_book": bool(b.get("new_book")),
        "new_book_pending": lib.new_book_pending(bid),
        "from_mobi": bool((b.get("new_book") or {}).get("from_mobi")),
        "info": info_view(b),
    }


def sync_now(lib: core.Library, reader: str, full_import: bool, apply: bool = False):
    """Read the book reader (read-only). Copy cover changes only when you clicked Apply (apply=True)."""
    with LOCK:
        STATE["busy"] = "Reading your book reader…"
        bump()
        try:
            if full_import:
                lib.import_from_reader(Path(reader), progress=lambda d, t: STATE.update(progress=[d, t]))
                STATE["progress"] = None
                lib.auto_mark()
            if apply and any(lib.pending(bid) for bid in lib.books):
                STATE["busy"] = "Copying covers to your book reader…"
                bump()
                r = lib.sync()
                done = len(set(r.get("books", [])))
                if done:
                    gone = r.get("deleted", 0)
                    bump(f"Updated {done} {'book' if done == 1 else 'books'} on your book reader"
                         + (f" ({gone} deleted; copies are kept in library/deleted)" if gone else "")
                         + ". Eject it and open My Books to see the changes."
                         + (f" {len(r['errors'])} failed: {r['errors'][0]}" if r.get("errors") else ""))
                elif r.get("errors"):
                    bump("Problem: " + "; ".join(r["errors"]))
            STATE["last_sync"] = time.strftime("%d %b %Y, %H:%M").lstrip("0")
        except Exception as e:
            bump(f"Problem with the book reader: {e}")
        finally:
            STATE["busy"] = None
            STATE["progress"] = None
            bump()


def eject() -> tuple[int, dict]:
    """Safely eject the book reader (like the eject button in the file manager)."""
    import os
    import subprocess
    import sys
    if STATE["busy"]:
        return 409, {"error": "Wait until bookshelf has finished with the book reader"}
    if not STATE["connected"]:
        return 409, {"error": "No book reader connected"}
    reader = STATE["reader"]
    if not os.path.ismount(reader):
        return 409, {"error": "This is a folder, not a plugged-in book reader (demo mode) – nothing to eject"}
    err = ""
    with LOCK:  # never eject in the middle of copying
        try:
            if sys.platform == "darwin":
                cmds = [["diskutil", "eject", reader]]
            elif sys.platform == "win32":
                drive = os.path.splitdrive(reader)[0]
                cmds = [["powershell", "-NoProfile", "-Command",
                         f"(New-Object -ComObject Shell.Application).Namespace(17).ParseName('{drive}').InvokeVerb('Eject')"]]
            else:
                cmds = [["gio", "mount", "-e", reader], ["umount", reader]]
            for cmd in cmds:
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                except FileNotFoundError as e:  # e.g. no gio on this system: try the next command
                    err = str(e)
                    continue
                err = (r.stderr or r.stdout).strip()
                if r.returncode == 0:
                    err = ""
                    break
            if sys.platform == "win32" and not err:  # the verb returns before the drive is gone
                for _ in range(20):
                    if not (Path(reader) / ".kobo").exists():
                        break
                    time.sleep(0.5)
                else:
                    err = "the book reader is still connected"
        except subprocess.TimeoutExpired:
            err = "it took too long"
    if err:
        return 500, {"error": f"Couldn't eject: {err} (close any window or app using the book reader and try again)"}
    STATE["connected"] = False
    bump("Book reader ejected – you can unplug it. Open My Books on it to see the new covers.")
    return 200, {"ejected": True}


def switch_demo(on: bool):
    """Swap between your real book reader and a pretend book reader with the free sample books in demo/.
    bookshelf restarts itself with the other Kobo and library; your real library is not touched."""
    import json as _json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    root = Path(__file__).resolve().parent.parent
    if on:
        os.environ.setdefault("BOOKSHELF_REAL_ARGV", _json.dumps(sys.argv[1:]))
        built = root / "demo" / "KOBOeReader"
        books = root / "demo" / "books"
        newest = max((p.stat().st_mtime for p in books.glob("*") if p.is_file()), default=0)
        if not built.exists() or newest > built.stat().st_mtime:
            subprocess.run([sys.executable, str(root / "scripts" / "make_demo.py")], check=True, capture_output=True)
        base = Path(tempfile.gettempdir()) / "bookshelf-sample"
        shutil.rmtree(base, ignore_errors=True)  # every demo starts fresh (only bookshelf's own temp folder)
        shutil.copytree(built, base / "KOBOeReader")
        args, skip = [], False
        for a in _json.loads(os.environ["BOOKSHELF_REAL_ARGV"]):
            if skip:
                skip = False
                continue
            if a in ("--reader", "--kobo", "--library"):
                skip = True
                continue
            if a != "--open":
                args.append(a)
        args += ["--reader", str(base / "KOBOeReader"), "--library", str(base / "library")]
        os.environ["BOOKSHELF_DEMO"] = "1"
    else:
        args = [a for a in _json.loads(os.environ.get("BOOKSHELF_REAL_ARGV") or '["serve"]') if a != "--open"]
        os.environ.pop("BOOKSHELF_DEMO", None)
        os.environ.pop("BOOKSHELF_REAL_ARGV", None)
    os.environ["BOOKSHELF_NO_BROWSER"] = "1"
    os.environ.pop("BOOKSHELF_RESTARTED", None)  # read the (other) Kobo straight away
    time.sleep(0.3)  # let the answer reach the page first
    with LOCK:
        if HTTPD:
            HTTPD.server_close()
        os.execv(sys.executable, [sys.executable, "-m", "bookshelf"] + args)


def watch_reader(lib: core.Library, auto: bool):
    """Background: notice when the book reader is plugged in or out. The book reader is read only when it is
    plugged in, not again after bookshelf restarts itself for an update."""
    import os
    first = True
    while True:
        if STATE["demo"]:
            real = core.find_reader() is not None
            if real != STATE["real_reader_plugged"]:
                STATE["real_reader_plugged"] = real
                bump()
        if auto:
            found = core.find_reader()
            if found:
                STATE["reader"] = found  # the drive letter can change between plug-ins
            connected = found is not None
        else:
            connected = (Path(STATE["reader"]) / ".kobo").exists()
        if connected != STATE["connected"]:
            STATE["connected"] = connected
            bump()
            if connected and first and os.environ.get("BOOKSHELF_RESTARTED") and lib.books:
                at = (lib.data.get("last_import") or {}).get("at")
                if at:
                    STATE["last_sync"] = time.strftime("%d %b %Y, %H:%M", time.strptime(at, "%Y-%m-%dT%H:%M:%S")).lstrip("0")
            elif connected:
                STATE["busy"] = "Reading your book reader…"
                bump()
                time.sleep(2)  # let the system finish mounting
                sync_now(lib, STATE["reader"], full_import=True)
        first = False
        time.sleep(3)


def make_handler(lib: core.Library):
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path in UI_FILES:
                name, ctype = UI_FILES[u.path]
                return self._send(200, (UI_DIR / name).read_bytes(), ctype)
            if u.path == "/api/status":
                return self._send(200, {**STATE})
            if u.path == "/api/books":
                # while the book reader is being read, answer at once with the last list (keeps progress visible)
                if LOCK.acquire(timeout=0.3):
                    try:
                        books = [book_view(lib, b) for b in lib.books.values()]
                    finally:
                        LOCK.release()
                    books.sort(key=lambda x: (x["title"] or "").lower())
                    CACHE["books"] = books
                else:
                    books = CACHE.get("books", [])
                return self._send(200, {"books": books, **STATE})
            m = re.fullmatch(r"/api/books/(\w+)/lookup", u.path)
            if m and m.group(1) in lib.books:
                b = lib.books[m.group(1)]
                try:
                    found = core.find_covers(b["title"], (b.get("authors") or [None])[0])
                except Exception as e:
                    return self._send(502, {"error": f"Could not reach the cover search ({e})"})
                return self._send(200, {"results": found})
            m = re.fullmatch(r"/(reader-thumb|cover)/(\w+)", u.path)
            if m and m.group(2) in lib.books:
                if m.group(1) == "reader-thumb":
                    f = lib.reader_thumb_file(m.group(2))
                    return self._send(200, f.read_bytes(), "image/jpeg") if f else self._send(404, {})
                c = lib.cover_bytes(m.group(2))
                return self._send(200, c[0], c[1]) if c else self._send(404, {})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.headers.get("X-Bookshelf") != "1":  # blocks other websites from posting here
                return self._send(403, {"error": "missing header"})
            n = int(self.headers.get("Content-Length") or 0)
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/add-book":
                if n > 500_000_000:
                    return self._send(413, {"error": "file too big (max 500 MB)"})
                if not STATE["connected"]:
                    return self._send(409, {"error": "Plug in your book reader first"})
                raw = self.rfile.read(n)
                name = urllib.parse.unquote(self.headers.get("X-Filename") or "book")
                try:
                    with LOCK:
                        bid = lib.add_book(name, raw, Path(STATE["reader"]))
                        STATE["message"] = ""
                        bump()
                except Exception as e:
                    return self._send(400, {"error": f"{name}: {e}"})
                return self._send(200, book_view(lib, lib.books[bid]))
            if n > 25_000_000:
                return self._send(413, {"error": "file too big (max 25 MB)"})
            raw = self.rfile.read(n)
            m = re.fullmatch(r"/api/books/(\w+)/delete", path)
            if m and m.group(1) in lib.books:
                body = json.loads(raw or b"{}")
                with LOCK:
                    lib.set_delete(m.group(1), bool(body.get("value")))
                    STATE["message"] = ""
                    bump()
                b = lib.books.get(m.group(1))
                return self._send(200, book_view(lib, b) if b else {"removed": True})
            m = re.fullmatch(r"/api/books/(\w+)/remove", path)
            if m and m.group(1) in lib.books:
                try:
                    with LOCK:
                        lib.remove_new_book(m.group(1))
                        bump()
                except Exception as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"removed": True})
            m = re.fullmatch(r"/api/books/(\w+)/upload-cover", urllib.parse.urlparse(self.path).path)
            if m and m.group(1) in lib.books:
                bid = m.group(1)
                try:
                    import io
                    from PIL import Image
                    im = Image.open(io.BytesIO(raw))
                    im.load()
                    if im.width < 150 or im.height < 150:
                        return self._send(400, {"error": "that image is too small to use as a cover"})
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, "JPEG", quality=92)
                    with LOCK:
                        lib.set_cover(bid, buf.getvalue(), ".jpg", source="uploaded")
                        b = lib.books[bid]
                        b["built"], b["sent"], b["page1_is_cover"] = None, None, False
                        lib.set_want(bid, True)
                        lib.ensure_new_cover(bid)
                        STATE["message"] = ""
                        bump()
                except Exception as e:
                    return self._send(400, {"error": f"couldn't use that image ({e})"})
                return self._send(200, book_view(lib, lib.books[bid]))
            body = json.loads(raw or b"{}")
            if path == "/api/demo":
                on = bool(body.get("on"))
                if on == STATE["demo"]:
                    return self._send(200, {"demo": on})
                if STATE["busy"]:
                    return self._send(409, {"error": "Wait until bookshelf has finished"})
                if on and STATE["connected"]:
                    return self._send(409, {"error": "Eject your book reader first, then try the demo"})
                root = Path(__file__).resolve().parent.parent
                if on and not any((root / "demo" / "books").glob("*.*")):
                    return self._send(409, {"error": "No sample books found in demo/books"})
                threading.Thread(target=switch_demo, args=(on,), daemon=True).start()
                return self._send(200, {"switching": True})
            if urllib.parse.urlparse(self.path).path == "/api/eject":
                return self._send(*eject())
            if urllib.parse.urlparse(self.path).path == "/api/reset":
                if STATE["connected"]:
                    return self._send(409, {"error": "Eject the book reader first"})
                import shutil
                with LOCK:
                    shutil.rmtree(lib.ws, ignore_errors=True)
                    lib.ws.mkdir(parents=True, exist_ok=True)
                    lib.data = {"books": {}}
                    lib.save()
                    STATE.update(last_sync=None, message="All bookshelf data was removed.")
                    bump()
                return self._send(200, {"reset": True})
            if urllib.parse.urlparse(self.path).path == "/api/sync":
                if not STATE["connected"]:
                    return self._send(409, {"error": "Plug in the book reader first"})
                threading.Thread(target=sync_now, args=(lib, STATE["reader"], False, True), daemon=True).start()
                return self._send(200, {"started": True})
            m = re.fullmatch(r"/api/books/(\w+)/convert", urllib.parse.urlparse(self.path).path)
            if m and m.group(1) in lib.books:
                bid = m.group(1)
                STATE["busy"] = "Converting…"
                bump()
                try:
                    with LOCK:
                        lib.convert_book(bid, body.get("to", ""))
                        STATE["message"] = ""
                except Exception as e:
                    return self._send(500, {"error": str(e)})
                finally:
                    STATE["busy"] = None
                    bump()
                return self._send(200, book_view(lib, lib.books[bid]))
            m = re.fullmatch(r"/api/books/(\w+)/online-cover", urllib.parse.urlparse(self.path).path)
            if m and m.group(1) in lib.books:
                bid = m.group(1)
                try:
                    data, ext = core.download_image(body.get("url", ""))
                    with LOCK:
                        lib.set_cover(bid, data, ext, source="online")
                        b = lib.books[bid]
                        b["built"], b["sent"], b["page1_is_cover"] = None, None, False
                        lib.set_want(bid, True)
                        lib.ensure_new_cover(bid)
                        STATE["message"] = ""
                        bump()
                except Exception as e:
                    return self._send(500, {"error": str(e)})
                return self._send(200, book_view(lib, lib.books[bid]))
            m = re.fullmatch(r"/api/books/(\w+)/new-cover", urllib.parse.urlparse(self.path).path)
            if not m or m.group(1) not in lib.books:
                return self._send(404, {"error": "not found"})
            bid = m.group(1)
            with LOCK:
                lib.set_want(bid, bool(body.get("value")))
                try:
                    if lib.wants_new_cover(bid):
                        lib.ensure_new_cover(bid)  # ready even if the book reader is not connected
                except Exception as e:
                    return self._send(500, {"error": str(e)})
                STATE["message"] = ""
                bump()
            return self._send(200, book_view(lib, lib.books[bid]))

    return H


def watch_code(httpd):
    """Restart bookshelf by itself when its code changes (so updates need no manual restart)."""
    import importlib.util
    import os
    import sys
    pkg = Path(__file__).parent
    def snapshot():
        return {p: p.stat().st_mtime for p in [*pkg.glob("*.py"), *pkg.glob("ui/*")]}
    before = snapshot()
    while True:
        time.sleep(1.5)
        try:
            now = snapshot()
        except FileNotFoundError:
            continue
        if STATE.get("missing"):  # a helper was installed by hand: restart to use it
            import importlib
            importlib.invalidate_caches()
            mods = {"Pillow": "PIL", "pypdf": "pypdf", "mobi": "mobi"}
            if all(importlib.util.find_spec(mods.get(m, m)) for m in STATE["missing"]):
                now = {}
        if now != before:
            time.sleep(0.5)  # let all changed files finish writing
            print("bookshelf changed - restarting...")
            with LOCK:  # never restart in the middle of copying to the book reader
                httpd.server_close()
                os.environ["BOOKSHELF_RESTARTED"] = "1"
                os.execv(sys.executable, [sys.executable, "-m", "bookshelf"] + sys.argv[1:])


def serve(lib: core.Library, port: int = 8765, reader: str | None = None, open_browser: bool = False):
    import os
    import socket
    import webbrowser
    STATE["demo"] = bool(os.environ.get("BOOKSHELF_DEMO"))
    if os.environ.get("BOOKSHELF_RESTARTED") or os.environ.get("BOOKSHELF_NO_BROWSER"):
        open_browser = False  # the page is already open; it reloads itself
    url = f"http://127.0.0.1:{port}"
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            print(f"bookshelf is already running at {url}")
            if open_browser:
                webbrowser.open(url)
            return
    auto = reader is None
    STATE["reader"] = reader or core.find_reader() or ""
    STATE["missing"] = missing_parts()
    tried_key = ",".join(STATE["missing"])
    if STATE["missing"] and os.environ.get("BOOKSHELF_TRIED_INSTALL") != tried_key:  # try once per missing set
        # install the helpers into the same Python that runs bookshelf, then start again
        import subprocess
        import sys
        req = str(Path(__file__).parent.parent / "requirements.txt")
        print("Installing the helpers bookshelf needs:", ", ".join(STATE["missing"]), "...")
        base = [sys.executable, "-m", "pip", "install", "--user", "-q", "-r", req]
        ok = subprocess.call(base) == 0 or subprocess.call(base + ["--break-system-packages"]) == 0
        os.environ["BOOKSHELF_TRIED_INSTALL"] = tried_key
        if ok:
            os.execv(sys.executable, [sys.executable, "-m", "bookshelf"] + sys.argv[1:])
    if STATE["missing"]:
        print("Missing:", ", ".join(STATE["missing"]), "- run: python3 -m pip install --user -r requirements.txt")
    lib.auto_mark()  # also without the book reader: earlier fixes and hard-to-read covers show up under New cover
    threading.Thread(target=watch_reader, args=(lib, auto), daemon=True).start()
    global HTTPD
    httpd = HTTPD = ThreadingHTTPServer(("127.0.0.1", port), make_handler(lib))
    threading.Thread(target=watch_code, args=(httpd,), daemon=True).start()
    print(f"bookshelf running at {url}  (Ctrl+C to stop; it restarts by itself when the code changes)")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


def autofix(lib: core.Library, bid: str, online: bool = True) -> str:
    """CLI helper: give a book without cover one (Open Library first, plain title page as fallback)."""
    b = lib.books[bid]
    if online:
        try:
            for c in core.openlibrary_search(b["title"], (b.get("authors") or [None])[0], limit=5):
                if c["cover_url"]:
                    data, ext = core.download_image(c["cover_url"])
                    lib.set_cover(bid, data, ext, source="online")
                    return "online"
        except Exception:
            pass
    lib.make_text_cover(bid)
    return "text"
