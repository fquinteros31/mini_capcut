"""Obtiene un número acotado de picos de audio mediante el FFmpeg del editor."""

import math
from dataclasses import dataclass

from .media import capture


@dataclass(frozen=True)
class Waveform:
    period: float
    peaks: tuple[float, ...]


def read_waveform(tools, media, cancel):
    rate = 8000
    window = max(160, math.ceil(media.duration * rate / 3200))
    key = "lavfi.astats.Overall.Peak_level"
    graph = (f"aresample={rate},asetnsamples=n={window}:p=0,"
             f"astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,"
             f"ametadata=mode=print:key={key}:file=-")
    report = capture([tools.ffmpeg, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe",
                      "-i", media.path, "-map", f"0:a:{media.audio_index}", "-af", graph, "-t", str(media.duration),
                      "-f", "null", "-"], cancel, timeout=90)
    peaks = tuple(min(1.0, 10 ** (float(line[len(key) + 1:]) / 20))
                  for line in report.splitlines() if line.startswith(key + "="))
    return Waveform(window / rate, peaks)
