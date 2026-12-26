param([switch]$ProbeVideo)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$system = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$cpu = Get-ItemProperty -LiteralPath 'HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\0'
$gpu = @()
try {
    $gpu = @(Get-CimInstance -ClassName Win32_VideoController | Select-Object Name,DriverVersion)
} catch {
    Write-Warning 'Windows no concedió acceso al inventario WMI de gráficos.'
}
$volume = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($project))
$os = [ordered]@{
    edicion = $system.EditionID
    version = $system.DisplayVersion
    compilacion = $system.CurrentBuildNumber
    revision = $system.UBR
    x64 = [Environment]::Is64BitOperatingSystem
}
$report = [ordered]@{
    windows = $os
    procesador = $cpu.ProcessorNameString.Trim()
    procesadores_logicos = [Environment]::ProcessorCount
    espacio_libre_gib = [Math]::Round($volume.AvailableFreeSpace / 1GB, 2)
    controladores_graficos = $gpu
}

if ($ProbeVideo) {
    $ffmpeg = Join-Path $project '.components\ffmpeg\bin\ffmpeg.exe'
    if (-not (Test-Path -LiteralPath $ffmpeg -PathType Leaf)) {
        $command = Get-Command ffmpeg -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        $ffmpeg = $command.Source
    }
    if ($ffmpeg) {
        $encoders = [ordered]@{}
        foreach ($encoder in @('libx264', 'h264_qsv', 'h264_amf', 'h264_nvenc')) {
            $process = [Diagnostics.Process]::new()
            try {
                $process.StartInfo.FileName = $ffmpeg
                $process.StartInfo.Arguments = "-hide_banner -v error -nostdin -f lavfi -i testsrc2=s=320x180:r=24:d=0.5 -vf format=nv12 -c:v $encoder -f null NUL"
                $process.StartInfo.UseShellExecute = $false
                $process.StartInfo.CreateNoWindow = $true
                $process.StartInfo.RedirectStandardError = $true
                $null = $process.Start()
                $stderr = $process.StandardError.ReadToEndAsync()
                if ($process.WaitForExit(15000)) {
                    $encoders[$encoder] = @{ disponible = $process.ExitCode -eq 0; detalle = $stderr.Result.Trim() }
                } else {
                    $process.Kill()
                    $process.WaitForExit()
                    $encoders[$encoder] = @{ disponible = $false; detalle = 'Tiempo agotado.' }
                }
            } catch {
                $encoders[$encoder] = @{ disponible = $false; detalle = $_.Exception.GetBaseException().Message }
            } finally {
                $process.Dispose()
            }
        }
        $report.codificadores_h264 = $encoders
    } else {
        $report.codificadores_h264 = @{ detalle = 'FFmpeg no encontrado.' }
    }
}
$report | ConvertTo-Json -Depth 4
