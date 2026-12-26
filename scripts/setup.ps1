$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $project '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    & py -3.12 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno de Python 3.12.' }
}
& $python -m pip --isolated --disable-pip-version-check install --index-url https://pypi.org/simple `
    --only-binary=:all: -r (Join-Path $project 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias del editor.' }
