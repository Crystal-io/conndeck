@echo off
rem Opens ConnDeck in the browser. The server keeps running without a window.
start "" pythonw -X utf8 "%~dp0desk\server.py" --open
