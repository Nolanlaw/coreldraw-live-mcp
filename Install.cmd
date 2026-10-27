@echo off
call "%~dp0Run.cmd" install %*
set "result=%errorlevel%"
echo.
pause
exit /b %result%
