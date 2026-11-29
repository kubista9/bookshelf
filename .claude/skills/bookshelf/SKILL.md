---
name: bookshelf
description: Start and use bookshelf, a local web app for Kobo eReaders that preserves reading history while fixing covers or converting books. Use when a user asks to open, start, run, or stop bookshelf; fix a Kobo cover; or find a free Standard Ebooks title for a Kobo.
license: MIT
---

# bookshelf

bookshelf is a small local library manager for Kobo eReaders. It runs at
`http://127.0.0.1:8765`. The project root is the directory containing
`scripts/start.sh`.

## Start or stop the app

When the user asks to start bookshelf, run this from the project root:

```bash
./scripts/start.sh
```

The script stops an older server, installs its missing Python helpers, starts
bookshelf in the background, waits for it to respond, and opens a browser.
Tell the user the local URL. On Windows, tell the user to double-click
`Start bookshelf.bat` instead. If starting fails, show the relevant final log
lines from `$TMPDIR/bookshelf.log`.

Stop it with `./scripts/stop.sh`. Code changes restart the server and reload
the open page, so do not restart it merely because code changed.

If the current execution environment cannot reach the user's computer or
browser, do not imply that it can. Ask the user to double-click
`Start bookshelf.command` on macOS or `Start bookshelf.bat` on Windows.

## Use the app safely

1. Have the user plug in their reader and select **Connect**. Reading the
   reader is safe; bookshelf discovers the usual Kobo mount automatically.
   The user can supply `--reader PATH` when discovery is wrong.
2. Explain that they can select a book and choose **Generate**, **Search**, or
   **Upload** for a new cover. **Original** removes the pending choice.
   **Convert** creates a separate EPUB or PDF copy. Nothing has reached the
   reader at this point.
3. Only after the user explicitly requests the change, have them select
   **Apply to book reader (n)**. bookshelf backs up originals and verifies the
   copy. Never apply a pending change on the user's behalf.
4. After an applied change, have the user select **Eject** before unplugging.

## Find a free book

When a user asks for a free book, use Standard Ebooks only.

1. Ask for a title, author, or genre.
2. Search `https://standardebooks.org/ebooks?query=<words>` and show at most
   five plausible matches with title, author, and year. Let the user choose.
3. Download only the selected `.kepub.epub` file, one book at a time, to the
   user's Downloads folder as `<Title> (<Author>).kepub.epub`.
4. Ask before copying the file to a connected reader. If approved, copy it to
   the reader's root without overwriting an existing file, then tell the user
   to eject it through bookshelf.

Standard Ebooks titles are public domain in the United States; ask the user to
check local rights elsewhere. Do not fetch books from other sources unless the
user explicitly asks for a different source and its licensing is clearly free.

## Safety invariants

- Never write to, replace, or delete a reader file without the user's explicit
  request. Reading the reader is allowed.
- Never delete files in `library/originals` without explicit approval.
- Keep a book at its existing reader path when replacing it: Kobo associates
  reading progress, highlights, and annotations with that path.
- Verify a cover through Kobo's saved thumbnail when possible, not only the
  book file. Kobo thumbnails are JPEG files beneath
  `.kobo-images/*/*/<ImageId> - N3_LIBRARY_FULL.parsed`.
- Do not edit `library/library.json` while bookshelf is running; its server may
  overwrite concurrent edits.
- MOBI/AZW3 files already on the reader cannot be converted in place. Treat
  them as delete-only in the user interface.

Follow a user's more specific request when it is safe, and ask a clarifying
question before an irreversible action or when their requested reader, book,
or destination is ambiguous.
