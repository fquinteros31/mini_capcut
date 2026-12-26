param([switch]$Interface, [switch]$IA)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Ejecuta primero scripts/setup.ps1.' }
if ($Interface) { $env:MVS_TEST_UI = '1' }
if ($IA) { $env:MVS_TEST_AI = '1' }
Push-Location -LiteralPath $project
try {
    & $python -m unittest discover -s tests -v
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
