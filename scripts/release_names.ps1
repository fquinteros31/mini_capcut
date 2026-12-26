$releaseVersionPattern = '[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?'

function Assert-ReleaseVersion([string]$Version) {
    if ($Version -cnotmatch "^$releaseVersionPattern$") {
        throw "Versión de distribución inválida: $Version"
    }
}

function Get-ReleaseVersion([string]$Bundle) {
    $version = (Get-Content -LiteralPath (Join-Path $Bundle 'version.txt') -Raw).Trim()
    Assert-ReleaseVersion $version
    return $version
}

function Sort-ReleaseVersions([string[]]$Versions) {
    $Versions | Select-Object -Unique | ForEach-Object {
        [pscustomobject]@{
            Release = $_
            Number = [version]($_ -split '[-+]', 2)[0]
            Stable = $_ -notmatch '-'
        }
    } | Sort-Object Number,Stable,Release -Descending | Select-Object -ExpandProperty Release
}

function Get-LatestReleaseVersion([string]$Dist) {
    $versions = Get-ChildItem -LiteralPath $Dist -File -Filter 'MiVideoStudio_*_Portable.zip' |
        ForEach-Object {
            if ($_.Name -cmatch "^MiVideoStudio_(${releaseVersionPattern})_Portable\.zip$") {
                $Matches[1]
            }
        }
    if (-not $versions) { throw 'No hay un ZIP portable con versión en dist.' }
    Sort-ReleaseVersions $versions | Select-Object -First 1
}

function Clear-OlderReleaseArtifacts([string]$Dist, [string]$Version) {
    Assert-ReleaseVersion $Version
    $directory = Get-Item -LiteralPath $Dist
    if (-not $directory.PSIsContainer -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'La carpeta de distribución debe ser un directorio local.'
    }
    $artifacts = @(Get-ChildItem -LiteralPath $directory.FullName -File -Filter 'MiVideoStudio_*' |
        ForEach-Object {
            if ($_.Name -cmatch "^MiVideoStudio_(${releaseVersionPattern})_(?:Portable\.zip|Source\.zip|Setup\.exe)$" -and
                -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                [pscustomobject]@{ Release = $Matches[1]; File = $_ }
            }
        })
    $current = @($artifacts | Where-Object { $_.Release -ceq $Version -and $_.File.Length -gt 0 })
    if ($current.Count -ne 3) { throw "Faltan paquetes de $Version para completar la limpieza de dist." }

    $versions = @(Sort-ReleaseVersions $artifacts.Release)
    $older = @($versions | Select-Object -Skip ([array]::IndexOf($versions, $Version) + 1))
    foreach ($artifact in $artifacts) {
        if ($artifact.Release -cin $older) {
            Remove-Item -LiteralPath $artifact.File.FullName -ErrorAction Stop
            Write-Output "Paquete anterior eliminado: $($artifact.File.Name)"
        }
    }
}
