"""Formato JSON de proyecto no destructivo y localización de medios."""

import json
import math
import os
import stat
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from .audio_tracks import AudioDucking, AudioPart, audio_items
from .edit_settings import DEFAULT_CANVAS_BACKGROUND
from .groups import clean_groups, groups
from .media import Cancelled, Media, MediaError, protect_sources, publish_output
from .overlay_geometry import OverlayAnimation, OverlayLoop
from .render import AudioClip, ChromaSettings, Edit, InvalidSource, Overlay
from .sequence import CLIP_FRAMING_DEFAULTS, CLIP_PLACEMENT_DEFAULTS, ClipLook, ClipTransform, Transition, VideoClip
from .subtitles import (CAPTION_BOUNCE_DEFAULTS, CAPTION_FADE_DEFAULTS, CAPTION_LAYOUT_DEFAULTS, CAPTION_SLIDE_DEFAULTS,
                        CAPTION_TEXT_DEFAULTS, CAPTION_WRITING_DEFAULTS, CAPTION_ZOOM_DEFAULTS, CaptionStyle, Cue, Word)
from .titles import DEFAULT_TITLE_DESIGN, Title

FORMAT = "mi-video-studio"
VERSION = 35
SUFFIX = ".mvs"
MAX_MARKER_LABEL = 60
FADE_PHASE_FIELDS = ("fade_in_phase", "fade_out_phase")


class MissingMedia(MediaError):
    def __init__(self, paths):
        self.paths = tuple(paths)
        super().__init__(f"Faltan {len(self.paths)} archivos de medios.")


@dataclass(frozen=True)
class Marker:
    time_ms: int
    label: str

    def __post_init__(self):
        if type(self.time_ms) is not int or not 0 <= self.time_ms < 2**53:
            raise ValueError("Tiempo de marcador inválido.")
        if (not isinstance(self.label, str) or not self.label.strip() or len(self.label) > MAX_MARKER_LABEL
                or self.label.splitlines() != [self.label]):
            raise ValueError(f"El nombre del marcador debe tener entre 1 y {MAX_MARKER_LABEL} caracteres.")

    @property
    def seconds(self):
        return self.time_ms / 1000


@dataclass(frozen=True)
class Project:
    media: tuple[Media, ...] = ()
    edit: Edit | None = None
    sources: tuple[Path, ...] = ()
    markers: tuple[Marker, ...] = ()


def _ordered_markers(markers):
    ordered = tuple(sorted(markers, key=lambda marker: marker.time_ms))
    if len({marker.time_ms for marker in ordered}) != len(ordered):
        raise ValueError("Hay marcadores duplicados en el mismo punto.")
    return ordered


def _relative(path, directory):
    try:
        return os.path.relpath(path, directory)
    except ValueError:
        return str(path)


def referenced_paths(edit):
    if edit is None:
        return set()
    return {clip.media.path for clip in edit.clips} | {layer.media.path for layer in edit.overlays} | {
        sound.media.path for _, _, sound in audio_items(edit.audio_tracks)}


def replace_media(project, replacement):
    """Sustituye un medio del proyecto y todas sus referencias conservando el montaje."""
    if not isinstance(replacement, Media):
        raise MediaError("El medio actualizado no es válido.")
    if not any(media.path == replacement.path for media in project.media):
        raise MediaError("El medio no pertenece al proyecto.")
    path = replacement.path
    media = tuple(replacement if item.path == path else item for item in project.media)
    edit = project.edit
    if edit is not None:
        def clip(value):
            return replace(value, media=replacement) if value.media.path == path else value

        def layer(value):
            return replace(value, media=replacement) if value.media.path == path else value

        def part(value):
            return replace(value, media=replacement) if value.media.path == path else value

        def track(value):
            clips = value.clips
            if not any(item.media.path == path for item in clips):
                return value
            return value.with_clips(tuple(part(item) for item in clips))

        edit = edit.with_clips(tuple(clip(value) for value in edit.clips))
        edit = edit.with_overlays(tuple(layer(value) for value in edit.overlays))
        edit = edit.with_audio_tracks(tuple(track(value) for value in edit.audio_tracks))
    return replace(project, media=media, edit=edit)


def save_project(path, project, *, overwrite=False, copied_paths=None, recovery_name=None):
    target = Path(path).resolve()
    if target.suffix.lower() != SUFFIX:
        raise MediaError(f"El archivo de proyecto debe tener extensión {SUFFIX}.")
    media_indices = {media.path: index for index, media in enumerate(project.media)}
    protect_sources(target, (*media_indices, *project.sources))
    edit = clean_groups(project.edit) if project.edit else None
    if edit is not None and recovery_name is None:
        edit.validate(project=True)
    audio_indices = [media.audio_index for media in project.media]
    if any(type(media.audio_index) is not int or media.audio_index < 0
           or media.audio_index >= max(1, media.audio_streams) for media in project.media):
        raise MediaError("El flujo de audio seleccionado no es válido.")
    custom_style = edit.style.to_record() if edit and isinstance(edit.style, CaptionStyle) else None
    version = 1
    if any(audio_indices):
        version = 35
    elif edit and (edit.custom_width or edit.custom_height):
        version = 34
    elif edit and edit.ducking is not None:
        version = 33
    elif edit and edit.noise_reduction:
        version = 32
    elif edit and edit.normalize_audio:
        version = 31
    elif edit and any(layer.animation is not None for layer in edit.overlays):
        version = 30
    elif edit and any(clip.look.effect for clip in edit.clips):
        version = 29
    elif edit and any(clip.transition is not None and clip.transition.kind == "slideleft" for clip in edit.clips):
        version = 28
    elif edit and any(clip.speed != 1 for clip in edit.clips):
        version = 27
    elif edit and (edit.canvas_background != DEFAULT_CANVAS_BACKGROUND or any(c.transform.has_placement for c in edit.clips)):
        version = 26
    elif edit and any(clip.transform.has_framing for clip in edit.clips):
        version = 25
    elif edit and any(clip.transform != ClipTransform() for clip in edit.clips):
        version = 24
    elif custom_style and CAPTION_WRITING_DEFAULTS.keys() & custom_style.keys():
        version = 23
    elif custom_style and CAPTION_SLIDE_DEFAULTS.keys() & custom_style.keys():
        version = 22
    elif custom_style and CAPTION_BOUNCE_DEFAULTS.keys() & custom_style.keys():
        version = 21
    elif custom_style and CAPTION_ZOOM_DEFAULTS.keys() & custom_style.keys():
        version = 20
    elif custom_style and custom_style.get("progressive_highlight"):
        version = 19
    elif custom_style and CAPTION_FADE_DEFAULTS.keys() & custom_style.keys():
        version = 18
    elif edit and ((custom_style and CAPTION_TEXT_DEFAULTS.keys() & custom_style.keys())
                 or any(word.color is not None for cue in edit.cues for word in cue.words)):
        version = 17
    elif custom_style and CAPTION_LAYOUT_DEFAULTS.keys() & custom_style.keys():
        version = 16
    elif edit and any(layer.loop is not None for layer in edit.overlays):
        version = 15
    elif edit and any(layer.chroma_settings is not None for layer in edit.overlays):
        version = 14
    elif edit and any(part.fade_in_phase is not None or part.fade_out_phase is not None
                      for _, _, part in audio_items(edit.audio_tracks)):
        version = 13
    elif edit and any(c.media.still for c in edit.clips):
        version = 12
    elif custom_style is not None:
        version = 11
    elif edit and groups(edit):
        version = 10
    elif project.markers:
        version = 9
    elif edit and any(track.following_clips for track in edit.audio_tracks):
        version = 8
    elif edit and (edit.extra_audio or any(sound.name or sound.muted or sound.locked for sound in edit.audio_tracks)
                   or any(title.design != DEFAULT_TITLE_DESIGN for title in edit.titles)):
        version = 7
    elif edit and any(layer.source_start for layer in edit.overlays):
        version = 6
    elif edit and edit.caption_height:
        version = 5
    elif edit and any(clip.look != ClipLook() or clip.transition is not None for clip in edit.clips):
        version = 4
    elif edit and (edit.extra_overlays or any(layer.opacity != 100 for layer in edit.overlays)):
        version = 3
    elif edit and (edit.following_clips or edit.titles):
        version = 2
    def location(source):
        return _relative(copied_paths[source] if copied_paths is not None else source, target.parent)

    record = {"recovery_name": recovery_name[:160]} if recovery_name else {}
    record.update(format=FORMAT, version=version, media=[location(media.path) for media in project.media],
                  edit=None, sources=[location(source) for source in project.sources if source not in media_indices])
    if any(audio_indices):
        record["media_audio"] = audio_indices
    if project.markers:
        record["markers"] = [asdict(marker) for marker in _ordered_markers(project.markers)]
    if edit:
        if not referenced_paths(edit).issubset(media_indices):
            raise MediaError("La edición referencia un medio que no está en el proyecto.")
        composition = {key: getattr(edit, key) for key in ("start", "end", "aspect", "edge", "fps", "volume", "style")}
        composition["base"] = media_indices[edit.base.path]
        if edit.canvas_background != DEFAULT_CANVAS_BACKGROUND:
            composition["canvas_background"] = edit.canvas_background
        if edit.normalize_audio:
            composition["normalize_audio"] = True
        if edit.noise_reduction:
            composition["noise_reduction"] = edit.noise_reduction
        if edit.ducking is not None:
            composition["ducking"] = asdict(edit.ducking)
        if edit.custom_width or edit.custom_height:
            composition["custom_width"] = edit.custom_width
            composition["custom_height"] = edit.custom_height
        if custom_style is not None:
            composition["style"] = custom_style
        if edit.caption_height:
            composition["caption_height"] = edit.caption_height
        composition.update(_save_clip_adjustments(edit.clips[0]))
        composition["cues"] = [asdict(cue) for cue in edit.cues]
        for cue in composition["cues"]:
            for word in cue["words"]:
                if word["color"] is None:
                    del word["color"]
        composition["overlay"] = None
        composition["sound"] = None
        if edit.following_clips:
            composition["following_clips"] = [
                {"media": media_indices[clip.media.path], "start": clip.start, "end": clip.end, "volume": clip.volume,
                 **_save_clip_adjustments(clip)}
                for clip in edit.following_clips
            ]
        if edit.titles:
            composition["titles"] = [
                {key: value for key, value in asdict(title).items() if key != "design" or value != DEFAULT_TITLE_DESIGN}
                for title in edit.titles
            ]
        if edit.overlay:
            composition["overlay"] = _save_layer(edit.overlay, media_indices)
        if edit.extra_overlays:
            composition["extra_overlays"] = [_save_layer(layer, media_indices) for layer in edit.extra_overlays]
        if edit.sound:
            composition["sound"] = _save_sound(edit.sound, media_indices)
        if edit.extra_audio:
            composition["extra_audio"] = [_save_sound(sound, media_indices) for sound in edit.extra_audio]
        record["edit"] = _omit_empty_groups(composition)
    with NamedTemporaryFile("w", dir=target.parent, encoding="utf-8", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(record, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            publish_output(temporary, target, overwrite)
        finally:
            handle.close()
            temporary.unlink(missing_ok=True)
    return target


def _omit_empty_groups(value):
    if isinstance(value, dict):
        return {key: _omit_empty_groups(item) for key, item in value.items() if key != "group_id" or item}
    if isinstance(value, (list, tuple)):
        return [_omit_empty_groups(item) for item in value]
    return value


def _save_clip_adjustments(clip):
    fields = {}
    if clip.speed != 1:
        fields["speed"] = clip.speed
    if clip.group_id:
        fields["group_id"] = clip.group_id
    if clip.look != ClipLook():
        look = asdict(clip.look)
        if not clip.look.effect:
            look.pop("effect", None)
            look.pop("effect_intensity", None)
        fields["look"] = look
    if clip.transform != ClipTransform():
        transform = asdict(clip.transform)
        for key, default in (CLIP_FRAMING_DEFAULTS | CLIP_PLACEMENT_DEFAULTS).items():
            if transform[key] == default:
                del transform[key]
        fields["transform"] = transform
    if clip.transition is not None:
        fields["transition"] = asdict(clip.transition)
    return fields


def _load_clip_adjustments(record, version):
    transition = record.get("transition")
    if transition is not None:
        _numeric_fields(transition, "seconds")
        if version < 28 and transition.get("kind") == "slideleft":
            raise ValueError("La transición Deslizar requiere la versión 28 del proyecto.")
    if version < 27 and "speed" in record:
        raise ValueError("La velocidad de los clips requiere la versión 27 del proyecto.")
    if version < 24 and "transform" in record:
        raise ValueError("La orientación de clips requiere la versión 24 del proyecto.")
    transform = record.get("transform", {})
    if version < 26 and isinstance(transform, dict) and CLIP_PLACEMENT_DEFAULTS.keys() & transform.keys():
        raise ValueError("La escala, la posición y la opacidad de clips requieren la versión 26 del proyecto.")
    if version < 25 and isinstance(transform, dict) and CLIP_FRAMING_DEFAULTS.keys() & transform.keys():
        raise ValueError("El recorte y el ajuste al lienzo requieren la versión 25 del proyecto.")
    look = record.get("look", {})
    if version < 29 and isinstance(look, dict) and ("effect" in look or "effect_intensity" in look):
        raise ValueError("Los efectos de clip requieren la versión 29 del proyecto.")
    return {"look": ClipLook(**look),
            "transform": ClipTransform(**transform),
            "transition": Transition(**transition) if transition is not None else None}


def _save_layer(layer, indices):
    value = asdict(layer)
    value["media"] = indices[layer.media.path]
    if layer.opacity == 100:
        del value["opacity"]
    if not layer.source_start:
        del value["source_start"]
    if layer.chroma_settings is None:
        del value["chroma_settings"]
    if layer.loop is None:
        del value["loop"]
    if layer.animation is None:
        del value["animation"]
    return value


def _save_sound(sound, indices):
    def part_record(part):
        return {key: value for key, value in asdict(part).items()
                if key != "following_clips" and (key not in ("name", "muted", "locked") or value)
                and (key not in FADE_PHASE_FIELDS or value is not None)} | {"media": indices[part.media.path]}

    settings = part_record(sound)
    if sound.following_clips:
        settings["following_clips"] = [part_record(clip) for clip in sound.following_clips]
    return settings


def _read_manifest(target):
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise MediaError("El archivo de proyecto debe contener un objeto JSON.")
        if data.get("format") != FORMAT or type(data.get("version")) is not int or not 1 <= data["version"] <= VERSION:
            raise MediaError("Este formato o versión de proyecto no se puede abrir en esta aplicación.")
        for field in ("media", "sources"):
            entries = data.get(field, [] if field == "sources" else None)
            if not isinstance(entries, list) or not all(isinstance(path, str) and path.strip() and "\0" not in path
                                                        for path in entries):
                raise MediaError(f"El campo {field} debe ser una lista de rutas de archivo válidas.")
        edit = data["edit"]
        if edit is not None:
            placeholder = Media(Path(), 0, 0, 0, 0, False)
            _decode_edit(edit, (placeholder,) * len(data["media"]), data["version"]).validate(
                project=True, check_media=False)
        audio = data.get("media_audio")
        if "media_audio" not in data:
            audio_indices = (0,) * len(data["media"])
        elif (data["version"] < 35 or not isinstance(audio, list) or len(audio) != len(data["media"])
              or not all(type(value) is int and value >= 0 for value in audio)):
            raise MediaError("La selección de flujos de audio requiere la versión 35 del proyecto.")
        else:
            audio_indices = tuple(audio)
        markers = data.get("markers", [])
        if not isinstance(markers, list) or (markers and data["version"] < 9):
            raise MediaError("La lista de marcadores no es válida.")
        markers = _ordered_markers(_decode_block(f"Marcador {i}", lambda value: Marker(**value), marker)
                                   for i, marker in enumerate(markers, 1))
        try:
            paths = tuple((target.parent / source).resolve() for source in data["media"])
            auxiliary = tuple((target.parent / source).resolve() for source in data.get("sources", ()))
        except (ValueError, OSError, RuntimeError) as error:
            raise MediaError("Una ruta de medios del proyecto no es válida.") from error
        if len(paths) != len(set(paths)):
            raise MediaError("La lista de medios del proyecto contiene rutas duplicadas.")
        return paths, auxiliary, edit, markers, data["version"], audio_indices
    except (TypeError, ValueError, KeyError, RecursionError) as error:
        raise MediaError("El archivo no contiene un proyecto Mi Video Studio válido.") from error


def checked_manifest(path):
    target = Path(path).absolute()
    info = target.lstat()
    if (target.suffix.lower() != SUFFIX or not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise MediaError("Selecciona un archivo de proyecto .mvs local y sin redirecciones.")
    _read_manifest(target)
    return target


@dataclass
class MediaRequirements:
    video_end: float = 0
    layer_start: float = -1
    loop_end: float = 0
    audio_start: float = -1
    audio_index: int = 0

    def accepts(self, media):
        return ((self.video_end == 0 or media.has_video and (media.still or media.duration >= self.video_end))
                and (self.layer_start < 0 or media.has_video and
                     (self.layer_start == 0 if media.still else media.duration > self.layer_start))
                and (self.loop_end == 0 or not media.still and media.duration + 1e-7 >= self.loop_end)
                and (self.audio_start < 0 or media.has_audio and media.duration > self.audio_start)
                and (not self.audio_index or self.audio_index < media.audio_streams))


def find_relinked_media(project, folder, missing, replacements, tools, cancel, progress):
    """Propone homónimos compatibles para los medios que usa el manifiesto."""
    paths, _, data, _, version, audio_indices = _read_manifest(Path(project).resolve(strict=True))
    missing = set(missing)
    originals = tuple(path for path in paths if path in missing)
    required = {path: MediaRequirements(audio_index=index) for path, index in zip(paths, audio_indices)}
    if data is not None:
        edit = _decode_edit(data, tuple(Media(path, 0, 0, 0, 0, False) for path in paths), version)
        for clip in edit.clips:
            entry = required[clip.media.path]
            entry.video_end = max(entry.video_end, clip.end)
        for layer in edit.overlays:
            entry = required[layer.media.path]
            entry.layer_start = max(entry.layer_start, layer.source_start)
            if layer.loop is not None:
                entry.loop_end = max(entry.loop_end, layer.source_start + layer.loop.seconds)
        for _, _, part in audio_items(edit.audio_tracks):
            entry = required[part.media.path]
            entry.audio_start = max(entry.audio_start, part.source_start)

    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise MediaError("Selecciona una carpeta disponible para buscar los medios.")
    reserved = {Path(replacements.get(path, path)).resolve() for path in paths if path not in missing}
    names = {path.name.casefold() for path in originals}
    found = set()
    for directory, subdirs, files in os.walk(root):
        if cancel.is_set():
            raise Cancelled("Búsqueda de medios cancelada.")
        parent = Path(directory)
        subdirs[:] = [name for name in subdirs if not (parent / name).is_symlink()
                      and not (parent / name).is_junction()]
        for name in files:
            file = parent / name
            if name.casefold() in names and not file.is_symlink() and file.is_file() and file not in reserved:
                found.add(file)

    compatible = {path: [] for path in originals}
    grouped = {}
    for path in originals:
        grouped.setdefault(path.name.casefold(), []).append(path)
    for index, candidate in enumerate(sorted(found), 1):
        if cancel.is_set():
            raise Cancelled("Búsqueda de medios cancelada.")
        try:
            media = tools.probe(candidate, cancel)
        except Cancelled:
            raise
        except (MediaError, OSError, ValueError):
            continue
        for original in grouped[candidate.name.casefold()]:
            if required[original].accepts(media):
                compatible[original].append(replace(media, audio_index=required[original].audio_index))
        progress(round(index * 95 / len(found)))
    if cancel.is_set():
        raise Cancelled("Búsqueda de medios cancelada.")
    progress(100)
    return compatible


def load_project(path, tools, cancel, progress, replacements=None, *, probe=None):
    paths, auxiliary, data, markers, version, audio_indices = _read_manifest(Path(path).resolve(strict=True))
    replacements = replacements or {}
    relocated = tuple(Path(replacements.get(path, path)).resolve() for path in paths)
    missing = [original for original, resolved in zip(paths, relocated) if not resolved.is_file()]
    if missing:
        raise MissingMedia(missing)
    if len(relocated) != len(set(relocated)):
        raise MediaError("Selecciona archivos distintos para cada medio faltante.")
    media = []
    for index, source in enumerate(relocated, 1):
        if cancel.is_set():
            raise Cancelled("Apertura cancelada.")
        try:
            inspect = tools.probe if probe is None else probe
            if audio_indices[index - 1]:
                media.append(inspect(source, cancel, audio_index=audio_indices[index - 1]))
            else:
                media.append(inspect(source, cancel))
        except Cancelled:
            raise
        except (MediaError, OSError, ValueError) as error:
            raise InvalidSource(source, f"No se pudo inspeccionar el medio {index}. {error}") from error
        progress(round(index * 95 / len(relocated)))
    edit = None
    if data is not None:
        edit = _decode_edit(data, media, version)
        edit.validate(project=True)
    progress(100)
    return Project(tuple(media), edit, auxiliary, markers)


def _decode_block(label, decode, value):
    if not isinstance(value, dict):
        raise MediaError(f"{label}. Se esperaba un objeto.")
    try:
        return decode(value)
    except (AttributeError, TypeError, ValueError, KeyError, OverflowError) as error:
        raise MediaError(f"{label}. {error}") from error


def _numeric_fields(record, *names):
    for name in names:
        value = record[name]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"El campo {name} debe ser un número finito.")


def _decode_rows(record, key, label, decode):
    rows = record.get(key, [])
    if not isinstance(rows, list):
        raise ValueError(f"{label}. Se esperaba una lista en {key}.")
    return tuple(_decode_block(f"{label} {index}", decode, row) for index, row in enumerate(rows, 1))


def _decode_edit(data, media, version):
    def by_index(index):
        if type(index) is not int or not 0 <= index < len(media):
            raise ValueError("Índice de medio fuera del proyecto.")
        return media[index]

    def video_clip(value):
        return VideoClip(**(value | {"media": by_index(value["media"])} | _load_clip_adjustments(value, version)))

    def layer(value):
        if "loop" in value:
            if version < 15:
                raise ValueError("Los ciclos de capa requieren la versión 15 del proyecto.")
            value = value | {"loop": OverlayLoop(**value["loop"])}
        if "animation" in value:
            if version < 30:
                raise ValueError("La animación de capas requiere la versión 30 del proyecto.")
            value = value | {"animation": OverlayAnimation(**value["animation"])}
        if "chroma_settings" in value:
            if version < 14:
                raise ValueError("Los ajustes de chroma requieren la versión 14 del proyecto.")
            value = value | {"chroma_settings": ChromaSettings(**value["chroma_settings"])}
        return Overlay(**(value | {"media": by_index(value["media"])}))

    def audio_fields(value):
        phases = value.keys() & FADE_PHASE_FIELDS
        if phases and version < 13:
            raise ValueError("Las fases de fundido requieren la versión 13 del proyecto.")
        _numeric_fields(value, *phases)
        return value | {"media": by_index(value["media"])}

    def audio_clip(value):
        return AudioPart(**audio_fields(value))

    def audio_track(value):
        clips = _decode_rows(value, "following_clips", "Clip adicional de audio", audio_clip)
        return AudioClip(**(audio_fields(value) | {"following_clips": clips}))

    def word(value):
        _numeric_fields(value, "start", "end")
        if version < 17 and "color" in value:
            raise ValueError("El color por palabra requiere la versión 17.")
        return Word(**value)

    def cue(value):
        _numeric_fields(value, "start", "end")
        words = _decode_rows(value, "words", "Palabra", word)
        return Cue(**(value | {"words": words}))

    def title(value):
        _numeric_fields(value, "start", "end")
        return Title(**value)

    def decode(value):
        settings = value.copy()
        if version < 26 and "canvas_background" in settings:
            raise ValueError("El color de fondo del lienzo requiere la versión 26 del proyecto.")
        if version < 31 and "normalize_audio" in settings:
            raise ValueError("La normalización de audio requiere la versión 31 del proyecto.")
        if version < 32 and "noise_reduction" in settings:
            raise ValueError("La reducción de ruido requiere la versión 32 del proyecto.")
        if version < 34 and ("custom_width" in settings or "custom_height" in settings):
            raise ValueError("El tamaño personalizado requiere la versión 34 del proyecto.")
        if "ducking" in settings:
            if version < 33:
                raise ValueError("La atenuación automática de audio requiere la versión 33 del proyecto.")
            if not isinstance(settings["ducking"], dict):
                raise ValueError("La atenuación automática debe ser un objeto.")
            settings = settings | {"ducking": AudioDucking(**settings["ducking"])}
        if "normalize_audio" in settings and type(settings["normalize_audio"]) is not bool:
            raise ValueError("La normalización de audio debe ser verdadera o falsa.")
        if "noise_reduction" in settings and (type(settings["noise_reduction"]) is not int
                                              or not 0 <= settings["noise_reduction"] <= 100):
            raise ValueError("La reducción de ruido debe ser un entero entre 0 y 100.")
        if isinstance(settings.get("style"), dict):
            if version < 23 and CAPTION_WRITING_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("La escritura de subtítulos requiere la versión 23.")
            if version < 22 and CAPTION_SLIDE_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("El desplazamiento de subtítulos requiere la versión 22.")
            if version < 21 and CAPTION_BOUNCE_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("El rebote de subtítulos requiere la versión 21.")
            if version < 20 and CAPTION_ZOOM_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("El zoom de subtítulos requiere la versión 20.")
            if version < 19 and "progressive_highlight" in settings["style"]:
                raise ValueError("El resaltado progresivo de subtítulos requiere la versión 19.")
            if version < 18 and CAPTION_FADE_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("Las animaciones de subtítulos requieren la versión 18.")
            if version < 17 and CAPTION_TEXT_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("La segmentación y las mayúsculas de subtítulos requieren la versión 17.")
            if version < 16 and CAPTION_LAYOUT_DEFAULTS.keys() & settings["style"].keys():
                raise ValueError("Los ajustes avanzados de subtítulos requieren la versión 16.")
            settings["style"] = _decode_block("Estilo de subtítulos", lambda style: CaptionStyle(**style),
                                              settings["style"])

        def primary(record):
            return by_index(record["base"]), _load_clip_adjustments(record, version)

        base, adjustments = _decode_block("Clip 1 del video principal", primary, value)
        settings.update(adjustments)
        settings["base"] = base
        if settings.get("overlay") is not None:
            settings["overlay"] = _decode_block("Capa 1", layer, settings["overlay"])
        if settings.get("sound") is not None:
            settings["sound"] = _decode_block("Audio 1", audio_track, settings["sound"])
        settings["extra_overlays"] = _decode_rows(value, "extra_overlays", "Capa adicional", layer)
        settings["extra_audio"] = _decode_rows(value, "extra_audio", "Pista adicional de audio", audio_track)
        settings["following_clips"] = _decode_rows(value, "following_clips", "Clip adicional del video", video_clip)
        settings["titles"] = _decode_rows(value, "titles", "Título", title)
        settings["cues"] = _decode_rows(value, "cues", "Subtítulo", cue)
        return clean_groups(Edit(**settings))

    return _decode_block("Edición", decode, data)

