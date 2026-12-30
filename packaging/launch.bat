@echo off
if not exist "%~dp0runtime\pythonw.exe" goto missing
start "" /d "%~dp0app" "%~dp0runtime\pythonw.exe" "%~dp0app\start.py"
exit /b 0
:missing
echo Please extract the whole zip file to a folder first, then run this file again.
pause
exit /b 1
