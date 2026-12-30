@echo off
pushd "%~dp0"
set "VENV=%USERPROFILE%\ClouDoc_AutoTest_venv"
echo [1/2] Creating Python environment: %VENV%
py -3.12 -m venv "%VENV%"
if errorlevel 1 goto nopython
echo [2/2] Installing libraries...
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
"%VENV%\Scripts\python.exe" -I automation\program_exe.py
if errorlevel 1 goto noexe
if not exist config_local.py copy /y config_local.example.py config_local.py >nul
if not exist config_local.py goto failed
echo.
echo Setup complete. Run edit_config.bat to enter your settings, then run.bat to start.
pause
exit /b 0
:nopython
echo.
echo Python 3.12 was not found. See README.md.
pause
exit /b 1
:noexe
echo.
echo Could not prepare ClouDocAutoTest.exe. Close the program if it is running, then run setup.bat again.
pause
exit /b 1
:failed
echo.
echo Library installation failed. Check the network and see README.md.
pause
exit /b 1
