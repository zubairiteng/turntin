@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Turnitin Quick Submit - One-Click Launcher
echo ==================================================

:: 1. Check if Edge remote debugging (9222) is already active
powershell -NoProfile -Command "try { $c = New-Object System.Net.Sockets.TcpClient('127.0.0.1', 9222); $c.Close(); exit 0 } catch { exit 1 }"
if %errorlevel% equ 0 (
    echo [1/3] Microsoft Edge debugging port 9222 is already active.
    goto :setup_python
)

echo [1/3] Preparing Microsoft Edge with debugging port 9222...
taskkill /F /IM msedge.exe >nul 2>&1
timeout /t 1 /nobreak >nul

set "EDGE_EXE="
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "EDGE_EXE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if "!EDGE_EXE!"=="" if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "EDGE_EXE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if "!EDGE_EXE!"=="" if exist "%LocalAppData%\Microsoft\Edge\Application\msedge.exe" set "EDGE_EXE=%LocalAppData%\Microsoft\Edge\Application\msedge.exe"

:: Fallback: query Windows Registry App Paths for msedge.exe
if "!EDGE_EXE!"=="" (
    for /f "tokens=2*" %%A in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe" /ve 2^>nul') do set "EDGE_EXE=%%B"
)
if "!EDGE_EXE!"=="" (
    for /f "tokens=2*" %%A in ('reg query "HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe" /ve 2^>nul') do set "EDGE_EXE=%%B"
)

if "!EDGE_EXE!"=="" (
    :: Last resort: try launching via App Execution Alias / PATH
    start "" msedge --remote-debugging-port=9222 >nul 2>&1
    if !errorlevel! neq 0 (
        echo ERROR: Microsoft Edge was not found.
        pause
        exit /b 1
    )
) else (
    start "" "!EDGE_EXE!" --remote-debugging-port=9222
)
timeout /t 2 /nobreak >nul

:setup_python
:: 2. Setup Python virtual environment if first run
if not exist ".venv\Scripts\python.exe" (
    echo [2/3] Setting up Python environment (first run only)...
    python -m venv .venv
    if !errorlevel! neq 0 (
        echo ERROR: Python 3.10+ is required. Please install Python from python.org with "Add Python to PATH".
        pause
        exit /b 1
    )
    call .venv\Scripts\activate.bat
    pip install -r requirements.txt
) else (
    echo [2/3] Python environment ready.
    call .venv\Scripts\activate.bat
)

:: 3. Launch UI server and open browser automatically
echo [3/3] Opening Turnitin Quick Submit UI at http://127.0.0.1:8765 ...
python run.py
endlocal
