"""Recortes al cabezal y eliminación de bloques del montaje."""

from dataclasses import replace
from functools import partial
from math import isfinite

from .audio_tracks import AudioClip, audio_items, audio_track_name, overlaps
from .media import MediaError
from .overlay_geometry import cycle_phase, motion_state, overlay_span
from .sequence import montage


def _video_part(span, start, end, fps):
    clip = span.clip
    first = clip.start if start == span.start else clip.source_time((start - span.start) / fps)
    last = clip.end if end == span.start + span.frames else clip.source_time((end - span.start) / fps)
    source_frame = clip.speed / fps
    first = min(first, clip.end - source_frame)
    last = min(clip.end, max(last, first + source_frame))
    return replace(clip, start=first, end=last)


def shift_caption(cue, position):
    words = tuple(replace(word, start=position + (word.start - cue.start), end=position + (word.end - cue.start))
                  for word in cue.words)
    return replace(cue, start=position, end=position + (cue.end - cue.start), words=words)


def move_blocks(edit, selection, delta):
    """Desplaza una selección de bloques con tiempos propios en una sola operación."""
    def shift(track, index, item):
        if (track, index) not in selection:
            return item
        position = item.start + delta
        if position < -1e-8:
            raise MediaError("Los bloques deben empezar dentro del montaje.")
        position = max(0.0, position)
        if track == "subtitle":
            return shift_caption(item, position)
        if track == "title":
            return replace(item, start=position, end=position + (item.end - item.start))
        return replace(item, start=position)

    first = 0
    tracks = []
    for lane, track in enumerate(edit.audio_tracks):
        clips = track.clips
        moving = tuple(("audio", index) in selection for index in range(first, first + len(clips)))
        if any(moving):
            if track.locked:
                raise MediaError(f"Desbloquea «{audio_track_name(track, lane)}» para mover estos bloques.")
            updated = tuple(shift("audio", index, clip) for index, clip in enumerate(clips, first))
            stationary = tuple(clip for clip, moves in zip(clips, moving) if not moves)
            if any(overlaps(clip, stationary) for clip, moves in zip(updated, moving) if moves):
                raise MediaError("Hay un clip de audio en el destino. Suelta el grupo en un espacio libre.")
            track = track.with_clips(updated)
        tracks.append(track)
        first += len(clips)
    layers = tuple(shift("overlay", index, layer) for index, layer in enumerate(edit.overlays))
    cues = tuple(shift("subtitle", index, cue) for index, cue in enumerate(edit.cues))
    titles = tuple(shift("title", index, title) for index, title in enumerate(edit.titles))
    return replace(edit.with_overlays(layers).with_audio_tracks(tracks), cues=cues, titles=titles)


def remove_blocks(edit, selection):
    """Quita la selección con los índices del montaje anterior a la operación."""
    items = {
        "video": edit.clips, "overlay": edit.overlays, "audio": audio_items(edit.audio_tracks),
        "subtitle": edit.cues, "title": edit.titles,
    }
    removed = {kind: set() for kind in items}
    for kind, index in selection:
        if kind not in items or not 0 <= index < len(items[kind]):
            raise MediaError("Vuelve a seleccionar los bloques en la línea de tiempo.")
        removed[kind].add(index)
    if len(removed["video"]) == len(items["video"]):
        raise MediaError("Conserva al menos un clip en Video principal.")

    audio_by_lane = {}
    for index in sorted(removed["audio"]):
        lane, part, _ = items["audio"][index]
        track = edit.audio_tracks[lane]
        if track.locked:
            raise MediaError(f"Desbloquea «{audio_track_name(track, lane)}» para quitar estos bloques.")
        audio_by_lane.setdefault(lane, set()).add(part)

    def retained(kind):
        return tuple(item for index, item in enumerate(items[kind]) if index not in removed[kind])

    tracks = []
    for lane, track in enumerate(edit.audio_tracks):
        if lane not in audio_by_lane:
            tracks.append(track)
            continue
        clips = tuple(clip for part, clip in enumerate(track.clips) if part not in audio_by_lane[lane])
        if clips:
            tracks.append(track.with_clips(clips))
    updated = edit.with_clips(retained("video")).with_overlays(retained("overlay")).with_audio_tracks(tracks)
    return replace(updated, cues=retained("subtitle"), titles=retained("title"))


def separate_audio(edit, index):
    """Crea una pista de audio en la posición del clip y silencia su fuente."""
    edit.validate()
    if type(index) is not int or not 0 <= index < len(edit.clips):
        raise MediaError("Selecciona un clip del video principal.")
    clip = edit.clips[index]
    if clip.media.still or not clip.media.has_audio:
        raise MediaError("El clip seleccionado no tiene audio para separar.")
    if clip.speed != 1:
        raise MediaError("La separación de audio solo está disponible en clips a velocidad 1×.")
    spans = montage(edit.clips, edit.fps)
    span = spans[index]
    if (index and spans[index - 1].overlap) or span.overlap:
        raise MediaError("El clip participa en una transición. Separa el audio solo en cortes simples.")
    position = span.start / edit.fps
    duration = min(clip.duration, clip.media.duration - clip.start)
    if duration <= 0:
        raise MediaError("El clip no tiene un tramo de audio que se pueda separar.")
    name = f"{clip.media.path.stem[:52]} · audio"
    track = AudioClip(clip.media, position, duration, source_start=clip.start, volume=clip.volume, name=name)
    clips = (*edit.clips[:index], replace(clip, volume=0), *edit.clips[index + 1:])
    updated = edit.with_clips(clips).with_audio_tracks((*edit.audio_tracks, track))
    updated.validate()
    return updated, len(edit.audio_tracks)


def _slice_overlay(layer, start, end, origin, *, fps):
    old_start = layer.start
    offset = 0 if layer.media.still else start - old_start
    if layer.animation is not None:
        first = motion_state(layer, start - old_start)
        last = motion_state(layer, end - old_start)
        layer = replace(layer, x=round(first.x), y=round(first.y), scale=round(first.scale), opacity=round(first.opacity),
                        animation=replace(layer.animation, x=round(last.x), y=round(last.y),
                                          scale=round(last.scale), opacity=round(last.opacity)))
    if layer.loop is not None:
        phase = cycle_phase(layer.loop, fps, offset)
        return replace(layer, start=start - origin, duration=end - start, loop=replace(layer.loop, offset=phase))
    return replace(layer, start=start - origin, duration=end - start, source_start=layer.source_start + offset)


def _slice_audio(sound, start, end, origin, *, length):
    if start == sound.start and end == sound.end:
        return replace(sound, start=start - origin)
    offset = start - sound.start
    audible_end = min(sound.end, length) if length > sound.start else sound.end
    fade_in, fade_out, fade_end = sound.fade_bounds(audible_end - sound.start)
    left = (sound.fade_in_phase or 0) + offset
    right = fade_end - (end - sound.start)
    keep_in, keep_out = fade_in > 0 and left < fade_in, fade_out > 0 and right < fade_out
    return replace(sound, start=start - origin, duration=end - start, source_start=sound.source_start + offset,
                   fade_in=fade_in if keep_in else 0, fade_out=fade_out if keep_out else 0,
                   fade_in_phase=left if keep_in else None, fade_out_phase=right if keep_out else None)


def _slice_cue(cue, start, end, origin):
    words = tuple(replace(word, start=max(start, word.start) - origin, end=min(end, word.end) - origin)
                  for word in cue.words if max(start, word.start) < min(end, word.end))
    if cue.words and not words:
        return None
    text = cue.text if len(words) == len(cue.words) else " ".join(word.text.strip() for word in words)
    return replace(cue, start=start - origin, end=end - origin, words=words, text=text)


def _slice_title(title, start, end, origin):
    return replace(title, start=start - origin, end=end - origin)


def _slice_items(items, bounds, slice_item, first, last, origin):
    sliced = []
    for item in items:
        start, end = bounds(item)
        start, end = max(first, start), min(last, end)
        if start < end:
            result = slice_item(item, start, end, origin)
            if result is not None:
                sliced.append(result)
    return tuple(sliced)


def _remove_interval_items(items, bounds, slice_item, shift, first, last, *, continuous=None):
    offset = last - first
    retained = []
    for item in items:
        start, end = bounds(item)
        if end <= first:
            retained.append(item)
        elif start >= last:
            retained.append(shift(item, start - offset))
        elif start < first and end > last and continuous is not None and continuous(item):
            retained.append(slice_item(item, start, end - offset, 0))
        else:
            if start < first:
                retained.append(slice_item(item, start, first, 0))
            if end > last:
                retained.append(slice_item(item, last, end, offset))
    return tuple(item for item in retained if item is not None)


def _video_after_interval(edit, spans, first, last, total):
    # Una transición conservada debe poder reproducirse completa con los dos clips que quedan.
    for span in spans:
        end = span.start + span.frames
        if any(end - span.overlap < point < end for point in (first, last)):
            raise MediaError("Un límite cae dentro de una transición. Muévelo fuera de la transición.")

    windows = ((0, first, 0), (last, total, last - first))
    clips, expected = [], []
    for start, end, offset in windows:
        if start == end:
            continue
        pieces = [(span, max(start, span.start), min(end, span.start + span.frames)) for span in spans
                  if span.start < end and start < span.start + span.frames]
        for index, (span, begin, finish) in enumerate(pieces):
            clip = _video_part(span, begin, finish, edit.fps)
            following = pieces[index + 1][1] if index + 1 < len(pieces) else finish
            overlap = max(0, finish - following)
            clips.append(replace(clip, transition=clip.transition if overlap else None))
            expected.append((begin - offset, finish - begin, overlap))

    actual = [(span.start, span.frames, span.overlap) for span in montage(clips, edit.fps)]
    if actual != expected:
        raise MediaError("El corte cambiaría la duración de un clip o una transición cercana. "
                         "Ajusta los límites del tramo para conservar la sincronía.")
    return edit.with_clips(clips)


def remove_interval(edit, start, end):
    """Quita un intervalo en todas las pistas y desplaza el contenido posterior."""
    edit.validate()
    if not isfinite(start) or not isfinite(end):
        raise MediaError("Ingresa un inicio y un fin válidos.")
    spans = montage(edit.clips, edit.fps)
    total = spans[-1].start + spans[-1].frames
    first, last = round(start * edit.fps), round(end * edit.fps)
    if not 0 <= first < last <= total:
        raise MediaError("Elige un tramo dentro del montaje de al menos un fotograma.")
    if first == 0 and last == total:
        raise MediaError("Deja al menos un fotograma en Video principal.")
    updated = _video_after_interval(edit, spans, first, last, total)
    begin, finish = first / edit.fps, last / edit.fps

    def shift(item, start):
        return replace(item, start=start)

    def layer_bounds(layer):
        return layer.start, layer.start + overlay_span(layer, layer.start + layer.duration)

    layers = _remove_interval_items(edit.overlays, layer_bounds, partial(_slice_overlay, fps=edit.fps), shift, begin, finish,
                                   continuous=lambda layer: layer.media.still)
    slice_audio = partial(_slice_audio, length=edit.duration)
    tracks = []
    for lane, track in enumerate(edit.audio_tracks):
        clips = _remove_interval_items(track.clips, lambda clip: (clip.start, clip.end),
                                       slice_audio, shift, begin, finish)
        if track.locked and clips != track.clips:
            raise MediaError(f"Desbloquea «{audio_track_name(track, lane)}» para quitar el tramo.")
        if clips:
            tracks.append(track.with_clips(clips))
    cues = _remove_interval_items(edit.cues, lambda cue: (cue.start, cue.end),
                                  _slice_cue, shift_caption, begin, finish, continuous=lambda cue: not cue.words)

    def shift_title(title, position):
        return replace(title, start=position, end=position + (title.end - title.start))

    titles = _remove_interval_items(edit.titles, lambda title: (title.start, title.end),
                                    _slice_title, shift_title, begin, finish, continuous=lambda _: True)
    updated = replace(updated.with_overlays(layers).with_audio_tracks(tracks), cues=cues, titles=titles)
    updated.validate()
    return updated


def _cut_project(edit, spans, head, from_left):
    total = spans[-1].start + spans[-1].frames
    first, last = (head, total) if from_left else (0, head)
    if not 0 <= first < last <= total or (first == 0 and last == total):
        raise MediaError("Coloca el cabezal dentro del montaje para recortar todas las pistas.")
    if from_left:
        index = max(i for i, span in enumerate(spans) if span.start <= head)
        selected = spans[index:]
    else:
        # El lado izquierdo conserva el clip saliente si el cabezal cae en su transición.
        index = next((i for i, span in enumerate(spans) if span.start < head < span.start + span.frames),
                     max(i for i, span in enumerate(spans) if span.start < head))
        selected = spans[:index + 1]
    clips = tuple(_video_part(span, max(first, span.start), min(last, span.start + span.frames), edit.fps)
                  for span in selected)
    if not from_left:
        clips = (*clips[:-1], replace(clips[-1], transition=None))
    updated = edit.with_clips(clips)
    if abs(round(updated.duration * edit.fps) - (last - first)) > 1:
        raise MediaError("El corte cambia la duración de una transición cercana. "
                         "Acorta esa transición o mueve el cabezal para conservar la sincronía.")
    start, end = first / edit.fps, last / edit.fps
    layers = _slice_items(edit.overlays, lambda layer: (layer.start, layer.start + overlay_span(layer, edit.duration)),
                          partial(_slice_overlay, fps=edit.fps), start, end, start)
    slice_audio = partial(_slice_audio, length=edit.duration)
    sounds = []
    for lane, track in enumerate(edit.audio_tracks):
        clips = _slice_items(track.clips, lambda sound: (sound.start, sound.end),
                             slice_audio, start, end, start)
        if track.locked and clips != track.clips:
            raise MediaError(f"Desbloquea «{audio_track_name(track, lane)}» para recortar todo el montaje.")
        if clips:
            sounds.append(track.with_clips(clips))
    cues = _slice_items(edit.cues, lambda cue: (cue.start, cue.end), _slice_cue, start, end, start)
    titles = _slice_items(edit.titles, lambda title: (title.start, title.end), _slice_title, start, end, start)
    return replace(updated.with_overlays(layers).with_audio_tracks(sounds), cues=cues, titles=titles)


def _keep_side(start, end, head, from_left):
    if not start < head < end:
        raise MediaError("Coloca el cabezal dentro del bloque seleccionado.")
    return (head, end) if from_left else (start, head)


def cut_at_head(edit, position, *, from_left, selection=None):
    """Con selección None, corta el montaje completo y alinea todas las pistas."""
    spans = montage(edit.clips, edit.fps)
    head = round(position * edit.fps)
    if selection is None:
        return _cut_project(edit, spans, head, from_left)
    kind, index = selection
    if kind == "video" and 0 <= index < len(spans):
        span = spans[index]
        first, last = _keep_side(span.start, span.start + span.frames, head, from_left)
        clips = (*edit.clips[:index], _video_part(span, first, last, edit.fps), *edit.clips[index + 1:])
        return edit.with_clips(clips)

    if kind == "audio":
        tracks = edit.audio_tracks
        items = audio_items(tracks)
        if not 0 <= index < len(items):
            raise MediaError("Selecciona un clip de audio en la línea de tiempo.")
        lane, local, clip = items[index]
        track = tracks[lane]
        if track.locked:
            raise MediaError(f"Desbloquea «{audio_track_name(track, lane)}» para recortar.")
        first, last = _keep_side(clip.start, clip.end, head / edit.fps, from_left)
        clips = (*track.clips[:local], _slice_audio(clip, first, last, 0, length=edit.duration), *track.clips[local + 1:])
        return edit.with_audio_tracks((*tracks[:lane], track.with_clips(clips), *tracks[lane + 1:]))

    items, bounds, slice_item = {
        "overlay": (edit.overlays, lambda layer: (layer.start, layer.start + overlay_span(layer, edit.duration)),
                    partial(_slice_overlay, fps=edit.fps)),
        "subtitle": (edit.cues, lambda cue: (cue.start, cue.end), _slice_cue),
        "title": (edit.titles, lambda title: (title.start, title.end), _slice_title),
    }.get(kind, ((), None, None))
    if not 0 <= index < len(items):
        raise MediaError("Selecciona un bloque en la línea de tiempo.")
    item = items[index]
    first, last = _keep_side(*bounds(item), head / edit.fps, from_left)
    piece = slice_item(item, first, last, 0)
    updated = (*items[:index], *((piece,) if piece is not None else ()), *items[index + 1:])
    if kind == "overlay":
        return edit.with_overlays(updated)
    return replace(edit, **{"cues" if kind == "subtitle" else "titles": updated})


def split_audio_at(edit, index, position):
    tracks = edit.audio_tracks
    items = audio_items(tracks)
    if not 0 <= index < len(items):
        raise MediaError("Selecciona un clip de audio para dividirlo.")
    lane, part, clip = items[index]
    track = tracks[lane]
    if track.locked:
        raise MediaError(f"Desbloquea «{audio_track_name(track, lane)}» para dividir el clip.")
    at = round(position, 3)
    if not clip.start + 0.001 <= at <= min(clip.end, edit.duration) - 0.001:
        raise MediaError("Coloca el cabezal dentro del clip de audio.")
    clips = (*track.clips[:part], _slice_audio(clip, clip.start, at, 0, length=edit.duration),
             _slice_audio(clip, at, clip.end, 0, length=edit.duration), *track.clips[part + 1:])
    return edit.with_audio_tracks((*tracks[:lane], track.with_clips(clips), *tracks[lane + 1:]))
