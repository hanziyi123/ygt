@echo off
setlocal
cd /d "%~dp0"
set "PYTHON_EXE=python"
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
"%PYTHON_EXE%" -X utf8 -u console_app.py --open
if errorlevel 1 (
  echo Check Python and dependencies: python -m pip install -r requirements.txt
  pause
)
endlocal
