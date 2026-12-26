$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$buildTools = Join-Path $project '.components\build-tools'
$wheels = Join-Path $buildTools 'wheels'
$tempPath = Join-Path $buildTools 'pip-temp'
New-Item -ItemType Directory -Force -Path $wheels,$tempPath | Out-Null
$env:TMP = $tempPath
$env:TEMP = $tempPath

$requirements = Join-Path $project 'requirements-build.txt'
& py -3.12 -m pip --isolated --disable-pip-version-check --no-cache-dir download --index-url https://pypi.org/simple --only-binary=:all: --dest $wheels -r $requirements
if ($LASTEXITCODE -ne 0) { throw 'No se pudieron descargar las herramientas de compilación.' }
foreach ($target in @('.venv', '.components\ai')) {
    $venv = Join-Path $project $target
    if (-not (Test-Path -LiteralPath (Join-Path $venv 'Scripts\python.exe'))) { throw "Falta el entorno $target." }
    & py -3.12 -m pip --python $venv --isolated --disable-pip-version-check install --no-index --find-links $wheels -r $requirements
    if ($LASTEXITCODE -ne 0) { throw "No se pudo preparar PyInstaller en $target." }
}

$nsis = Join-Path $buildTools 'nsis-3.12'
if (-not (Test-Path -LiteralPath $nsis)) {
    & py -3.12 (Join-Path $project 'packaging\provision_nsis.py') $buildTools
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo preparar el compilador NSIS.' }
}
$compiler = Get-ChildItem -LiteralPath $nsis -Recurse -File -Filter makensis.exe | Select-Object -First 1
if (-not $compiler) { throw 'El ZIP de NSIS no contiene el compilador esperado.' }
& $compiler.FullName /VERSION
if ($LASTEXITCODE -ne 0) { throw 'No se pudo ejecutar el compilador NSIS.' }
