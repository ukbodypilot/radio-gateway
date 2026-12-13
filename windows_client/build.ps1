# Build RadioGatewayClient.exe on Windows.
#
#   powershell -ExecutionPolicy Bypass -File windows_client\build.ps1
#
# Everything happens in windows_client\build (a private venv, nothing is
# installed system-wide); the exe ends up in windows_client\dist. Needed only
# when launcher.py or requirements.txt changes: the client itself updates from
# the gateway.
param([string]$Python = "py", [switch]$Keep)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
function Run { & $args[0] $args[1..($args.Length - 1)]; if ($LASTEXITCODE -ne 0) { throw "$($args -join ' ') failed ($LASTEXITCODE)" } }

$venv = "build\venv\Scripts\python.exe"
if (-not (Test-Path $venv)) { Run $Python -m venv build\venv }
Run $venv -m pip install --quiet --disable-pip-version-check -r requirements.txt
if (Test-Path build\client) { Remove-Item -Recurse -Force build\client }
Run $venv bundle.py build\client
Run $venv -m PyInstaller --noconfirm --clean --onefile --windowed --name RadioGatewayClient `
    --distpath dist --workpath build\work --specpath build `
    --collect-submodules scipy.signal --hidden-import pystray._win32 `
    --add-data "$PSScriptRoot\build\client;client" launcher.py
if (-not $Keep) { Remove-Item -Recurse -Force build }
Write-Host "Built $PSScriptRoot\dist\RadioGatewayClient.exe"
