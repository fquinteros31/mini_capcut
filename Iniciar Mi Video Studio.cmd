@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Falta el entorno .venv. Consulta README.md.
    pause
    exit /b 1
)
start "Mi Video Studio" ".venv\Scripts\pythonw.exe" -m mi_video_studio
