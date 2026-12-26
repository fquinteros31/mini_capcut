param([switch]$Interface, [switch]$IA, [switch]$Offscreen, [string]$Pattern = 'test_*.py')
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Ejecuta primero scripts/setup.ps1.' }
if ($Offscreen) {
    $Interface = $true
    $env:QT_QPA_PLATFORM = 'offscreen'
    $env:QT_SCALE_FACTOR = '1.25'
    $env:QT_QPA_FONTDIR = Join-Path $env:WINDIR 'Fonts'
}
if ($Interface) { $env:MVS_TEST_UI = '1' }
if ($IA) { $env:MVS_TEST_AI = '1' }
Push-Location -LiteralPath $project
try {
    $arguments = @((Join-Path $PSScriptRoot 'run_tests.py'), '--pattern', $Pattern)
    if ($Offscreen) { $arguments += '--offscreen' }
    & $python -B @arguments
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
