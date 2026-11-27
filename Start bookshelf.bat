@echo off
rem Double-click to start bookshelf and open it in your browser.
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -m bookshelf serve --open
) else (
  python -m bookshelf serve --open
)
if errorlevel 1 pause
