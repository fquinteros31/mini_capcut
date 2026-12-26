"""Fotogramas sincronizados para revisar el recorte antes de publicarlo."""

import math
from dataclasses import dataclass

from .media import MediaError, capture
from .overlay_geometry import overlay_span
from .render import frame_time, render_frame


@dataclass(frozen=True)
class MatteFrames:
    original: bytes
    matte: bytes
    destination: bytes | None


def _frame(tools, media, seconds, cancel):
    last = max(0, media.duration - 1 / max(1, media.fps or 30))
    seek = min(max(0, seconds), last)
    data = capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe",
                    *media.alpha_decoder(), "-ss", f"{seek:.6f}", "-i", media.path, "-map", f"0:{media.video_index}",
                    "-vf", "scale=640:480:force_original_aspect_ratio=decrease,setsar=1", "-frames:v", "1",
                    "-pix_fmt", "rgba", "-c:v", "png", "-threads", "1", "-f", "image2pipe", "-"], cancel, binary=True)
    if not data:
        raise MediaError(f"No se pudo leer el fotograma de {media.path.name}.")
    return data


def comparison_frames(tools, original, matte, seconds, cancel, *, composition=None, original_start=0):
    if not matte.alpha:
        raise MediaError("El recorte necesita un canal alfa para la comparación.")
    original_frame = _frame(tools, original, original_start + seconds, cancel)
    matte_frame = _frame(tools, matte, seconds, cancel)
    destination = None
    if composition is not None:
        edit, layer = composition
        first = math.ceil(layer.start * edit.fps - 1e-7) / edit.fps
        end = layer.start + overlay_span(layer, edit.duration)
        if layer.start + seconds < end:
            time = max(first, frame_time(edit, layer.start + seconds))
            if time < end:
                destination = render_frame(tools, edit.with_overlays((*edit.overlays, layer)), time, cancel)
    return MatteFrames(original_frame, matte_frame, destination)
