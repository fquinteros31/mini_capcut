"""Clips consecutivos y controles compartidos de una pista de audio."""

import math
from dataclasses import dataclass, replace

from .media import Media


@dataclass(frozen=True)
class AudioPart:
    media: Media
    start: float
    duration: float
    source_start: float = 0
    fade_in: float = 0
    fade_out: float = 0
    group_id: int = 0
    fade_in_phase: float | None = None
    fade_out_phase: float | None = None

    @property
    def end(self):
        return self.start + min(self.duration, self.media.duration - self.source_start)

    def fade_bounds(self, span):
        """Duraciones efectivas y fin de la rampa de salida en el reloj del clip."""
        fade_in = min(span, self.fade_in) if self.fade_in_phase is None else self.fade_in
        if self.fade_out_phase is None:
            return fade_in, min(span, self.fade_out), span
        return fade_in, self.fade_out, self.duration + self.fade_out_phase


@dataclass(frozen=True)
class AudioClip:
    # Los campos del primer clip conservan el formato y la API anteriores.
    media: Media
    start: float
    duration: float
    source_start: float = 0
    volume: int = 100
    fade_in: float = 0
    fade_out: float = 0
    name: str = ""
    muted: bool = False
    locked: bool = False
    following_clips: tuple[AudioPart, ...] = ()
    group_id: int = 0
    fade_in_phase: float | None = None
    fade_out_phase: float | None = None

    def __post_init__(self):
        if (not isinstance(self.name, str) or len(self.name) > 60 or any(char in self.name for char in "\r\n")
                or type(self.muted) is not bool or type(self.locked) is not bool):
            raise ValueError("Revisa el nombre y el estado de la pista de audio.")

    @property
    def clips(self):
        first = AudioPart(self.media, self.start, self.duration, self.source_start, self.fade_in, self.fade_out,
                          self.group_id, self.fade_in_phase, self.fade_out_phase)
        return first, *self.following_clips

    @property
    def end(self):
        return self.clips[0].end

    def with_clips(self, clips):
        first, *rest = clips
        return replace(self, media=first.media, start=first.start, duration=first.duration,
                       source_start=first.source_start, fade_in=first.fade_in, fade_out=first.fade_out,
                       following_clips=tuple(rest), group_id=first.group_id,
                       fade_in_phase=first.fade_in_phase, fade_out_phase=first.fade_out_phase)


def audio_items(tracks):
    return tuple((lane, index, clip) for lane, track in enumerate(tracks) for index, clip in enumerate(track.clips))


def audio_index(tracks, lane, clip):
    return sum(len(track.clips) for track in tracks[:lane]) + clip


def audio_track_name(track, lane):
    return track.name or f"Audio {lane + 1}"


def overlaps(clip, others):
    return any(max(clip.start, other.start) + 1e-8 < min(clip.end, other.end) for other in others)


def available_start(clips, duration, start, last_frame):
    """Busca el primer hueco desde el destino, sin empujar clips de la pista."""
    for clip in sorted(clips, key=lambda item: item.start):
        if clip.end <= start + 1e-8:
            continue
        if start + duration <= clip.start + 1e-8:
            break
        start = math.ceil((clip.end - 1e-8) * 1000) / 1000
    return start if start <= last_frame + 1e-8 else None
