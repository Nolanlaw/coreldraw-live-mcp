@echo off
call "%~dp0Run.cmd" demo %*
set "result=%errorlevel%"
echo.
pause
exit /b %result%
