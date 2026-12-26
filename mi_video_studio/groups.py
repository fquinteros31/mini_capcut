"""La pertenencia viaja con el bloque, incluso al cambiar su índice en la pista."""

from dataclasses import replace

from .audio_tracks import audio_items
from .media import MediaError


def rows(edit):
    return {"video": edit.clips, "overlay": edit.overlays, "title": edit.titles, "subtitle": edit.cues,
            "audio": tuple(part for _, _, part in audio_items(edit.audio_tracks))}


def groups(edit):
    result = {}
    for kind, items in rows(edit).items():
        for index, item in enumerate(items):
            number = item.group_id
            if type(number) is not int or number < 0:
                raise ValueError("Número de grupo inválido.")
            if number:
                result.setdefault(number, set()).add((kind, index))
    for members in result.values():
        if len({kind == "video" for kind, _ in members}) > 1:
            raise ValueError("Los clips principales deben agruparse por separado.")
    return {number: frozenset(members) for number, members in result.items()}


def _assign(edit, selection, number):
    def update(kind, items):
        return tuple(replace(item, group_id=number) if (kind, i) in selection else item
                     for i, item in enumerate(items))

    items = {kind: update(kind, row) for kind, row in rows(edit).items()}
    audio = iter(items["audio"])
    tracks = tuple(track.with_clips(next(audio) for _ in track.clips) for track in edit.audio_tracks)
    updated = edit.with_clips(items["video"]).with_overlays(items["overlay"]).with_audio_tracks(tracks)
    return replace(updated, titles=items["title"], cues=items["subtitle"])


def clean_groups(edit):
    remaining = {item for members in groups(edit).values() if len(members) == 1 for item in members}
    return _assign(edit, remaining, 0) if remaining else edit


def inside_video_group(clips, slot):
    return (0 < slot < len(clips) and clips[slot].group_id != 0
            and clips[slot - 1].group_id == clips[slot].group_id)


def set_group(edit, selection, *, remove=False):
    existing = groups(edit)
    if remove:
        if selection not in existing.values():
            raise MediaError("Selecciona un grupo completo para desagrupar.")
        return _assign(edit, selection, 0)
    items = rows(edit)
    if len(selection) < 2 or any(k not in items or not 0 <= i < len(items[k]) for k, i in selection):
        raise MediaError("Selecciona al menos dos bloques con Ctrl + clic.")
    videos = [i for k, i in selection if k == "video"]
    if videos and (len(videos) != len(selection) or max(videos) - min(videos) + 1 != len(videos)):
        raise MediaError("Agrupa los clips consecutivos de Video principal por separado.")
    if any(selection & members for members in existing.values()):
        raise MediaError("Desagrupa primero los bloques que pertenecen a otro grupo.")
    return _assign(edit, selection, max(existing, default=0) + 1)
