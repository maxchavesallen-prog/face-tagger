# One-time setup. Run from this folder in PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Python isn't installed. Get Python 3.12 from https://www.python.org/downloads/ and tick 'Add python.exe to PATH'."
}
# onnxruntime has no wheels for 32-bit Python or brand-new Python releases, so prefer 3.12.
& py -3.12 --version 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing Python 3.12 (64-bit)..."
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
}
Write-Host "Creating virtual environment..."
if (Test-Path .venv) { Remove-Item .venv -Recurse -Force }
py -3.12 -m venv .venv
if ($LASTEXITCODE -ne 0) { throw "Couldn't create the Python environment." }
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Package install failed. Scroll up for the red error lines." }
Write-Host "Downloading face models (about 290 MB, one time)..."
& $py download_models.py
if ($LASTEXITCODE -ne 0) { throw "Model download failed." }
& $py register_claude.py
Write-Host ""
Write-Host "Done. Fully quit Claude Desktop (right-click its tray icon > Quit) and open it again."
