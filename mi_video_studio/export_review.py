"""Comprobaciones locales previas al MP4. No modifican la edición."""

from dataclasses import dataclass, replace

from .audio_tracks import audio_track_name
from .media import Cancelled, Media, MediaError, capture
from .overlay_geometry import cycle_frames, overlay_span
from .sequence import montage
from .subtitles import CaptionStyle, format_time


@dataclass(frozen=True)
class ExportIssue:
    message: str
    selection: tuple[str, int] | None = None
    position: float = 0
    blocking: bool = False


@dataclass(frozen=True)
class SourceUse:
    media: Media
    label: str
    selection: tuple[str, int]
    position: float
    source_start: float
    source_end: float
    video: bool
    audio: bool

    def error(self, reason):
        return ExportIssue(f"{self.label} · {reason} Archivo {self.media.path}. "
                           "Restaura el original, recarga el proyecto o relocaliza el medio y vuelve a revisar.",
                           self.selection, self.position, True)


def active_audio(edit):
    length = edit.duration
    if any(clip.media.has_audio and clip.volume > 0 for clip in edit.clips):
        yield "Video principal"
    for index, layer in enumerate(edit.overlays, 1):
        if layer.media.has_audio and layer.volume > 0 and overlay_span(layer, length) > 0:
            yield f"Superposición {index} · {layer.media.path.name}"
    for index, track in enumerate(edit.audio_tracks):
        if not track.muted and track.volume > 0 and any(clip.media.has_audio and
                                                       clip.start < min(clip.end, length) for clip in track.clips):
            yield f"{audio_track_name(track, index)} · {track.volume} %"


def export_requirements(edit):
    length = edit.duration
    required = {}
    issues = []

    def require(media, label, key, start, source_start, source_end, *, video, audio):
        required.setdefault(media.path, []).append(
            SourceUse(media, label, key, start, source_start, source_end, video, audio))

    def check_time(label, key, start, end):
        if start >= length:
            issues.append(ExportIssue(f"{label} empieza en {format_time(start)}, fuera del video. "
                                      "Se excluirá del MP4.", key, start))
            return False
        if end > length + 0.0005:
            issues.append(ExportIssue(f"{label} termina en {format_time(end)}. Solo se incluirá hasta "
                                      f"{format_time(length)}.", key, start))
        return True

    for index, span in enumerate(montage(edit.clips, edit.fps)):
        clip = span.clip
        key = ("video", index)
        start = span.start / edit.fps
        label = f"Video principal · Clip {index + 1}"
        require(clip.media, label, key, start, clip.start, clip.end, video=True,
                audio=clip.media.has_audio and clip.volume > 0)
        if clip.media.has_audio and clip.volume == 0:
            issues.append(ExportIssue(f"{label} tiene el volumen al 0 %.", key, start))

    for index, layer in enumerate(edit.overlays):
        key = ("overlay", index)
        label = f"Superposición {index + 1} · {layer.media.path.name}"
        span = overlay_span(layer, length)
        end = layer.start + overlay_span(layer, layer.start + layer.duration)
        if check_time(label, key, layer.start, end) and span > 0:
            source_span = min(layer.loop.seconds, cycle_frames(layer.loop, edit.fps) / edit.fps) if layer.loop else span
            require(layer.media, label, key, layer.start, layer.source_start, layer.source_start + source_span,
                    video=True, audio=layer.media.has_audio)
            if not layer.opacity:
                issues.append(ExportIssue(f"{label} es invisible por tener opacidad al 0 %.", key, layer.start))

    flat_index = 0
    for lane, track in enumerate(edit.audio_tracks):
        name = audio_track_name(track, lane)
        silent = track.muted or not track.volume
        if silent:
            reason = "está silenciada" if track.muted else "tiene el volumen al 0 %"
            issues.append(ExportIssue(f"La pista «{name}» {reason}.", ("audio", flat_index), track.start))
        for part, sound in enumerate(track.clips, 1):
            key = ("audio", flat_index)
            flat_index += 1
            label = f"{name} · Clip {part}"
            end = min(sound.end, length)
            if check_time(label, key, sound.start, sound.end) and not track.muted and end > sound.start:
                require(sound.media, label, key, sound.start, sound.source_start,
                        sound.source_start + (end - sound.start), video=False, audio=True)

    if not any(active_audio(edit)):
        issues.insert(0, ExportIssue("El video quedará sin sonido. No hay fuentes de audio activas."))

    mode = edit.style.base if isinstance(edit.style, CaptionStyle) else edit.style
    untimed = []
    for kind, label, items in (("title", "Texto", edit.titles), ("subtitle", "Subtítulo", edit.cues)):
        for i, item in enumerate(items):
            if check_time(f"{label} {i + 1}", (kind, i), item.start, item.end):
                if kind == "subtitle" and mode in ("Por palabra", "Resaltado") and not item.words:
                    untimed.append(i)
    if untimed:
        i = untimed[0]
        issues.append(ExportIssue(f"Subtítulos sin tiempos por palabra ({len(untimed)}). Esas filas se mostrarán "
                                  f"como frases. La primera es la fila {i + 1}.", ("subtitle", i),
                                  edit.cues[i].start))

    return required, tuple(issues)


def _source_error(use, current):
    if (use.video and (not current.has_video or current.still != use.media.still)
            or use.audio and (not current.has_audio or use.media.audio_index >= max(1, current.audio_streams))):
        return "El archivo ya no contiene las pistas o el tipo de imagen que usa el montaje."
    if not current.still and use.source_end > current.duration + 1e-7:
        return f"El medio solo dura {format_time(current.duration)} y el bloque necesita llegar a {format_time(use.source_end)}."
    return None


def _sample_source(tools, use, cancel):
    if cancel.is_set():
        raise Cancelled("Revisión cancelada.")
    args = [tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror", "-abort_on", "empty_output",
            "-protocol_whitelist", "file,pipe", *use.media.alpha_decoder()]
    if not use.media.still and use.source_start:
        args.extend(["-ss", f"{use.source_start:.6f}"])
    args.extend(["-i", use.media.path])
    if use.video:
        args.extend(["-map", f"0:{use.media.video_index}"])
    if use.audio:
        args.extend(["-map", f"0:a:{use.media.audio_index}"])
    duration = min(0.3, use.source_end - use.source_start)
    capture([*args, "-t", f"{max(0.000001, duration):.6f}", "-f", "null", "-"], cancel, timeout=15)


def review_export(tools, edit, cancel, *, inspected=None, sample=False):
    if cancel.is_set():
        raise Cancelled("Revisión cancelada.")
    required, issues = export_requirements(edit)
    errors = []
    for path, uses in required.items():
        if cancel.is_set():
            raise Cancelled("Revisión cancelada.")
        try:
            if inspected is not None and path in inspected:
                current = inspected[path]
            else:
                if not path.stat().st_size:
                    raise MediaError("El archivo está vacío.")
                current = tools.probe(path, cancel)
        except Cancelled:
            raise
        except FileNotFoundError:
            errors.append(uses[0].error("Falta el archivo."))
            continue
        except (MediaError, OSError, ValueError) as error:
            errors.append(uses[0].error(f"No se pudo inspeccionar el medio. {error}"))
            continue

        # Revisa cada uso de la ruta y prioriza el bloque con un intervalo o una pista incompatibles.
        incompatible = ((use, _source_error(use, current)) for use in uses)
        failed = next(((use, reason) for use, reason in incompatible if reason), None)
        if failed:
            use, reason = failed
            errors.append(use.error(reason))
            continue
        changed = next((use for use in uses
                        if replace(current, audio_index=use.media.audio_index)
                        != (use.media if use.media.audio_streams
                            else replace(use.media, audio_streams=current.audio_streams))), None)
        if changed:
            errors.append(changed.error("Los metadatos cambiaron desde que se abrió el proyecto."))
            continue
        if sample:
            samples = {}
            for use in uses:
                key = (use.source_start, use.video, use.audio)
                if key not in samples or use.source_end > samples[key].source_end:
                    samples[key] = use
            for use in samples.values():
                try:
                    _sample_source(tools, use, cancel)
                except Cancelled:
                    raise
                except (MediaError, OSError) as error:
                    errors.append(use.error(f"Falló la muestra de decodificación. {error}"))
                    break
    if cancel.is_set():
        raise Cancelled("Revisión cancelada.")
    return (*errors, *issues)
