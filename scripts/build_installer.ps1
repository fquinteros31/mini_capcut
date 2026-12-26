param([Parameter(Mandatory = $true)][string]$Bundle)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'release_names.ps1')
$project = Split-Path -Parent $PSScriptRoot
$stage = (Resolve-Path -LiteralPath $Bundle).Path
$nsis = Join-Path $project '.components\build-tools\nsis-3.12'
$compiler = Get-ChildItem -LiteralPath $nsis -Recurse -File -Filter makensis.exe | Select-Object -First 1
if (-not $compiler) { throw 'Primero prepara el compilador NSIS con setup_build_tools.ps1.' }
$version = Get-ReleaseVersion $stage
$dist = Join-Path $project 'dist'
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$inProgress = Join-Path $dist ("MiVideoStudio_Setup-" + [Guid]::NewGuid().ToString('N') + '.exe')
try {
    & $compiler.FullName /INPUTCHARSET UTF8 /V2 "/DINPUT_DIR=$stage" "/DOUT_FILE=$inProgress" "/DAPP_VERSION=$version" `
        (Join-Path $project 'packaging\installer.nsi')
    if ($LASTEXITCODE -ne 0) { throw 'NSIS no pudo construir el instalador.' }
    Move-Item -LiteralPath $inProgress -Destination (Join-Path $dist "MiVideoStudio_${version}_Setup.exe") -Force
} finally {
    if (Test-Path -LiteralPath $inProgress -PathType Leaf) { Remove-Item -LiteralPath $inProgress }
}
