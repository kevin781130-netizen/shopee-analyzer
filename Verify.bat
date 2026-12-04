@echo off
setlocal
cd /d "%~dp0"
call Start.bat --uat
set "RC=%ERRORLEVEL%"
echo Acceptance exit code: %RC%
pause
exit /b %RC%
