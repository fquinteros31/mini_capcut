param([string]$Dist = '', [string]$Version = '', [string]$KeepInstallerVersion = '', [switch]$Apply)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'release_names.ps1')
$project = Split-Path -Parent $PSScriptRoot
if (-not $Dist) { $Dist = Join-Path $project 'dist' }
if (-not $Version) { $Version = Get-LatestReleaseVersion $Dist }
Assert-ReleaseVersion $Version
$planned = @(Get-OlderReleaseArtifacts -Dist $Dist -Version $Version -KeepInstallerVersion $KeepInstallerVersion)
if ($planned.Count -eq 0) {
    Write-Output 'No hay paquetes anteriores para retirar.'
    exit 0
}
Write-Output "Paquetes anteriores planificados ($($planned.Count)):"
foreach ($item in $planned) {
    Write-Output ("- " + $item.File.Name + " (" + $item.File.Length + " bytes)")
}
if (-not $Apply) {
    Write-Output 'Vista previa sin cambios. Repite con -Apply para retirar solo esta lista.'
    exit 0
}
foreach ($item in $planned) {
    Remove-Item -LiteralPath $item.File.FullName -ErrorAction Stop
    Write-Output ("Paquete anterior eliminado: " + $item.File.Name)
}
