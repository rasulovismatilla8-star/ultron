@echo off
rem U.L.T.R.O.N. - start (run install.ps1 first)
cd /d "%~dp0"
if not exist "venv\Scripts\pythonw.exe" (
  echo venv not found. Run first:  powershell -ExecutionPolicy Bypass -File install.ps1
  pause
  exit /b 1
)
start "" "venv\Scripts\pythonw.exe" "altron-desktop\app.py" --show
