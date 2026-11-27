#!/bin/bash
# Stop bookshelf.
lsof -ti tcp:8765 -sTCP:LISTEN | xargs kill 2>/dev/null && echo "bookshelf stopped" || echo "bookshelf was not running"
