$ErrorActionPreference = "Stop"

$edgeCandidates = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "$env:LocalAppData\Microsoft\Edge\Application\msedge.exe"
)

$edgeExe = $edgeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edgeExe) {
    Write-Error "Could not locate msedge.exe."
    exit 1
}

Write-Host "Starting Microsoft Edge with --remote-debugging-port=9222..." -ForegroundColor Cyan
Start-Process -FilePath $edgeExe -ArgumentList "--remote-debugging-port=9222"
Write-Host "Edge started. Open or pin your Turnitin tab and ensure you are signed in." -ForegroundColor Green
