"""Ajustes del lienzo y de salida compartidos por el editor y el render."""

import math
from dataclasses import dataclass
from enum import Enum


ASPECTS = {"Original": None, "9:16": (9, 16), "16:9": (16, 9), "4:5": (4, 5),
           "1:1": (1, 1), "3:4": (3, 4)}
EXPORT_EDGES = (480, 720, 1080, 1440, 2160)
EXPORT_FRAME_RATES = (24, 25, 30, 50, 60)
PREVIEW_EDGE = 360
DEFAULT_CANVAS_BACKGROUND = "#000000"
MIN_CUSTOM_DIMENSION = 2
MAX_CUSTOM_DIMENSION = 8192
MAX_VIDEO_DIMENSION = 8192
EXPORT_AUDIO_KBPS = 160
EXPORT_CONTAINER_MARGIN = 0.03
RATE_CONTROLS = {
    "default": "Por defecto (calidad variable)",
    "quality": "Calidad constante",
    "bitrate": "Bitrate objetivo",
}


def valid_custom_size(width, height):
    return (type(width) is int and type(height) is int
            and MIN_CUSTOM_DIMENSION <= width <= MAX_CUSTOM_DIMENSION
            and MIN_CUSTOM_DIMENSION <= height <= MAX_CUSTOM_DIMENSION
            and width % 2 == 0 and height % 2 == 0)


@dataclass(frozen=True)
class ExportOptions:
    mode: str = "default"
    crf: int = 20
    qsv_quality: int = 23
    bitrate_kbps: int = 0

    def __post_init__(self):
        if not isinstance(self.mode, str) or self.mode not in RATE_CONTROLS:
            raise ValueError("Selecciona un modo de calidad de exportación válido.")
        if type(self.crf) is not int or not 0 <= self.crf <= 51:
            raise ValueError("La calidad CRF para CPU debe estar entre 0 y 51.")
        if type(self.qsv_quality) is not int or not 1 <= self.qsv_quality <= 51:
            raise ValueError("La calidad de Quick Sync debe estar entre 1 y 51.")
        if self.mode == "bitrate":
            if type(self.bitrate_kbps) is not int or not 100 <= self.bitrate_kbps <= 200_000:
                raise ValueError("El bitrate objetivo debe estar entre 100 y 200000 kbps.")
        elif self.bitrate_kbps != 0:
            raise ValueError("El bitrate objetivo solo se usa en su modo de exportación.")


def estimate_export_bytes(duration, video_kbps, audio_kbps=0):
    if (type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0
            or type(video_kbps) not in (int, float) or not math.isfinite(video_kbps) or video_kbps < 0
            or type(audio_kbps) not in (int, float) or not math.isfinite(audio_kbps) or audio_kbps < 0):
        raise ValueError("Los datos de estimación de tamaño no son válidos.")
    return int(math.ceil(duration * (video_kbps + audio_kbps) * 1000 / 8 * (1 + EXPORT_CONTAINER_MARGIN)))


class H264Encoder(str, Enum):
    CPU = "libx264"
    QUICK_SYNC = "h264_qsv"


EXPORT_ENCODERS = {H264Encoder.CPU: "CPU", H264Encoder.QUICK_SYNC: "Intel Quick Sync"}


@dataclass(frozen=True)
class ExportProfile:
    aspect: str
    edge: int
    fps: int
    encoder: str | None = None
    custom_width: int = 0
    custom_height: int = 0

    def __post_init__(self):
        custom = (self.custom_width, self.custom_height)
        if not (isinstance(self.aspect, str) and self.aspect in ASPECTS
                and type(self.edge) is int and self.edge in (0, *EXPORT_EDGES)
                and type(self.fps) is int and self.fps in EXPORT_FRAME_RATES
                and (self.encoder is None or self.encoder in tuple(H264Encoder))
                and (custom == (0, 0) or valid_custom_size(*custom))):
            raise ValueError("El perfil contiene ajustes de exportación inválidos.")
