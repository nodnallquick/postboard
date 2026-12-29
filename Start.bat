@echo off
cd /d "%~dp0"
where pyw >nul 2>&1
if not errorlevel 1 (
 start "" pyw -3 "%~dp0app.py"
 exit /b
)
where pythonw >nul 2>&1
if not errorlevel 1 (
 start "" pythonw "%~dp0app.py"
 exit /b
)
echo Install Python 3.11 or later, including its Windows launcher.
pause
