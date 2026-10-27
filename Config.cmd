@echo off
call "%~dp0Run.cmd" config %*
set "result=%errorlevel%"
echo.
pause
exit /b %result%
