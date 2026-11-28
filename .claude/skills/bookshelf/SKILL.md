---
name: bookshelf
description: Start and use bookshelf, a local web app that shows a Kobo eReader's library as the book reader shows it and gives hard-to-read covers a readable new cover. Use when the user asks to open, start, run or stop bookshelf, wants to fix covers on their Kobo, or wants a free book (Standard Ebooks) for their Kobo.
---

# bookshelf

bookshelf is a small local "Calibre" for a Kobo eReader. It runs at http://127.0.0.1:8765.
The project root is the folder that contains this `.claude` folder.

## Start it (always do this first)

Run from the project root:

```bash
./scripts/start.sh
```

It stops an older bookshelf, installs the helpers once (Pillow, pypdf), starts bookshelf in the
background, waits until it answers and opens the browser. Tell the user the URL.
On Windows the user double-clicks `Start bookshelf.bat` instead (needs Python 3 from python.org).
If it fails, show the last lines it prints (the log is `$TMPDIR/bookshelf.log`).

Stop it with `./scripts/stop.sh`. Code changes restart it by itself and the open page reloads,
so after editing bookshelf you do not need to restart it.

## What the user does in the page

1. Plug in the book reader and tap **Connect**. bookshelf reads it automatically (read-only). The book reader
   shows up at `/Volumes/KOBOeReader` on macOS; on Linux at `/media/<user>/KOBOeReader`,
   `/run/media/<user>/KOBOeReader` or `/media/KOBOeReader`; on Windows as the drive labelled `KOBOeReader`.
   `--reader PATH` overrides this.
2. Click a book, then choose a new cover: **Generate**, **Search** (Open Library / Google Books)
   or **Upload** (file, drag and drop, or paste a screenshot). **Original** undoes the choice.
   **Convert** makes a copy in another format (EPUB → PDF, PDF → EPUB, experimental).
   Nothing is copied to the book reader yet. MOBI/AZW3 books already on the book reader show in red; you can only delete them.
3. Click **Apply to book reader (n)** at the top to copy the changes (originals are backed up first,
   every copy is checked byte for byte).
4. Click **Eject**, unplug the book reader and open My Books on it: the book reader only redraws covers then.

To try bookshelf without a book reader, run `./scripts/demo.sh` (fake book reader with free programming books,
port 8766).

Covers are never changed automatically. Books the book reader can't open (MOBI) or damaged files show
in red.

## Find a free book (Standard Ebooks)

[Standard Ebooks](https://standardebooks.org/ebooks) publishes free, public-domain classics with
good covers. When the user wants more books, or asks for a free book, offer this:

1. Ask which book or author they'd like (or a genre, if they have no title in mind).
2. Search `https://standardebooks.org/ebooks?query=<words>` and show up to 5 matches
   (title, author, year). Let the user pick one.
3. On the book's page, take the download link that ends in `.kepub.epub` (the book reader version).
   Download only that one file, to `~/Downloads`, and name it `<Title> (<Author>).kepub.epub`.
4. Ask before copying it onto the book reader. If the user agrees and the book reader is connected, copy it to
   the root of the book reader (macOS `/Volumes/KOBOeReader/`; see above for Linux/Windows), never over an existing file. Tell the user to click
   **Eject** in bookshelf; the book reader imports the book when it is unplugged, and bookshelf shows it
   the next time the book reader is plugged in.

Download one book at a time, only when the user asks; Standard Ebooks is run by volunteers.
These books are public domain in the US; outside the US the user should check local law.
Only books from Standard Ebooks or with a clearly free licence; never fetch books from other sites.

## Rules for you (Claude)

- Never write to the book reader unless the user asked for that change. Reading it is fine.
- Never delete files on the book reader or in `library/originals` without asking.
- Check results from the book reader's own saved thumbnails
  (`.kobo-images/*/*/<ImageId> - N3_LIBRARY_FULL.parsed` in the root of the book reader, plain JPEG files),
  not only from the book files. The book reader draws a sideloaded EPUB's thumbnail from the book's
  first page and a PDF's from page 1.
- Keep the book's path on the book reader the same: reading progress and highlights are linked to it.
- While bookshelf runs, don't edit `library/library.json` from another process; it would be
  overwritten.

## If the shell can't reach the user's computer

In a remote or sandboxed session, a server you start is not reachable from the user's browser.
Ask the user to open the project folder in VS Code (it starts bookshelf automatically) or to
double-click `Start bookshelf.command` (macOS) or `Start bookshelf.bat` (Windows).
