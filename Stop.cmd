@echo off
call "%~dp0Run.cmd" stop %*
set "result=%errorlevel%"
echo.
pause
exit /b %result%
