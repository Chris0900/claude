@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo [최초 1회] 설치 중...
  python -m venv .venv || (echo Python이 없음. python.org에서 설치 후 다시 실행 & pause & exit /b)
  .venv\Scripts\pip install -q playwright
  .venv\Scripts\python -m playwright install chromium
)
.venv\Scripts\python collect.py urls.txt
echo.
echo 결과는 output 폴더에 저장됨.
pause
