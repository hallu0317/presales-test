@echo off
pushd "%~dp0"
set "PY=%USERPROFILE%\ClouDoc_AutoTest_venv\Scripts\python.exe"
if not exist "%PY%" goto nosetup
if not exist config_local.py goto nosetup
"%PY%" -c "import PySide6, yaml, win32com, pywinauto, openpyxl, docx, pptx" 2>nul
if errorlevel 1 goto nosetup
"%PY%" main.py
if errorlevel 1 pause
exit /b
:nosetup
echo Please run setup.bat first.
pause
exit /b 1
