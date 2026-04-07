# deploy.ps1 — AlgoTrade PowerShell Deploy Script for Windows Server
# Run as Administrator

$ErrorActionPreference = "Stop"

$ProjectRoot = Get-Location
$BackendDir = "$ProjectRoot\backend_ws"
$FrontendDir = "$ProjectRoot\trading-terminal"
$NginxHtmlDir = "C:\nginx\html\algotrade"
$BuildDir = "$FrontendDir\dist\trading-terminal\browser"

Write-Host "`n=== [1/4] Pulling latest code ===" -ForegroundColor Cyan
# git pull # Uncomment if running from a git repo on the server

Write-Host "=== [2/4] Updating Backend dependencies ===" -ForegroundColor Cyan
if (!(Test-Path "$BackendDir\venv")) {
    Write-Host "Creating venv..."
    python -m venv "$BackendDir\venv"
}
& "$BackendDir\venv\Scripts\pip.exe" install -r "$BackendDir\requirements.txt" --quiet

Write-Host "=== [3/4] Building Frontend (Production) ===" -ForegroundColor Cyan
Set-Location $FrontendDir
npm install --quiet
npm run build:prod
Set-Location $ProjectRoot

Write-Host "=== [4/4] Publishing to Nginx ===" -ForegroundColor Cyan
if (!(Test-Path $NginxHtmlDir)) {
    New-Item -ItemType Directory -Force -Path $NginxHtmlDir
}

# Clear old files and copy new build
Remove-Item -Path "$NginxHtmlDir\*" -Recurse -ErrorAction SilentlyContinue
Copy-Item -Path "$BuildDir\*" -Destination $NginxHtmlDir -Recurse -Force

Write-Host "`n=== [5/5] Restarting Background Service ===" -ForegroundColor Cyan
# Restart the service via nssm (if installed)
nssm restart AlgoTradeBackend

Write-Host "`n🎉 Deployment Complete!" -ForegroundColor Green
Write-Host "Frontend: http://localhost (via Nginx)"
Write-Host "Backend API: http://localhost/api/health"
