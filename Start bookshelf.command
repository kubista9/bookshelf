#!/bin/bash
cd "$(dirname "$0")"
lsof -ti tcp:8765 -sTCP:LISTEN | xargs kill 2>/dev/null && sleep 1
python3 -c "import PIL, pypdf" 2>/dev/null || {
  echo "Installing the helpers bookshelf needs (Pillow, pypdf)..."
  python3 -m pip install --user -q -r requirements.txt
}
exec python3 -m bookshelf serve --open
