"""Exporta la mezcla o una pista del montaje a un WAV estéreo verificado."""

import math
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from .audio_tracks import audio_items
from .media import Cancelled, MediaError, protect_sources, publish_output
from .render import extract_edit_voice


def validate_wav_name(path):
    target = Path(path)
    if target.suffix.lower() != ".wav":
        raise MediaError("El archivo de audio debe tener extensión WAV.")
    if not target.name.strip() or target.name in {".wav", "..wav"}:
        raise MediaError("Escribe un nombre de archivo WAV válido.")


def export_wav(tools, edit, source, destination, cancel, progress, *, fragment=None,
               overwrite=False, protected=()):
    edit.validate()
    target = Path(destination).resolve()
    validate_wav_name(target)
    if not target.parent.is_dir():
        raise MediaError("La carpeta de destino no existe.")
    sources = [clip.media.path for clip in edit.clips]
    sources.extend(layer.media.path for layer in edit.overlays)
    sources.extend(sound.media.path for _, _, sound in audio_items(edit.audio_tracks))
    sources.extend(Path(path) for path in protected)
    protect_sources(target, sources)
    if fragment is not None:
        start, end = fragment
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= edit.duration):
            raise MediaError("El intervalo del WAV debe quedar dentro del montaje.")
    if target.exists() and not overwrite:
        raise MediaError("El archivo de destino ya existe.")
    if cancel.is_set():
        raise Cancelled("Exportación de audio cancelada.")
    progress(5)
    if cancel.is_set():
        raise Cancelled("Exportación de audio cancelada.")
    expected = (fragment[1] - fragment[0]) if fragment is not None else edit.duration
    with TemporaryDirectory(prefix="mvs-audio-", dir=target.parent) as work:
        staged = Path(work) / "audio.wav"
        extract_edit_voice(tools, edit, source, staged, cancel, fragment=fragment, stereo=True, processed=True)
        if cancel.is_set():
            raise Cancelled("Exportación de audio cancelada.")
        progress(90)
        try:
            with wave.open(str(staged), "rb") as exported:
                channels, width = exported.getnchannels(), exported.getsampwidth()
                rate, frames = exported.getframerate(), exported.getnframes()
        except (OSError, wave.Error) as error:
            raise MediaError("El WAV exportado no se pudo verificar.") from error
        if (channels, width, rate) != (2, 2, 48000) or frames <= 0 or abs(frames / rate - expected) > 0.06:
            raise MediaError("El WAV exportado no conserva el formato estéreo de 48 kHz o la duración elegida.")
        if cancel.is_set():
            raise Cancelled("Exportación de audio cancelada.")
        publish_output(staged, target, overwrite)
    progress(100)
    return target
