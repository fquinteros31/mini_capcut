"""Geometría común de superposiciones para el monitor y FFmpeg."""

import math
from dataclasses import dataclass, replace

MAX_TIMELINE_TIME = 86400


@dataclass(frozen=True)
class OverlayLoop:
    seconds: float
    offset: float = 0

    def __post_init__(self):
        if (type(self.seconds) not in (int, float) or not 0 < self.seconds <= MAX_TIMELINE_TIME
                or type(self.offset) not in (int, float) or not 0 <= self.offset <= MAX_TIMELINE_TIME):
            raise ValueError("Revisa la duración y la fase del ciclo de la capa.")


@dataclass(frozen=True)
class OverlayAnimation:
    x: int
    y: int
    scale: int
    opacity: int

    def __post_init__(self):
        limits = ((self.x, 0, 100), (self.y, 0, 100), (self.scale, 5, 100), (self.opacity, 0, 100))
        if not all(type(value) is int and low <= value <= high for value, low, high in limits):
            raise ValueError("Revisa el segundo punto de la animación de la capa.")


@dataclass(frozen=True)
class OverlayState:
    x: float
    y: float
    scale: float
    opacity: float


def motion_state(layer, elapsed):
    """Valores interpolados linealmente entre el inicio de la capa y su segundo punto."""
    if layer.animation is None:
        return OverlayState(float(layer.x), float(layer.y), float(layer.scale), float(layer.opacity))
    progress = min(1.0, max(0.0, elapsed / layer.duration)) if layer.duration > 0 else 1.0
    target = layer.animation
    def interpolate(start, end):
        return start + (end - start) * progress
    return OverlayState(interpolate(layer.x, target.x), interpolate(layer.y, target.y),
                        interpolate(layer.scale, target.scale), interpolate(layer.opacity, target.opacity))


def cycle_frames(loop, fps):
    return max(1, math.floor(loop.seconds * fps + 1e-7))


def cycle_phase(loop, fps, elapsed):
    period = cycle_frames(loop, fps) / fps
    phase = (loop.offset + elapsed) % period
    return 0 if phase < 1e-9 or period - phase < 1e-9 else phase


def cycle_frame_offset(loop, fps, elapsed):
    return math.floor((elapsed + loop.offset) * fps + 1e-7) % cycle_frames(loop, fps)


def overlay_span(layer, length):
    available = (layer.duration if layer.media.still or layer.loop is not None
                 else min(layer.duration, layer.media.duration - layer.source_start))
    return max(0., min(available, length - layer.start))


def overlay_at(layer, position, length, fps):
    """Coloca la capa en el cabezal y la desplaza si se añadió en el último cuadro."""
    last_frame = length - 1 / fps
    start = round(max(0, min(position, last_frame)), 3)
    if start >= round(last_frame, 3):
        available = overlay_span(layer, layer.start + layer.duration)
        start = max(0, math.floor((length - available) * fps + 1e-7)) / fps
    return replace(layer, start=start)


def overlay_box(layer, dimensions, *, elapsed=None):
    width, height = dimensions
    if elapsed is not None and layer.animation is not None:
        state = motion_state(layer, elapsed)
        scale, x_percent, y_percent = state.scale, state.x, state.y
    else:
        scale, x_percent, y_percent = layer.scale, layer.x, layer.y
    bound_w, bound_h = (max(2, 2 * round(side * scale / 200)) for side in dimensions)
    ratio = min(bound_w / layer.media.width, bound_h / layer.media.height)
    w = min(bound_w, max(2, 2 * round(layer.media.width * ratio / 2)))
    h = min(bound_h, max(2, 2 * round(layer.media.height * ratio / 2)))
    x = 2 * round((width - w) * x_percent / 200)
    y = 2 * round((height - h) * y_percent / 200)
    return x, y, w, h


def place_overlay(layer, dimensions, left, top, *, scale=None):
    if scale is not None:
        layer = replace(layer, scale=max(5, min(100, round(scale))))
    _, _, w, h = overlay_box(layer, dimensions)
    width, height = dimensions
    x = max(0, min(100, round(left * 100 / (width - w)))) if width != w else layer.x
    y = max(0, min(100, round(top * 100 / (height - h)))) if height != h else layer.y
    return replace(layer, x=x, y=y)
