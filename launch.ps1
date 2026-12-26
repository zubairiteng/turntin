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
    # 1. Grab path from currently running msedge process (most reliable!)
    $running = Get-Process -Name "msedge" -ErrorAction SilentlyContinue |
        Where-Object { $_.Path } |
        Select-Object -First 1 -ExpandProperty Path
    if ($running -and (Test-Path $running)) { return $running }

    # 2. Standard installation paths
    $candidates = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramW6432\Microsoft\Edge\Application\msedge.exe",
        "$env:LOCALAPPDATA\Microsoft\Edge\Application\msedge.exe"
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }

    # 3. Windows Registry App Paths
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

    # 4. PATH lookup
    $cmd = Get-Command "msedge.exe" -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { return $cmd.Source }

    return $null
}

# 1. Ensure Edge is running with remote debugging port 9222
if (Test-Port9222) {
    Write-Host "[1/3] Microsoft Edge debugging port 9222 is already active." -ForegroundColor Green
} else {
    Write-Host "[1/3] Preparing Microsoft Edge with debugging port 9222..."
    $edgeExe = Find-EdgeExecutable
    if (-not $edgeExe) {
        Write-Host "ERROR: Microsoft Edge (msedge.exe) could not be found on this PC." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
    Write-Host "      Found Edge: $edgeExe" -ForegroundColor DarkGray

    Get-Process -Name "msedge" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
    Start-Process -FilePath $edgeExe -ArgumentList "--remote-debugging-port=9222"

    # Wait up to 8 seconds for CDP port 9222
    for ($i = 0; $i -lt 16; $i++) {
        if (Test-Port9222) { break }
        Start-Sleep -Milliseconds 500
    }
}

# 2. Setup Python virtual environment if first run
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "[2/3] Setting up Python environment (first run only)..."
    $pyCmd = Get-Command "python" -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        $pyCmd = Get-Command "py" -ErrorAction SilentlyContinue
    }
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
