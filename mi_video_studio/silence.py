"""Detección de silencios y retirada de tramos silenciosos del montaje."""

import math
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .media import Cancelled, MediaError
from .render import extract_edit_voice
from .trim import remove_interval


@dataclass(frozen=True)
class SilenceInterval:
    start: float
    end: float

    @property
    def duration(self):
        return self.end - self.start


def _scan_wav(path, threshold_db, min_duration, cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Detección de silencios cancelada.")
    threshold = 10 ** (threshold_db / 20) * 32768
    intervals = []
    silence_start = None
    frame_cursor = 0
    try:
        with wave.open(str(path), "rb") as source:
            channels, width, rate = source.getnchannels(), source.getsampwidth(), source.getframerate()
            if width != 2 or channels < 1:
                raise MediaError("La detección de silencios necesita un WAV PCM de 16 bits.")
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled("Detección de silencios cancelada.")
                data = source.readframes(65536)
                if not data:
                    break
                values = array("h")
                values.frombytes(data)
                if sys.byteorder != "little":
                    values.byteswap()
                frames = len(values) // channels
                for index in range(frames):
                    base = index * channels
                    amplitude = max(abs(values[base + channel]) for channel in range(channels))
                    if amplitude <= threshold:
                        if silence_start is None:
                            silence_start = frame_cursor + index
                    elif silence_start is not None:
                        end = frame_cursor + index
                        if (end - silence_start) / rate >= min_duration - 1e-9:
                            intervals.append(SilenceInterval(silence_start / rate, end / rate))
                        silence_start = None
                frame_cursor += frames
    except (OSError, wave.Error) as error:
        raise MediaError(f"No se pudo analizar el audio para detectar silencios. {error}") from error
    if silence_start is not None:
        end = frame_cursor
        if (end - silence_start) / rate >= min_duration - 1e-9:
            intervals.append(SilenceInterval(silence_start / rate, end / rate))
    return tuple(intervals)


def detect_silences(tools, edit, threshold_db=-45.0, min_duration=0.5, cancel=None):
    if (type(threshold_db) not in (int, float) or not math.isfinite(threshold_db)
            or not -80 <= threshold_db <= 0):
        raise MediaError("El umbral de silencio debe estar entre -80 y 0 dB.")
    if (type(min_duration) not in (int, float) or not math.isfinite(min_duration)
            or not 0 < min_duration <= edit.duration):
        raise MediaError("La duración mínima del silencio debe ser mayor que cero y caber en el montaje.")
    with TemporaryDirectory(prefix="mvs-silencio-") as directory:
        target = Path(directory) / "mezcla.wav"
        try:
            extract_edit_voice(tools, edit, "mix", target, cancel, stereo=True)
        except MediaError as error:
            if "no contiene audio" in str(error):
                return ()
            raise
        return _scan_wav(target, float(threshold_db), float(min_duration), cancel)


def apply_silence_removals(edit, intervals, margin=0.0):
    """Retira los intervalos desde el final sobre un candidato completo."""
    edit.validate()
    if type(margin) not in (int, float) or not math.isfinite(margin) or margin < 0:
        raise MediaError("El margen de seguridad debe ser un número mayor o igual que cero.")
    ranges = []
    for interval in sorted(intervals, key=lambda item: item.start, reverse=True):
        start = max(0.0, interval.start + margin)
        end = min(edit.duration, interval.end - margin)
        if end - start >= 1 / edit.fps - 1e-9:
            ranges.append((start, end))
    if not ranges:
        raise MediaError("El margen supera los silencios seleccionados. Reduce el margen o elige otros tramos.")
    ranges.sort(key=lambda pair: pair[0], reverse=True)
    candidate = edit
    for start, end in ranges:
        candidate = remove_interval(candidate, start, end)
    return candidate
