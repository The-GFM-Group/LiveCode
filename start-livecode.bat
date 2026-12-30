@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.13 "%~dp0launcher.py" --start
) else (
    python "%~dp0launcher.py" --start
)
endlocal
