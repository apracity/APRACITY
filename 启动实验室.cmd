@echo off
setlocal
cd /d "%~dp0"
where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 "%~dp0launch.pyw"
  exit /b
)
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0launch.pyw"
  exit /b
)
echo Python 3 with Tkinter is required. Run: python app.py
pause
