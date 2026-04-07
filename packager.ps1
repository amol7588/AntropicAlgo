$ErrorActionPreference = "Stop"
$ProjectRoot = Get-Location
$DistPackage = "$ProjectRoot\dist_package"
$ZipName = "AlgoTrade_Production.zip"

Write-Host "--- Starting Package Process ---"

# Step 1: Build Frontend
Write-Host "Building Frontend (Angular)..."
Push-Location "$ProjectRoot\trading-terminal"
try {
    npm run build -- --configuration production
} finally {
    Pop-Location
}

Write-Host "Creating dist_package directory..."
if (Test-Path $DistPackage) {
    Remove-Item -Path $DistPackage -Recurse -Force
}
New-Item -ItemType Directory -Path "$DistPackage\wwwroot" | Out-Null
New-Item -ItemType Directory -Path "$DistPackage\backend" | Out-Null

Write-Host "Copying Frontend Build..."
Copy-Item -Path "$ProjectRoot\trading-terminal\dist\trading-terminal\browser\*" -Destination "$DistPackage\wwwroot\" -Recurse -Force

Write-Host "Copying web.config to wwwroot..."
Copy-Item -Path "$ProjectRoot\trading-terminal\public\web.config" -Destination "$DistPackage\wwwroot\" -Force -ErrorAction SilentlyContinue

Write-Host "Copying Backend Files..."
$BackendSource = "$ProjectRoot\backend_ws"
$BackendDest = "$DistPackage\backend"

Get-ChildItem -Path $BackendSource -Recurse | Where-Object {
    $_.FullName -notmatch '\\venv\\' -and
    $_.FullName -notmatch '\\__pycache__\\' -and
    $_.Name -ne '.env' -and
    $_.Extension -ne '.log' -and
    $_.Extension -ne '.csv'
} | ForEach-Object {
    $relativePath = $_.FullName.Substring($BackendSource.Length + 1)
    $destPath = Join-Path $BackendDest $relativePath
    if ($_.PSIsContainer) {
        if (!(Test-Path $destPath)) {
            New-Item -ItemType Directory -Path $destPath | Out-Null
        }
    } else {
        $parent = Split-Path $destPath
        if (!(Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        Copy-Item -Path $_.FullName -Destination $destPath -Force
    }
}

Write-Host "Copying Configs and READMEs..."
$FilesToCopy = @(
    "README_IIS.md",
    "README_WINDOWS.md",
    "deploy.ps1",
    "nginx.conf",
    "nginx_windows.conf",
    "start_backend.bat",
    "algotrade-backend.service"
)

foreach ($file in $FilesToCopy) {
    if (Test-Path "$ProjectRoot\$file") {
        Copy-Item -Path "$ProjectRoot\$file" -Destination "$DistPackage\" -Force
        Write-Host "  Included: $file"
    }
}

Write-Host "Zipping everything up to $ZipName..."
if (Test-Path "$ProjectRoot\$ZipName") {
    Remove-Item -Path "$ProjectRoot\$ZipName" -Force
}
Compress-Archive -Path "$DistPackage\*" -DestinationPath "$ProjectRoot\$ZipName" -Force

Write-Host "--- Package creation complete: $ZipName ---"
