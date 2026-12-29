@echo off
cd /d "%~dp0"
if exist "%~dp0Lantern Files\runtime\pythonw.exe" (
 start "" "%~dp0Lantern Files\runtime\pythonw.exe" -E -s "%~dp0Lantern Files\app.py"
 exit /b
)
if not exist "%~dp0app.py" (
 echo Right-click the Lantern ZIP and choose Extract All, then open Start.bat in the extracted folder.
 pause
 exit /b 1
)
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
