#!/bin/bash
# Try bookshelf without a book reader: a fake book reader with free programming books (see demo/LICENSES.md).
# Every run starts fresh; your real bookshelf library is not touched.
set -e
cd "$(dirname "$0")/.."
python3 -c "import PIL, pypdf" 2>/dev/null || python3 -m pip install --user -q -r requirements.txt
# rebuild the fake book reader when it is missing or a book was added to demo/books
if [ ! -d demo/KOBOeReader ] || [ -n "$(find demo/books -newer demo/KOBOeReader -type f | head -1)" ]; then
  python3 scripts/make_demo.py
fi
rm -rf "${TMPDIR:-/tmp}/bookshelf-demo" && mkdir -p "${TMPDIR:-/tmp}/bookshelf-demo"
cp -R demo/KOBOeReader "${TMPDIR:-/tmp}/bookshelf-demo/KOBOeReader"
echo "Demo book reader: ${TMPDIR:-/tmp}/bookshelf-demo/KOBOeReader  -> http://127.0.0.1:8766"
exec python3 -m bookshelf serve --reader "${TMPDIR:-/tmp}/bookshelf-demo/KOBOeReader" \
  --library "${TMPDIR:-/tmp}/bookshelf-demo/library" --port 8766 --open
