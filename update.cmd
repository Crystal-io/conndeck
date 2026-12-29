@echo off
rem Updates ConnDeck on this computer and asks whether the main PC may start agents here.
cd /d "%~dp0"
(
  git pull --ff-only
  python -X utf8 desk\agent.py --setup
  echo.
  pause
  exit /b
)
