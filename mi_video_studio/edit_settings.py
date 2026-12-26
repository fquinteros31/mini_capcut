"""Ajustes del lienzo y de salida compartidos por el editor y el render."""

from enum import Enum


ASPECTS = {"Original": None, "9:16": (9, 16), "16:9": (16, 9), "4:5": (4, 5),
           "1:1": (1, 1), "3:4": (3, 4)}
EXPORT_EDGES = (480, 720, 1080, 1440, 2160)
EXPORT_FRAME_RATES = (24, 25, 30, 50, 60)
PREVIEW_EDGE = 360
DEFAULT_CANVAS_BACKGROUND = "#000000"


class H264Encoder(str, Enum):
    CPU = "libx264"
    QUICK_SYNC = "h264_qsv"


EXPORT_ENCODERS = {H264Encoder.CPU: "CPU", H264Encoder.QUICK_SYNC: "Intel Quick Sync"}
