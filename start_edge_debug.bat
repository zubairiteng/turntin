@echo off
setlocal
echo Launching Microsoft Edge with remote debugging on port 9222...
echo Note: If Edge is already running without debugging, close all Edge windows first so your existing profile opens with port 9222.

set "EDGE_EXE="
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "EDGE_EXE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "EDGE_EXE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if exist "%LocalAppData%\Microsoft\Edge\Application\msedge.exe" set "EDGE_EXE=%LocalAppData%\Microsoft\Edge\Application\msedge.exe"

if "%EDGE_EXE%"=="" (
    echo Could not find msedge.exe in standard locations.
    pause
    exit /b 1
)

set "PROFILE_DIR=%UserProfile%\.turnitin_quick_submit\edge_profile"
if not exist "%PROFILE_DIR%" mkdir "%PROFILE_DIR%"
start "" "%EDGE_EXE%" --remote-debugging-port=9222 --user-data-dir="%PROFILE_DIR%" --no-first-run --no-default-browser-check "https://www.turnitin.com/t_home.asp?login=1&svr=01&lang=en_us&r=2.68477927684643"
echo Dedicated Edge window launched with persistent Turnitin profile on port 9222.
endlocal
