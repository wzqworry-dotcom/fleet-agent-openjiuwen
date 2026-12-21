@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please install the local Python environment as described in README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 -m fleet_agent.web --open
if errorlevel 1 pause
endlocal
