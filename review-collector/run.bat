@echo off
cd /d "%~dp0"
if not exist .venv (
  echo [First run] Installing...
  python -m venv .venv
  if errorlevel 1 (
    echo Python not found. Install from python.org with "Add to PATH" checked.
    pause
    exit /b
  )
  .venv\Scripts\pip install -q playwright
  .venv\Scripts\python -m playwright install chromium
)
set PYTHONIOENCODING=utf-8
.venv\Scripts\python collect.py urls.txt
echo.
echo Done. Results saved in output folder.
pause
