$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$fixtures = Join-Path $root '.cache\ai-fixtures'
$ffmpeg = Join-Path $root '.components\ffmpeg\bin\ffmpeg.exe'
New-Item -ItemType Directory -Force -Path $fixtures | Out-Null
$portrait = Join-Path $fixtures 'retrato.png'
$audio = Join-Path $fixtures 'voz.wav'

if (-not (Test-Path -LiteralPath $portrait)) {
    $sample = 'https://raw.githubusercontent.com/scikit-image/scikit-image/v0.24.0/skimage/data/astronaut.png'
    Invoke-WebRequest -UseBasicParsing -Uri $sample -OutFile $portrait
}

Add-Type -AssemblyName System.Speech
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice = $speaker.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'es-*' } | Select-Object -First 1
    if (-not $voice) { throw 'La prueba necesita una voz de Windows en español.' }
    $speaker.SelectVoice($voice.VoiceInfo.Name)
    $speaker.SetOutputToWaveFile($audio)
    $sentence = 'Hola, hoy probamos los subt' + [char]237 + 'tulos autom' + [char]225 + 'ticos en espa' + [char]241 + 'ol. El video se procesa en este computador.'
    $speaker.Speak($sentence)
} finally {
    $speaker.Dispose()
}

& $ffmpeg -v error -y -loop 1 -i $portrait -i $audio -t 2 -r 12 -c:v libx264 -pix_fmt yuv420p -c:a aac (Join-Path $fixtures 'persona.mp4')
if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el clip del retrato.' }
& $ffmpeg -v error -y -f lavfi -i 'color=0x223044:s=320x180:r=24' -i $audio -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac (Join-Path $fixtures 'habla.mp4')
if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el clip con voz.' }
