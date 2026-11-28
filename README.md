# bookshelf — a small local library for your book reader (Kobo e-readers for now)

Fixes missing covers on sideloaded books **without losing your reading history**, and converts
books the book reader can't open. Runs on your own computer: Python 3 + a local web page.

- **See your books as the book reader shows them** (its own thumbnails), with pages and reading status.
- **New cover** for any book: *Generate* one, *Search* Open Library / Google Books for the real cover,
  or *Upload* your own image (file, drag and drop, or paste a screenshot).
- **EPUB**: a cover page is put first in the book, because that page is what the book reader shows.
- **PDF**: a book reader always shows page 1 of a PDF, so a cover page is added as page 1. All other
  pages move back by one; the table of contents is adjusted.
- **Convert**: EPUB → PDF, PDF → EPUB (experimental, text only).
- MOBI/AZW3 books already on the book reader show in red; you can only delete them. Standard Ebooks `.kepub.epub` downloads stay as they are (they are EPUBs).
- **Eject** the book reader from the page when you're done.

## Safety model

- **Nothing is written to the book reader until you click *Apply to book reader*.** Covers are never changed
  automatically; you choose every book.
- Every read of the book reader first **backs up `.kobo/KoboReader.sqlite`** to `library/backups/<time>/`.
  That database holds your reading status, progress, highlights, notes and collections.
- Before a book is replaced, the **original file is kept** in `library/originals/` (checked by checksum).
- A fixed book goes back to the **same path** on the book reader. The book reader ties reading data to the path,
  so progress and highlights stay. Converted books are added as new files; nothing is overwritten.
- Your library (`library/`) stays on your computer and is ignored by git.

## Run it

- **With Claude Code:** open the project and ask Claude to "start bookshelf" (the skill in
  `.claude/skills/bookshelf` runs `./scripts/start.sh`).
- **In VS Code:** open the folder; bookshelf starts by itself (allow automatic tasks once).
- **macOS Finder:** double-click `Start bookshelf.command`.
- **Windows:** double-click `Start bookshelf.bat` (needs Python 3 from python.org).
- **Linux:** `./scripts/start.sh` (opens the browser with xdg-open), or `./Start bookshelf.command` from a terminal.
- **Terminal (macOS, Linux):** `./scripts/start.sh` (stop with `./scripts/stop.sh`).

Then open http://127.0.0.1:8765 and plug in your book reader.

## Try it without a book reader (demo)

With no book reader plugged in, click **Try it with sample books** on the start page (click **Exit demo**
to go back). Or run it on its own port:

```bash
./scripts/demo.sh
```

Opens bookshelf on port 8766 with a fake book reader holding free programming books (*Pro Git*,
*SICP*, *Eloquent JavaScript*, *Think Python*).

Want more? [Standard Ebooks](https://standardebooks.org/ebooks) has thousands of free,
public-domain classics with proper covers. Download the **Kobo** file (`.kepub.epub`) and copy it
onto your book reader, or ask Claude to "find a free book" (see the skill). Every run starts
fresh and your real library is not touched. Licences: `demo/LICENSES.md`.

## Setup

macOS and Linux:

```bash
cd bookshelf
python3 -m pip install --user -r requirements.txt
```

Windows:

```bat
cd bookshelf
py -m pip install --user -r requirements.txt
```

The start scripts install missing helpers by themselves on every system.

## Command line

```bash
python3 -m bookshelf import      # back up the reading DB and copy books into ./library
python3 -m bookshelf report      # books, reading state, missing covers
python3 -m bookshelf export      # reading_state.csv + annotations.json
python3 -m bookshelf serve       # web UI at http://127.0.0.1:8765
```

Run `python3 -m bookshelf --help` for all commands.

## Limits

- Windows and Linux support is new and has been tested less than macOS. Linux was checked with a fake
  book reader; Windows has not been tested on a real PC yet.
- The book reader is found by itself: macOS `/Volumes/KOBOeReader`; Linux `/media/<user>/KOBOeReader`,
  `/run/media/<user>/KOBOeReader` or `/media/KOBOeReader`; Windows the drive labelled `KOBOeReader`.
  `--reader PATH` overrides this.
- EPUB → PDF needs Google Chrome, Chromium or Microsoft Edge installed. PDF → EPUB keeps the text only, and refuses scanned PDFs.
- Online cover search can pick the wrong edition. You always confirm a cover before it is used.
- `tests/make_mock_reader.py` builds a fake book reader for testing: `python3 tests/make_mock_reader.py /tmp/mockreader`.
- Cover search (Open Library and Google Books) finds the right cover about 8 times out of 10 in my tests.
  It misses when the title is messy (taken from the file name), when a summary or study guide has the
  same title, or when the book isn't in those catalogs. Then use **Upload** (drop or paste an image)
  or **Generate**. You always see a cover before it is used.

## License

The code is under the [MIT License](LICENSE). The demo books in `demo/books/` are **not** MIT:
they keep their own Creative Commons licences, listed in [`demo/LICENSES.md`](demo/LICENSES.md).

bookshelf is an independent project, not made, endorsed or supported by Rakuten Kobo Inc.
Kobo is a trademark of Rakuten Kobo Inc., used here only to say which eReaders this works with.
