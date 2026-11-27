#!/bin/bash
# Start bookshelf in the background and open it in the browser. Safe to run again: it replaces an older run.
set -e
cd "$(dirname "$0")/.."
PORT=8765
LOG="${TMPDIR:-/tmp}/bookshelf.log"
# stop an older bookshelf on the same port
if command -v lsof >/dev/null; then
  lsof -ti tcp:$PORT -sTCP:LISTEN | xargs kill 2>/dev/null && sleep 1 || true
fi
# install the helpers once (Pillow for covers, pypdf for PDFs)
python3 -c "import PIL, pypdf" 2>/dev/null || python3 -m pip install --user -q -r requirements.txt
nohup python3 -m bookshelf serve > "$LOG" 2>&1 &
# wait until it answers, then open the page
for i in $(seq 1 30); do
  if curl -s "http://127.0.0.1:$PORT/api/status" >/dev/null; then
    echo "bookshelf is running: http://127.0.0.1:$PORT  (log: $LOG)"
    [ "${BOOKSHELF_NO_BROWSER:-}" = "1" ] || { command -v xdg-open >/dev/null 2>&1 && xdg-open "http://127.0.0.1:$PORT" || open "http://127.0.0.1:$PORT"; } 2>/dev/null || true
    exit 0
  fi
  sleep 0.5
done
echo "bookshelf did not start. Last lines of $LOG:"; tail -20 "$LOG"; exit 1
