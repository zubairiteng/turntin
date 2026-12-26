$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  Turnitin Quick Submit - One-Click Launcher" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

function Test-Port9222 {
    try {
        $client = New-Object System.Net.Sockets.TcpClient("127.0.0.1", 9222)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

function Find-EdgeExecutable {
    $running = Get-Process -Name "msedge" -ErrorAction SilentlyContinue |
        Where-Object { $_.Path } |
        Select-Object -First 1 -ExpandProperty Path
    if ($running -and (Test-Path $running)) { return $running }

    $candidates = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramW6432\Microsoft\Edge\Application\msedge.exe",
        "$env:LOCALAPPDATA\Microsoft\Edge\Application\msedge.exe"
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }

    $regKeys = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    )
    foreach ($rk in $regKeys) {
        try {
            $val = (Get-ItemProperty -Path $rk -ErrorAction SilentlyContinue)."(default)"
            if ($val -and (Test-Path $val)) { return $val }
        } catch {}
    }

    $cmd = Get-Command "msedge.exe" -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { return $cmd.Source }

    return $null
}

# 1. Start a dedicated persistent Edge window with CDP port 9222 WITHOUT closing existing Edge
if (Test-Port9222) {
    Write-Host "[1/3] Edge automation port 9222 is already active." -ForegroundColor Green
} else {
    Write-Host "[1/3] Opening dedicated Edge window for Turnitin (leaving your existing browser untouched)..."
    $edgeExe = Find-EdgeExecutable
    if (-not $edgeExe) {
        Write-Host "ERROR: Microsoft Edge (msedge.exe) could not be found on this PC." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }

    $profileDir = Join-Path $env:USERPROFILE ".turnitin_quick_submit\edge_profile"
    if (-not (Test-Path $profileDir)) {
        New-Item -ItemType Directory -Path $profileDir -Force | Out-Null
    }

    Start-Process -FilePath $edgeExe -ArgumentList @(
        "--remote-debugging-port=9222",
        "--user-data-dir=`"$profileDir`"",
        "--no-first-run",
        "--no-default-browser-check",
        "https://www.turnitin.com/t_home.asp?login=1&svr=01&lang=en_us&r=2.68477927684643"
    )

    $ready = $false
    for ($i = 0; $i -lt 20; $i++) {
        if (Test-Port9222) { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if ($ready) {
        Write-Host "      Edge automation port 9222 is ready." -ForegroundColor Green
    } else {
        Write-Host "WARNING: Port 9222 did not respond yet; continuing anyway..." -ForegroundColor Yellow
    }
}

# 2. Setup Python virtual environment if first run
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "[2/3] Setting up Python environment (first run only)..."
    $pyCmd = Get-Command "python" -ErrorAction SilentlyContinue
    if (-not $pyCmd) { $pyCmd = Get-Command "py" -ErrorAction SilentlyContinue }
    if (-not $pyCmd) {
        Write-Host "ERROR: Python 3.10+ is required. Install from https://www.python.org/downloads/ (check 'Add Python to PATH')." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
    & $pyCmd.Source -m venv (Join-Path $PSScriptRoot ".venv")
    & $venvPython -m pip install --upgrade pip
    & $venvPython -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")
} else {
    Write-Host "[2/3] Python environment ready." -ForegroundColor Green
}

# 3. Launch local UI server and open browser automatically
Write-Host "[3/3] Opening Turnitin Quick Submit UI at http://127.0.0.1:8765 ..." -ForegroundColor Green
& $venvPython (Join-Path $PSScriptRoot "run.py")
