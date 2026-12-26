"""Clips y posiciones de la pista de video principal."""

import math
from dataclasses import dataclass, replace

from .media import Media, MediaError

TRANSITIONS = {"fade": "Disolver", "fadeblack": "Fundido a negro", "wipeleft": "Barrido a la izquierda",
               "wiperight": "Barrido a la derecha"}


@dataclass(frozen=True)
class ClipLook:
    brightness: int = 0
    contrast: int = 100
    saturation: int = 100

    def __post_init__(self):
        limits = ((self.brightness, -50, 50), (self.contrast, 25, 200), (self.saturation, 0, 200))
        if not all(type(value) is int and lower <= value <= upper for value, lower, upper in limits):
            raise ValueError("Los ajustes de imagen del clip están fuera de rango.")


@dataclass(frozen=True)
class Transition:
    kind: str
    seconds: float

    def __post_init__(self):
        if self.kind not in TRANSITIONS or not (math.isfinite(self.seconds) and 0.05 <= self.seconds <= 3):
            raise ValueError("La transición debe durar entre 0,05 y 3 segundos.")


@dataclass(frozen=True)
class VideoClip:
    media: Media
    start: float
    end: float
    volume: int = 100
    look: ClipLook = ClipLook()
    transition: Transition | None = None
    group_id: int = 0

    @classmethod
    def from_media(cls, media):
        return cls(media, 0, 5 if media.still else media.duration)

    @property
    def duration(self):
        return max(0.0, self.end - self.start)


def replace_video_clip(clips, index, media, fps, *, keep_duration):
    if not 0 <= index < len(clips) or not media.has_video:
        raise MediaError("Selecciona un clip y un video o una imagen para reemplazarlo.")
    previous = clips[index]
    end = previous.duration if media.still or keep_duration else media.duration
    if not media.still and end > media.duration:
        raise MediaError("El video nuevo es más corto que la duración del clip que quieres conservar.")
    if end < 1 / fps - 1e-9:
        raise MediaError("El video nuevo debe durar al menos un fotograma del montaje.")
    clip = replace(previous, media=media, start=0, end=end)
    return (*clips[:index], clip, *clips[index + 1:])


def clip_positions(clips):
    position = 0.0
    for clip in clips:
        yield position, clip
        position += clip.duration


@dataclass(frozen=True)
class ClipSpan:
    clip: VideoClip
    start: int
    frames: int
    overlap: int


def montage(clips, fps):
    frames = [round((start + clip.duration) * fps) - round(start * fps) for start, clip in clip_positions(clips)]
    spans = []
    position = 0
    for index, (clip, count) in enumerate(zip(clips, frames)):
        overlap = 0
        if clip.transition is not None and index + 1 < len(frames):
            overlap = min(round(clip.transition.seconds * fps), count // 2, frames[index + 1] // 2)
        spans.append(ClipSpan(clip, position, count, overlap))
        position += count - overlap
    return tuple(spans)


@dataclass(frozen=True)
class VideoReplacement:
    full: tuple[VideoClip, ...]
    same_duration: tuple[VideoClip, ...] | None
    before_end: float
    after_end: float
    adjusts_transition: bool


def prepare_video_replacement(clips, index, media, fps):
    full = replace_video_clip(clips, index, media, fps, keep_duration=False)
    old_duration, new_duration = clips[index].duration, full[index].duration
    before = montage(clips, fps)
    before_end = (before[-1].start + before[-1].frames) / fps
    if old_duration == new_duration:
        return VideoReplacement(full, full, before_end, before_end, False)
    same_duration = (replace_video_clip(clips, index, media, fps, keep_duration=True)
                     if old_duration < new_duration else None)
    after = montage(full, fps)
    after_end = (after[-1].start + after[-1].frames) / fps
    adjusts_transition = any(a.overlap != b.overlap for a, b in zip(before, after))
    return VideoReplacement(full, same_duration, before_end, after_end, adjusts_transition)


def clip_at(clips, position, fps=None):
    """Devuelve el clip y su inicio. Dentro de una transición selecciona el clip entrante."""
    if fps is not None and clips:
        spans = montage(clips, fps)
        index = next((i for i in range(len(spans) - 1, -1, -1) if position >= spans[i].start / fps), 0)
        return index, spans[index].start / fps
    for index, (start, clip) in enumerate(clip_positions(clips)):
        if position < start + clip.duration or index == len(clips) - 1:
            return index, start
    raise MediaError("Añade un clip a la pista de video.")


def reorder_group(clips, first, last, slot):
    """Inserta los clips de [first, last) antes de un límite de la secuencia original."""
    group = clips[first:last]
    others = clips[:first] + clips[last:]
    index = slot if slot <= first else slot - len(group)
    return others[:index] + group + others[index:], index


def split_clips(clips, index, offset, fps):
    clip = clips[index]
    spans = montage(clips, fps)
    span = spans[index]
    frame = 1 / fps
    left = round(offset * fps) if math.isfinite(offset) else 0
    right = span.frames - left
    if left < 1 or right < 1 or clip.duration < 2 * frame - 1e-9:
        raise MediaError("Coloca el cabezal dentro del clip y deja al menos un fotograma a cada lado.")

    incoming_overlap = spans[index - 1].overlap if index else 0
    if incoming_overlap > left // 2 or span.overlap > right // 2:
        raise MediaError("El corte acortaría una transición. Divide más hacia el centro del clip "
                         "o acorta la transición primero.")

    # montage redondea límites acumulados antes de descontar las transiciones.
    origin = next(position for i, (position, _) in enumerate(clip_positions(clips)) if i == index)
    boundary = round(origin * fps) + left
    lower = clip.start + max(frame, (boundary - 0.5) / fps - origin, (left - 0.5) / fps)
    upper = clip.start + min(clip.duration - frame, (boundary + 0.5) / fps - origin, (left + 0.5) / fps)
    if lower > upper + 1e-9:
        raise MediaError("El medio no permite un corte en ese fotograma. Prueba con un fotograma contiguo.")

    source_time = max(lower, min(upper, clip.start + left / fps))
    # Un límite de medio fotograma puede caer justo en un empate de redondeo.
    epsilon = 4 * max(math.ulp(source_time), math.ulp(origin), 1e-12)
    expected = [(part.frames, part.overlap) for part in spans]
    expected[index:index + 1] = [(left, 0), (right, span.overlap)]
    for cut in (source_time, source_time - epsilon, source_time + epsilon):
        if not (clip.start + frame - 1e-9 <= cut <= clip.end - frame + 1e-9
                and round((cut - clip.start) * fps) == left):
            continue
        updated = (*clips[:index], replace(clip, end=cut, transition=None),
                   replace(clip, start=cut), *clips[index + 1:])
        if [(part.frames, part.overlap) for part in montage(updated, fps)] == expected:
            return updated
    raise MediaError("El corte cambiaría el reparto de fotogramas. Prueba con un fotograma contiguo.")
