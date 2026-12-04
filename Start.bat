@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3.13 -c "import sys" >nul 2>nul
if not errorlevel 1 goto py313
py -3.12 -c "import sys" >nul 2>nul
if not errorlevel 1 goto py312
:fallback
python -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,12),(3,13)) else 1)" >nul 2>nul
if errorlevel 1 goto missing
python -m intelligence.launch %*
goto done
:py313
py -3.13 -m intelligence.launch %*
goto done
:py312
py -3.12 -m intelligence.launch %*
goto done
:missing
echo Python 3.12 or 3.13 is required. No system software was installed.
exit /b 1
:done
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
