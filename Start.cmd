@echo off
call "%~dp0Run.cmd" start %*
set "result=%errorlevel%"
echo.
echo You can close this window after the Ready message. The server stays running.
pause
exit /b %result%
