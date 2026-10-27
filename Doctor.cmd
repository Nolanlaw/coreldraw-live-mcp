@echo off
call "%~dp0Run.cmd" doctor %*
set "result=%errorlevel%"
echo.
pause
exit /b %result%
