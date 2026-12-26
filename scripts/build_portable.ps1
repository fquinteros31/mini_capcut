param([Parameter(Mandatory = $true)][string]$Bundle)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'release_names.ps1')
$project = Split-Path -Parent $PSScriptRoot
$stage = (Resolve-Path -LiteralPath $Bundle).Path
if (-not (Test-Path -LiteralPath (Join-Path $stage 'MiVideoStudio.exe'))) { throw 'Selecciona el resultado de build.ps1.' }
$version = Get-ReleaseVersion $stage
& py -3.12 (Join-Path $project 'packaging\archive.py') portable $stage (Join-Path $project "dist\MiVideoStudio_${version}_Portable.zip")
if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el ZIP portable.' }
& py -3.12 (Join-Path $project 'packaging\archive.py') source $project (Join-Path $project "dist\MiVideoStudio_${version}_Source.zip")
if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el ZIP del código fuente.' }
