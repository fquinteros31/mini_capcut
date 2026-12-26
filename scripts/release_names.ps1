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

function Get-OlderReleaseArtifacts([string]$Dist, [string]$Version, [string]$KeepInstallerVersion = '') {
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
    if ($current.Count -ne 3) { throw "Faltan paquetes de $Version para planificar la limpieza de dist." }
    $versions = @(Sort-ReleaseVersions $artifacts.Release)
    $index = [array]::IndexOf($versions, $Version)
    if ($index -lt 0) { throw "No se encontró la versión $Version en dist." }
    $older = @($versions | Select-Object -Skip ($index + 1))
    if ($KeepInstallerVersion) {
        Assert-ReleaseVersion $KeepInstallerVersion
        if ($KeepInstallerVersion -notin $older) {
            throw "La versión a conservar debe ser anterior a $Version y existir en dist."
        }
    } else {
        $kept = @($older | Where-Object {
            $candidate = $_
            @($artifacts | Where-Object {
                $_.Release -ceq $candidate -and $_.File.Extension -ieq '.exe' -and $_.File.Length -gt 0
            }).Count -gt 0
        } | Select-Object -First 1)
        $KeepInstallerVersion = if ($kept.Count -gt 0) { [string]$kept[0] } else { '' }
    }
    @($artifacts | Where-Object {
        $artifact = $_
        ($artifact.Release -cin $older) -and -not (
            $KeepInstallerVersion -and $artifact.Release -ceq $KeepInstallerVersion -and $artifact.File.Extension -ieq '.exe')
    } | Sort-Object Release, @{ Expression = { $_.File.Name } })
}
