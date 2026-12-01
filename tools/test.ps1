# Run Clip Creator's pytest suite in the project's .venv.
#
#   powershell -ExecutionPolicy Bypass -File tools\test.ps1
#
# Creates .venv on first use, installs requirements.txt when the runtime
# packages are missing, installs requirements-dev.txt when pytest is missing,
# then runs `python -m pytest -q`. Passes pytest's exit code back to the caller.

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Venv = Join-Path $Root ".venv"
$Python = Join-Path $Venv "Scripts\python.exe"

function Invoke-Python {
    param([string[]]$Arguments)
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "python $($Arguments -join ' ') failed with exit code $LASTEXITCODE"
    }
}

if (-not (Test-Path $Python)) {
    Write-Host "[setup] Creating virtual environment in .venv ..."
    $made = $false
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv $Venv
        if ($LASTEXITCODE -eq 0) { $made = $true }
    }
    if (-not $made -and (Get-Command python -ErrorAction SilentlyContinue)) {
        & python -m venv $Venv
        if ($LASTEXITCODE -eq 0) { $made = $true }
    }
    if (-not $made -or -not (Test-Path $Python)) {
        throw "Python 3 was not found. Install it from https://www.python.org/downloads/ and tick 'Add python.exe to PATH'."
    }
    Invoke-Python @("-m", "pip", "install", "-q", "-r", "requirements.txt", "-r", "requirements-dev.txt")
}

# A .venv made before waitress existed still needs the current runtime deps.
& $Python -c "import flask" 2>$null
if ($LASTEXITCODE -ne 0) {
    Invoke-Python @("-m", "pip", "install", "-q", "-r", "requirements.txt")
}

& $Python -c "import pytest" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[setup] Installing dev dependencies ..."
    Invoke-Python @("-m", "pip", "install", "-q", "-r", "requirements-dev.txt")
}

& $Python -m pytest -q
exit $LASTEXITCODE
