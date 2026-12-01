$ErrorActionPreference = 'Stop'

function Invoke-SetupCommand {
    param([string]$Program, [string[]]$Arguments)

    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program failed with exit code $LASTEXITCODE."
    }
}

$pythonLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $pythonLauncher) { throw 'Install Python 3.12 with the Windows Python launcher (py.exe).' }
if (-not $npm) { throw 'Install Node.js 22 or newer and reopen PowerShell.' }

Push-Location -LiteralPath $PSScriptRoot
try {
    Write-Host '[1/4] Preparing Python 3.12 environment'
    $venvPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Invoke-SetupCommand $pythonLauncher.Source @('-3.12', '-m', 'venv', '.venv')
    }
    $pythonVersion = & $venvPython --version
    if ($LASTEXITCODE -ne 0 -or $pythonVersion -notmatch '^Python 3\.12\.') {
        throw "Expected Python 3.12 in .venv. Found: $pythonVersion"
    }

    Write-Host '[2/4] Installing Python dependencies'
    Invoke-SetupCommand $venvPython @('-m', 'pip', 'install', '-r', 'requirements.txt')
    Write-Host '[3/4] Installing frontend dependencies'
    Invoke-SetupCommand $npm.Source @('--prefix', 'frontend', 'ci')
    Write-Host '[4/4] Building the frontend'
    Invoke-SetupCommand $npm.Source @('--prefix', 'frontend', 'run', 'build')
    Write-Host 'Setup complete. Open this folder in PyCharm and run run.py.'
} finally {
    Pop-Location
}
