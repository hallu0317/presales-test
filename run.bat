@echo off
pushd "%~dp0"
set "VENV=%USERPROFILE%\ClouDoc_AutoTest_venv\Scripts"
set "PY=%VENV%\ClouDocAutoTest.exe"
if not exist "%VENV%\python.exe" goto nosetup
if not exist config_local.py goto nosetup
"%VENV%\python.exe" -I automation\program_exe.py
if errorlevel 1 goto failed
"%PY%" -c "import PySide6, yaml, win32com, pywinauto, openpyxl, docx, pptx" 2>nul
if errorlevel 1 goto nosetup
"%PY%" main.py
if errorlevel 1 pause
exit /b
:nosetup
echo Please run setup.bat first.
pause
exit /b 1
:failed
pause
exit /b 1
