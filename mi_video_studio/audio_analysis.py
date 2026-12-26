"""Medición de niveles, sonoridad y filtros de audio locales."""

import json
import math
import re
import subprocess
import sys
import wave
from array import array
from dataclasses import dataclass

from .media import Cancelled, MediaError, capture, error_message, kill_process, popen

MAX_NOISE_REDUCTION = 100
NORMALIZE_TARGET_LUFS = -16.0
NORMALIZE_MAX_PEAK = -1.5
SILENCE_LUFS = -70.0


def _finite(value):
    number = float(value)
    return number if math.isfinite(number) and number > -1e20 else None


def _db(value):
    return 20 * math.log10(value) if value > 0 else None


def filter_available(tools, name, cancel=None):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Comprobación de filtros cancelada.")
    filters = capture([tools.ffmpeg, "-hide_banner", "-filters"], cancel, timeout=15)
    return any(len(parts) > 1 and parts[1] == name for parts in map(str.split, filters.splitlines()))


def noise_filter(tools, intensity, cancel=None):
    if type(intensity) is not int or not 0 <= intensity <= MAX_NOISE_REDUCTION:
        raise MediaError("La reducción de ruido debe estar entre 0 y 100 %.")
    if not intensity:
        return ""
    if not filter_available(tools, "afftdn", cancel):
        return ""
    level = 1 + intensity * 0.23
    return f"afftdn=nr={level:.2f}:nf=-30:tn=1,"


@dataclass(frozen=True)
class Loudness:
    integrated: float | None = None
    true_peak: float | None = None
    range: float | None = None
    threshold: float | None = None
    offset: float | None = None

    def gain_db(self, target=NORMALIZE_TARGET_LUFS, max_peak=NORMALIZE_MAX_PEAK):
        if self.integrated is None or self.integrated <= SILENCE_LUFS:
            return 0.0
        gain = target - self.integrated
        if self.true_peak is not None:
            gain = min(gain, max_peak - self.true_peak)
        return max(-40.0, min(40.0, gain))


@dataclass(frozen=True)
class AudioAnalysis:
    peak: float
    peak_db: float | None
    rms_db: float | None
    clipped: int
    lufs: float | None = None
    true_peak: float | None = None

    @property
    def saturated(self):
        return self.clipped > 0 or (self.peak_db is not None and self.peak_db >= -0.1)


def _stderr(args, cancel, timeout=120):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Análisis de audio cancelado.")
    process = popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        failed = False
        while True:
            if cancel is not None and cancel.is_set():
                kill_process(process)
                process.communicate()
                raise Cancelled("Análisis de audio cancelado.")
            try:
                _, stderr = process.communicate(timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                if timeout <= 0:
                    kill_process(process)
                    process.communicate()
                    raise MediaError("El análisis de audio superó el tiempo máximo.")
                timeout -= 0.15
        if process.returncode:
            failed = True
    finally:
        kill_process(process)
    text = (stderr or b"").decode("utf-8", errors="replace") if not failed else error_message(stderr or b"")
    if failed:
        raise MediaError(f"No se pudo medir la sonoridad. {text}")
    return text


def measure_loudness(tools, source, cancel=None):
    if not filter_available(tools, "loudnorm", cancel):
        return Loudness()
    text = _stderr([tools.ffmpeg, "-hide_banner", "-nostats", "-v", "info", "-i", str(source),
                    "-af", f"loudnorm=I={NORMALIZE_TARGET_LUFS:g}:TP={NORMALIZE_MAX_PEAK:g}:LRA=11:print_format=json",
                    "-f", "null", "-"], cancel)
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", text, re.S)
    if not matches:
        return Loudness()
    try:
        data = json.loads(matches[-1])
        return Loudness(_finite(data["input_i"]), _finite(data["input_tp"]),
                        _finite(data["input_lra"]), _finite(data["input_thresh"]),
                        _finite(data.get("target_offset", "nan")))
    except (KeyError, TypeError, ValueError):
        return Loudness()


def analyze_wav(tools, path, cancel=None, *, loudness=True):
    peak = total = samples = clipped = 0
    try:
        with wave.open(str(path), "rb") as source:
            channels, width = source.getnchannels(), source.getsampwidth()
            if width != 2:
                raise MediaError("El medidor necesita un WAV PCM de 16 bits.")
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled("Análisis de audio cancelado.")
                data = source.readframes(65536)
                if not data:
                    break
                values = array("h")
                values.frombytes(data)
                if sys.byteorder != "little":
                    values.byteswap()
                for value in values:
                    magnitude = abs(value)
                    if magnitude > peak:
                        peak = magnitude
                    if magnitude >= 32767:
                        clipped += 1
                    total += value * value
                    samples += 1
    except (OSError, wave.Error) as error:
        raise MediaError(f"No se pudo analizar el WAV. {error}") from error
    linear_peak = peak / 32768.0
    rms = math.sqrt(total / samples) / 32768.0 if samples and total else 0.0
    levels = measure_loudness(tools, path, cancel) if loudness else Loudness()
    return AudioAnalysis(linear_peak, _db(linear_peak), _db(rms), clipped,
                         levels.integrated, levels.true_peak)
