# Builds HusnexaShareShield.exe and HusnexaShareShield-Setup.exe.   Run:  powershell -File build.ps1
# The build happens in TEMP because of Windows' 260-character path limit.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$ico = Join-Path $PSScriptRoot "shareshield.ico"
$wr = Join-Path $env:TEMP "pb"
if (Test-Path $wr) { Remove-Item $wr -Recurse -Force }
New-Item -ItemType Directory -Force $wr | Out-Null

python icon.py $ico
if ($LASTEXITCODE -ne 0) { throw "icon failed" }

python -m PyInstaller --noconfirm --clean --windowed --name HusnexaShareShield --icon $ico --paths $PSScriptRoot `
  --distpath "$wr\dist" --workpath "$wr\work" --specpath $wr `
  --hidden-import pystray._win32 --hidden-import icon --collect-all psutil `
  --add-data "$PSScriptRoot\hx_logo.png;." `
  --add-data "$PSScriptRoot\logos;logos" `
  --exclude-module numpy app.py
if ($LASTEXITCODE -ne 0) { throw "App build failed" }

python -m PyInstaller --noconfirm --clean --windowed --onefile --name HusnexaShareShield-Setup --icon $ico `
  --distpath "$PSScriptRoot\dist" --workpath "$wr\work_setup" --specpath $wr `
  --add-data "$wr\dist\HusnexaShareShield;payload" setup_installer.py
if ($LASTEXITCODE -ne 0) { throw "Setup build failed" }

Write-Host "Ready: $PSScriptRoot\dist\HusnexaShareShield-Setup.exe"
