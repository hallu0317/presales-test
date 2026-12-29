@echo off
pushd "%~dp0"
if not exist config_local.py copy config_local.example.py config_local.py >nul
start "" notepad.exe "%~dp0config_local.py"
popd
