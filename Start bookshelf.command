#!/bin/bash
# Double-click in Finder (or run from VS Code) to start bookshelf and open it in your browser.
cd "$(dirname "$0")"
# stop an older bookshelf that may still be running on the same port
lsof -ti tcp:8765 -sTCP:LISTEN | xargs kill 2>/dev/null && sleep 1
python3 -c "import PIL, pypdf" 2>/dev/null || {
  echo "Installing the helpers bookshelf needs (Pillow, pypdf)..."
  python3 -m pip install --user -q -r requirements.txt
}
exec python3 -m bookshelf serve --open
