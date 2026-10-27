@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" goto use_venv
where py.exe >nul 2>nul
if not errorlevel 1 goto use_launcher
where python.exe >nul 2>nul
if not errorlevel 1 goto use_python
echo Python 3.12 x64 is required: https://www.python.org/downloads/windows/
popd
exit /b 1
:use_venv
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0scripts\manage.py" %*
goto finished
:use_launcher
py.exe -3.12 -X utf8 "%~dp0scripts\manage.py" %*
goto finished
:use_python
python.exe -X utf8 "%~dp0scripts\manage.py" %*
:finished
set "result=%errorlevel%"
popd
exit /b %result%
