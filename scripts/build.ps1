param([string]$ReleaseName = '0.13.0')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'release_names.ps1')
Assert-ReleaseVersion $ReleaseName
$project = Split-Path -Parent $PSScriptRoot
$id = [Guid]::NewGuid().ToString('N')
$stage = Join-Path $project "build\release-$id"
$bin = Join-Path $stage 'bin'
New-Item -ItemType Directory -Path $stage -Force | Out-Null
$editorPython = Join-Path $project '.venv\Scripts\python.exe'
$aiPython = Join-Path $project '.components\ai\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'

& $editorPython -m PyInstaller --noconfirm --onedir --windowed --noupx --log-level WARN --name MiVideoStudio `
    --paths $project --distpath $bin --workpath (Join-Path $stage 'editor') --specpath $stage `
    (Join-Path $project 'packaging\launch_editor.py')
if ($LASTEXITCODE -ne 0) { throw 'No se pudo construir el editor.' }

& $aiPython -m PyInstaller --noconfirm --onedir --console --noupx --log-level WARN --name MiVideoStudioAI `
    --paths $project --distpath $bin --workpath (Join-Path $stage 'ai') --specpath $stage `
    --collect-data faster_whisper --collect-binaries ctranslate2 --collect-binaries onnxruntime `
    (Join-Path $project 'packaging\launch_ai.py')
if ($LASTEXITCODE -ne 0) { throw 'No se pudo construir el entorno autónomo de IA.' }

$bundle = Join-Path $bin 'MiVideoStudio'
$runtime = Join-Path $bundle 'components\ai-runtime'
New-Item -ItemType Directory -Path (Split-Path -Parent $runtime) -Force | Out-Null
$worker = (Resolve-Path -LiteralPath (Join-Path $bin 'MiVideoStudioAI')).Path
$stageRoot = (Resolve-Path -LiteralPath $stage).Path + '\'
if (-not $worker.StartsWith($stageRoot, [StringComparison]::OrdinalIgnoreCase) -or
    -not [IO.Path]::GetFullPath($runtime).StartsWith($stageRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'El motor de IA debe permanecer dentro del directorio de compilación.'
}
Move-Item -LiteralPath $worker -Destination $runtime
foreach ($file in @('LICENSES.md','CHANGELOG.md','docs\distribucion-windows.md','docs\asistente-local.md','docs\traslado-actualizacion.md')) {
    Copy-Item -LiteralPath (Join-Path $project $file) -Destination $bundle
}
Set-Content -LiteralPath (Join-Path $bundle 'version.txt') -Value $ReleaseName -Encoding ASCII
& $editorPython (Join-Path $project 'packaging\collect_notices.py') $bundle
if ($LASTEXITCODE -ne 0) { throw 'No se pudieron reunir los avisos de terceros.' }
Write-Output $bundle
