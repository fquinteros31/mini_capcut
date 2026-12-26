param([switch]$SkipInstaller, [string]$ExpectedVersion, [string]$PreviousInstaller, [string]$ExpectedEncoder,
      [string]$ExpectedModel, [string]$SharedModelsFolder, [string]$FFmpegFolder)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'release_names.ps1')
$project = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $project 'dist'
if (-not $ExpectedVersion) { $ExpectedVersion = Get-LatestReleaseVersion $dist }
Assert-ReleaseVersion $ExpectedVersion
$id = [Guid]::NewGuid().ToString('N')
$root = Join-Path $project "build\verificacion-$id"
$tempPath = Join-Path $root 'temp'
$env:LOCALAPPDATA = Join-Path $root 'Perfil local'
$env:TMP = $tempPath
$env:TEMP = $tempPath
New-Item -ItemType Directory -Force -Path $tempPath,$env:LOCALAPPDATA | Out-Null
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = Join-Path $env:SystemRoot 'Fonts'
$env:PATH = (Join-Path $env:SystemRoot 'System32') + ';' + $env:SystemRoot
$env:HF_HUB_OFFLINE = '1'
$env:HTTP_PROXY = 'http://127.0.0.1:9'
$env:HTTPS_PROXY = $env:HTTP_PROXY

$ffmpeg = Join-Path $project '.components\ffmpeg'
if ($FFmpegFolder) {
    $FFmpegFolder = (Resolve-Path -LiteralPath $FFmpegFolder).Path
    foreach ($exe in @('ffmpeg.exe','ffprobe.exe')) {
        if (-not (Test-Path -LiteralPath (Join-Path $FFmpegFolder $exe) -PathType Leaf)) {
            throw 'La carpeta seleccionada debe contener FFmpeg y FFprobe.'
        }
    }
}
$models = if ($SharedModelsFolder) {
    (Resolve-Path -LiteralPath $SharedModelsFolder).Path
} else {
    Join-Path $project '.components\models'
}
$fixture = Join-Path $project '.cache\ai-fixtures\habla.mp4'

function Prepare-Components($components) {
    New-Item -ItemType Directory -Force -Path $components | Out-Null
    if ($FFmpegFolder) {
        $pathSetting = ConvertTo-Json -InputObject ($FFmpegFolder.Replace('\','/')) -Compress
        [IO.File]::WriteAllText((Join-Path $components 'settings.ini'), "[General]`nffmpeg_folder=$pathSetting`n")
    } else {
        Copy-Item -LiteralPath $ffmpeg -Destination $components -Recurse
    }
    if ($SharedModelsFolder) {
        [IO.File]::WriteAllText((Join-Path $components 'carpeta-de-modelos.txt'), $models)
    } else {
        Copy-Item -LiteralPath $models -Destination $components -Recurse
    }
}

function Test-Editor($folder, $components, $report) {
    $version = Get-ReleaseVersion $folder
    if ($version -ne $ExpectedVersion) { throw "El paquete informa $version en vez de $ExpectedVersion." }
    $arguments = '--verificar-instalacion "' + $report + '" "' + $fixture + '"'
    $process = Start-Process -FilePath (Join-Path $folder 'MiVideoStudio.exe') -ArgumentList $arguments `
        -Wait -PassThru -WindowStyle Hidden
    if (-not (Test-Path -LiteralPath $report)) { throw "El ejecutable no generó $report." }
    $result = Get-Content -LiteralPath $report -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($process.ExitCode -ne 0 -or -not $result.packaged -or -not $result.components_ready -or -not $result.ffmpeg_ass -or -not $result.ai_runtime -or
        -not $result.mp4.audio -or $result.subtitles -lt 1 -or $result.data -ne $components) {
        throw ("Falló la verificación de distribución. " + ($result | ConvertTo-Json -Compress))
    }
    if ($ExpectedEncoder -and $result.mp4.encoder -ne $ExpectedEncoder) {
        throw ("El MP4 no se exportó con $ExpectedEncoder. " + ($result | ConvertTo-Json -Compress))
    }
    if ($ExpectedModel -and $result.whisper_model -ne $ExpectedModel) {
        throw ("Los subtítulos no se generaron con $ExpectedModel. " + ($result | ConvertTo-Json -Compress))
    }
    if ($SharedModelsFolder -and (Test-Path -LiteralPath (Join-Path $components 'models'))) {
        throw 'La prueba con modelos vinculados no debe crear copias de los modelos.'
    }
    $result
}

$extract = Join-Path $root 'Portable con espacios'
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $dist "MiVideoStudio_${ExpectedVersion}_Portable.zip"), $extract)
$portable = Join-Path $extract 'MiVideoStudio'
$portableComponents = Join-Path $portable 'datos\components'
Prepare-Components $portableComponents
$result = Test-Editor $portable $portableComponents (Join-Path $root 'portable.json')
$result | ConvertTo-Json -Compress
$portableHash = (Get-FileHash -LiteralPath (Join-Path $portable 'MiVideoStudio.exe')).Hash

if (-not $SkipInstaller) {
    $installed = Join-Path $root 'Instalado con espacios'
    $installer = Join-Path $dist "MiVideoStudio_${ExpectedVersion}_Setup.exe"
    $installArgs = "/S /MVS_TEST /D=$installed"
    if ($PreviousInstaller) {
        $oldSetup = (Resolve-Path -LiteralPath $PreviousInstaller).Path
        $previous = Start-Process -FilePath $oldSetup -ArgumentList $installArgs -Wait -PassThru -WindowStyle Hidden
        if ($previous.ExitCode -ne 0) { throw 'Falló la instalación de la versión anterior.' }
    }
    $keep = Join-Path $env:LOCALAPPDATA 'MiVideoStudio\prueba-conservacion.txt'
    $installedComponents = Join-Path $env:LOCALAPPDATA 'MiVideoStudio\components'
    Prepare-Components $installedComponents
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $keep) | Out-Null
    Set-Content -LiteralPath $keep -Value 'proyecto de prueba' -Encoding ASCII
    $process = Start-Process -FilePath $installer -ArgumentList $installArgs -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $keep)) { throw 'Falló la instalación o actualización de prueba.' }
    if ((Get-FileHash -LiteralPath (Join-Path $installed 'MiVideoStudio.exe')).Hash -ne $portableHash) {
        throw 'El ejecutable del instalador y el del portable son distintos.'
    }
    # La ruta activa de datos debe ser el perfil aislado, no la carpeta del ejecutable.
    $result = Test-Editor $installed $installedComponents (Join-Path $root 'installer.json')
    $result | ConvertTo-Json -Compress
    if (-not $PreviousInstaller) {
        $upgrade = Start-Process -FilePath $installer -ArgumentList $installArgs -Wait -PassThru -WindowStyle Hidden
        if ($upgrade.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $keep)) { throw 'Falló la prueba de reinstalación.' }
    }
    $removed = Start-Process -FilePath (Join-Path $installed 'Desinstalar.exe') -ArgumentList '/S /MVS_TEST' -Wait -PassThru -WindowStyle Hidden
    $installedModels = if ($SharedModelsFolder) { $models } else { Join-Path $installedComponents 'models' }
    $smallWeights = Get-ChildItem -LiteralPath (Join-Path $installedModels 'faster-whisper-small') `
        -Recurse -File -Filter 'model.bin' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($removed.ExitCode -ne 0 -or (Test-Path -LiteralPath (Join-Path $installed 'MiVideoStudio.exe')) -or
        (Test-Path -LiteralPath (Join-Path $installed 'asistente-local.md')) -or
        -not (Test-Path -LiteralPath $keep) -or -not $smallWeights) {
        throw 'Falló la prueba de desinstalación o conservación de datos.'
    }
    if ($SharedModelsFolder -and
        (Get-Content -LiteralPath (Join-Path $installedComponents 'carpeta-de-modelos.txt') -Raw -Encoding UTF8) -ne $models) {
        throw 'La desinstalación cambió la carpeta vinculada del perfil.'
    }
}
Write-Output "Verificación de distribución: $root"
Write-Output 'No se modificó dist. Para retirar paquetes anteriores usa scripts/clean_release_artifacts.ps1 con -Apply.'
