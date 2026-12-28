"""Portapapeles interno del montaje. Los medios se comparten por referencia."""

from dataclasses import dataclass, replace
from math import isfinite

from .audio_tracks import audio_index, audio_items, audio_track_name, overlaps
from .groups import groups, inside_video_group
from .media import MediaError
from .overlay_geometry import overlay_span
from .sequence import clip_at
from .trim import shift_caption


@dataclass(frozen=True)
class BlockCopy:
    videos: tuple
    timed: tuple

    @property
    def count(self):
        return len(self.videos) + len(self.timed)


def copy_blocks(edit, selection):
    sources = {"video": edit.clips, "title": edit.titles, "subtitle": edit.cues,
               "overlay": edit.overlays, "audio": audio_items(edit.audio_tracks)}
    videos, timed = [], []
    selection = frozenset(selection)
    complete = {number for number, members in groups(edit).items() if members <= selection and len(members) > 1}
    for kind, index in sorted(selection):
        if kind not in sources or not 0 <= index < len(sources[kind]):
            raise MediaError("Selecciona un bloque para copiar.")
        item = sources[kind][index]
        if kind == "video":
            videos.append(item if item.group_id in complete else replace(item, group_id=0))
            continue
        lane = track = None
        if kind == "audio":
            lane, _, item = item
            track = edit.audio_tracks[lane]
        if item.group_id not in complete:
            item = replace(item, group_id=0)
        length = overlay_span(item, item.start + item.duration) if kind == "overlay" else item.end - item.start
        timed.append((kind, item, lane, track, length))
    if videos and timed:
        raise MediaError("Copia los clips de Video principal por separado de las otras pistas.")
    if not videos and not timed:
        raise MediaError("Selecciona un bloque para copiar.")
    return BlockCopy(tuple(videos), tuple(timed))


def paste_blocks(edit, copied, position, *, media_by_path=None):
    """Prepara el montaje completo y los índices nuevos antes de cambiar la interfaz."""
    if not isfinite(position) or not 0 <= position <= edit.duration:
        raise MediaError("Elige un punto dentro del montaje.")
    next_id = max(groups(edit), default=0) + 1
    replacements = {}

    def current(item):
        # La selección de flujo pertenece al proyecto y puede cambiar después de copiar.
        if media_by_path is None:
            return item
        media = media_by_path.get(item.media.path)
        if media is None:
            raise MediaError("Vuelve a importar el medio copiado antes de pegar.")
        return replace(item, media=media)

    def independent(item):
        if not item.group_id:
            return item
        number = replacements.setdefault(item.group_id, next_id + len(replacements))
        return replace(item, group_id=number)

    if copied.videos:
        index = clip_at(edit.clips, position, edit.fps)[0] + 1
        clips = edit.clips
        while inside_video_group(clips, index):
            index += 1
        videos = (independent(current(clip)) for clip in copied.videos)
        result = edit.with_clips((*clips[:index], *videos, *clips[index:]))
        result.validate()
        return result, tuple(("video", index + i) for i in range(len(copied.videos)))

    origin = min(item.start for _, item, *_ in copied.timed)
    duration = edit.duration
    tracks = list(edit.audio_tracks)
    additions = {}
    rows = {"title": list(edit.titles), "overlay": list(edit.overlays), "subtitle": list(edit.cues)}
    selected = []
    for kind, item, lane, source, length in copied.timed:
        start = position + (item.start - origin)
        if start >= duration or start + length > duration + 1e-8:
            raise MediaError("Elige un punto anterior para que los bloques quepan completos en el video.")
        if kind == "audio":
            if lane >= len(tracks) or (tracks[lane].name, tracks[lane].media) != (source.name, current(source).media):
                raise MediaError("Cambió la pista de audio de origen. Vuelve a copiar los bloques.")
            track = tracks[lane]
            name = audio_track_name(track, lane)
            if track.locked:
                raise MediaError(f"Desbloquea «{name}» para pegar.")
            part = replace(current(item), start=start)
            if overlaps(part, track.clips):
                raise MediaError(f"Hay audio en «{name}». Elige un espacio libre para pegar.")
            additions.setdefault(lane, []).append(independent(part))
            continue
        row = rows[kind]
        if kind == "subtitle":
            new = shift_caption(item, start)
            if overlaps(new, edit.cues):
                raise MediaError("Ya hay subtítulos en ese tramo. Elige un espacio libre para pegar.")
        elif kind == "title":
            new = replace(item, start=start, end=start + (item.end - item.start))
        else:
            new = replace(current(item), start=start)
        if kind != "subtitle":
            if any(replace(entry, group_id=new.group_id) == new for entry in row):
                raise MediaError("Ya hay una copia idéntica en ese punto. Mueve el cabezal para pegar.")
            selected.append((kind, len(row)))
        row.append(independent(new))
    cues = rows["subtitle"]
    if len(cues) > len(edit.cues):
        ordered = sorted(enumerate(cues), key=lambda pair: pair[1].start)
        selected.extend(("subtitle", i) for i, (old, _) in enumerate(ordered) if old >= len(edit.cues))
        cues = [cue for _, cue in ordered]
    for lane, parts in additions.items():
        tracks[lane] = tracks[lane].with_clips((*tracks[lane].clips, *parts))
    for lane, parts in additions.items():
        first = audio_index(tracks, lane, len(edit.audio_tracks[lane].clips))
        selected.extend(("audio", first + i) for i in range(len(parts)))
    result = replace(edit.with_overlays(rows["overlay"]).with_audio_tracks(tracks),
                     titles=tuple(rows["title"]), cues=tuple(cues))
    result.validate()
    return result, tuple(selected)
