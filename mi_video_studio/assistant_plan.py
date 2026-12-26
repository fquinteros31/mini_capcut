"""Contratos y operaciones del asistente. El modelo solo propone datos."""

import json
import re
from dataclasses import dataclass, replace

from . import ai_runtime
from .ai_runtime import (LANGUAGES, MODES, ai_available, persist_matte, persistent_background,
                         remove_background, speech_sources, subtitles_from_audio)
from .audio_tracks import audio_items, audio_track_name
from .media import Cancelled, MediaError
from .models import HUMAN, SPEECH_MODELS, WHISPER
from .overlay_geometry import MAX_TIMELINE_TIME, OverlayLoop
from .render import AudioClip, Overlay
from .sequence import montage
from .subtitles import MAX_CAPTION_HEIGHT, STYLES, format_time
from .trim import cut_at_head


NUMBER = {"type": "number"}
INTEGER = {"type": "integer"}
TEXT = {"type": "string"}
POSITION = {"x": INTEGER, "y": INTEGER, "escala": INTEGER}
OVERLAY = {"medio": TEXT, "inicio": NUMBER, "duracion": NUMBER, "ciclo": NUMBER, **POSITION}
SPEECH = {model.label.split()[-1].lower(): model for model in SPEECH_MODELS}

# Campos obligatorios y opcionales. Es también el esquema que se envía al motor.
OPERATIONS = {
    "recortar": (("inicio", "fin"), {"inicio": NUMBER, "fin": NUMBER}),
    "superponer": (("medio",), OVERLAY),
    "posicionar_capa": (("capa",), {"capa": INTEGER, **POSITION, "inicio": NUMBER, "opacidad": INTEGER}),
    "quitar_fondo": (("medio",), {**OVERLAY, "calidad": {"enum": list(MODES)}}),
    "agregar_audio": (("medio",), {"medio": TEXT, "inicio": NUMBER, "origen": NUMBER, "duracion": NUMBER,
                                 "volumen": INTEGER, "entrada": NUMBER, "salida": NUMBER}),
    "ajustar_audio": (("pista",), {"pista": {"enum": ["video", "musica", "capa"]}, "clip": INTEGER, "capa": INTEGER,
                                 "audio": INTEGER, "volumen": INTEGER, "entrada": NUMBER, "salida": NUMBER,
                                 "inicio": NUMBER, "origen": NUMBER}),
    "generar_subtitulos": ((), {"modelo": {"enum": list(SPEECH)},
                                "idioma": {"enum": ["auto", *filter(None, LANGUAGES.values())]},
                                "fuente": {"enum": ["video", "mezcla", "pista"]}, "audio": INTEGER}),
    "estilo_subtitulos": ((), {"estilo": {"enum": list(STYLES)}, "altura": INTEGER}),
    "exportar": ((), {}),
}

STEP_SCHEMA = {"anyOf": [
    {"type": "object", "additionalProperties": False, "required": ["accion", *required],
     "properties": {"accion": {"const": action}, **fields}}
    for action, (required, fields) in OPERATIONS.items()
]}

PLAN_SCHEMA = {"anyOf": [
    {"type": "object", "additionalProperties": False, "required": ["operaciones", "pregunta"],
     "properties": {"operaciones": {"type": "array", "minItems": 1, "maxItems": 8, "items": STEP_SCHEMA},
                    "pregunta": {"const": ""}}},
    {"type": "object", "additionalProperties": False, "required": ["operaciones", "pregunta"],
     "properties": {"operaciones": {"type": "array", "maxItems": 0, "items": STEP_SCHEMA},
                    "pregunta": {"type": "string", "minLength": 1, "maxLength": 500}}},
]}


@dataclass(frozen=True)
class Plan:
    operations: tuple[dict, ...]
    question: str = ""

    @property
    def exports(self):
        return any(step["accion"] == "exportar" for step in self.operations)

    @property
    def needs_ai(self):
        return any(step["accion"] in ("generar_subtitulos", "quitar_fondo") for step in self.operations)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Campo repetido")
    return data


def parse_plan(raw):
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(data, dict) or set(data) != {"operaciones", "pregunta"}:
            raise ValueError
        steps, question = data["operaciones"], data["pregunta"]
        if not isinstance(steps, list) or len(steps) > 8 or not isinstance(question, str) or len(question) > 500:
            raise ValueError
        if (not steps and not question.strip()) or (steps and question.strip()):
            raise ValueError
        for i, step in enumerate(steps):
            if not isinstance(step, dict) or not isinstance(step.get("accion"), str):
                raise ValueError
            action = step["accion"]
            required, fields = OPERATIONS[action]
            if not set(required) <= step.keys() or step.keys() - fields.keys() - {"accion"}:
                raise ValueError
            if action == "exportar" and i != len(steps) - 1:
                raise ValueError
            for name, value in step.items():
                if name == "accion":
                    continue
                shape = fields[name]
                if "enum" in shape:
                    valid = isinstance(value, str) and value in shape["enum"]
                elif shape["type"] == "integer":
                    valid = type(value) is int and abs(value) <= 86400
                elif shape["type"] == "number":
                    valid = type(value) in (int, float) and -86400 <= value <= 86400
                else:
                    valid = isinstance(value, str) and 0 < len(value) <= 40
                if not valid:
                    raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError) as error:
        raise MediaError("El modelo propuso un plan inválido. Vuelve a formular la instrucción.") from error
    return Plan(tuple(steps), question.strip())


def model_context(project, selected, position, instruction="", *, block=None):
    edit = project.edit
    assets = sorted(enumerate(project.media, 1),
                    key=lambda item: (item[1].path != selected and item[1].path.stem.casefold() not in instruction.casefold(),
                                      item[0]))[:24]
    return {
        "segundos": round(edit.duration, 3),
        "cabezal": round(position, 3),
        "seleccion": next((f"M{i}" for i, media in enumerate(project.media, 1) if media.path == selected), None),
        "bloque_seleccionado": _block_context(edit, block),
        "medios": [{"id": f"M{i}", "nombre": media.path.name[:80], "video": media.has_video,
                    "imagen": media.still, "audio": media.has_audio, "segundos": round(media.duration, 3)}
                   for i, media in assets],
        "clips": [{"clip": i, "medio": span.clip.media.path.name[:65], "inicio": round(span.start / edit.fps, 3),
                   "fin": round((span.start + span.frames) / edit.fps, 3), "volumen": span.clip.volume}
                  for i, span in enumerate(montage(edit.clips, edit.fps), 1)][:24],
        "capas": [{"capa": i, "medio": layer.media.path.name[:65], "inicio": layer.start,
                   "duracion": layer.duration, "ciclo": layer.loop.seconds if layer.loop else None,
                   "x": layer.x, "y": layer.y, "escala": layer.scale}
                  for i, layer in enumerate(edit.overlays, 1)][:24],
        "musica": edit.sound.media.path.name[:120] if edit.sound else None,
        "pistas_de_audio": [{"audio": i, "nombre": (sound.name or sound.media.path.name)[:65],
                            "volumen": sound.volume, "silenciada": sound.muted, "bloqueada": sound.locked,
                            "cantidad_segmentos": len(sound.clips),
                            "segmentos": [{"clip": n, "inicio": round(part.start, 3), "fin": round(part.end, 3)}
                                          for n, part in enumerate(sound.clips[:8], 1)]}
                           for i, sound in enumerate(edit.audio_tracks, 1)][:24],
        "subtitulos": len(edit.cues), "estilo": str(edit.style), "altura": edit.caption_height,
    }


def _block_context(edit, selection):
    if not selection:
        return None
    track, index = selection
    if track == "audio":
        items = audio_items(edit.audio_tracks)
        if 0 <= index < len(items):
            lane, part, clip = items[index]
            return {"tipo": "audio", "audio": lane + 1, "clip": part + 1, "inicio": clip.start, "fin": clip.end}
    if track == "video" and 0 <= index < len(edit.clips):
        return {"tipo": "video", "clip": index + 1}
    if track == "overlay" and 0 <= index < len(edit.overlays):
        return {"tipo": "capa", "capa": index + 1}
    return None


def refers_to_audio_selection(instruction):
    return bool(re.search(r"\b(?:esta pista|este audio|este (?:clip|segmento) de audio|"
                          r"pista (?:de audio )?seleccionada|(?:audio|(?:clip|segmento) de audio) seleccionado)\b",
                          instruction.casefold()))


def bind_voice_selection(plan, instruction, selected_block):
    """Resuelve referencias explícitas a la selección con el estado real del editor."""
    if not refers_to_audio_selection(instruction) or not any(step["accion"] == "generar_subtitulos" for step in plan.operations):
        return plan
    if not selected_block or selected_block["tipo"] != "audio":
        return Plan((), "Selecciona un bloque de la pista de voz en la línea de tiempo o indica su nombre.")
    return replace(plan, operations=tuple(
        dict(step, fuente="pista", audio=selected_block["audio"]) if step["accion"] == "generar_subtitulos" else step
        for step in plan.operations))


def _range(value, low, high, label):
    if not low <= value <= high:
        raise MediaError(f"{label} debe estar entre {low:g} y {high:g}.")
    return value


def _index(values, number, label):
    if not 1 <= number <= len(values):
        raise MediaError(f"{label} {number} no existe.")
    return number - 1


def _asset(media, identifier):
    if not identifier.startswith("M") or not identifier[1:].isascii() or not identifier[1:].isdigit():
        raise MediaError("El plan debe identificar un medio importado mediante su ID.")
    return media[_index(media, int(identifier[1:]), "Medio")]


def _interval(start, end):
    return f"{format_time(start)}–{format_time(end)}"


def _change(label, before, after, unit=""):
    suffix = f" {unit}" if unit else ""
    return f"{label} {before}{suffix} → {after}{suffix}" if before is not None else f"{label} {after}{suffix}"


def _add_layer(edit, media, step):
    if not media.has_video:
        raise MediaError("El medio de la superposición debe tener imagen.")
    start = _range(step.get("inicio", 0), 0, max(0, edit.duration - 1 / edit.fps), "Inicio de la capa")
    loop = None
    if "ciclo" in step:
        if media.still:
            raise MediaError("Una imagen fija se mantiene durante su duración y no usa ciclos.")
        loop = OverlayLoop(_range(step["ciclo"], 1 / edit.fps, min(MAX_TIMELINE_TIME, media.duration),
                                  "Duración del ciclo"))
    default = edit.duration - start if loop is not None else min(edit.duration - start, 3 if media.still else media.duration)
    duration = step.get("duracion", default)
    limit = MAX_TIMELINE_TIME if loop is not None or media.still else media.duration
    _range(duration, 1 / edit.fps, min(edit.duration - start + 1e-9, limit),
           "Duración de la capa")
    layer = Overlay(media, start, duration, scale=step.get("escala", 32), x=step.get("x", 95), y=step.get("y", 85),
                    loop=loop)
    return edit.with_overlays((*edit.overlays, layer))


class AudioReviewRequired(MediaError):
    """La persona debe precisar el destino o desbloquear una pista."""


AUDIO_PART_FIELDS = {"inicio": ("start", "Inicio en el montaje"), "origen": ("source_start", "Origen en el archivo"),
                     "entrada": ("fade_in", "Fundido de entrada"), "salida": ("fade_out", "Fundido de salida")}


def _audio_target(edit, step, selected, prefer_selection):
    tracks = edit.audio_tracks
    if not tracks:
        raise MediaError("Añade música antes de ajustar esa pista.")
    if prefer_selection and selected is None:
        raise AudioReviewRequired("La selección de audio no está disponible. Selecciona un bloque de audio "
                                  "o indica el número de pista y, si corresponde, el de su segmento.")
    selected_lane, selected_part = selected or (None, None)
    number = selected_lane if prefer_selection else step.get("audio", selected_lane)
    if number is None and len(tracks) == 1:
        number = 1
    if number is None:
        raise AudioReviewRequired("¿Qué pista de audio quieres ajustar? Indica su número o selecciona un bloque.")
    lane = _index(tracks, number, "Audio")
    track = tracks[lane]
    label = audio_track_name(track, lane)
    if track.locked:
        raise AudioReviewRequired(f"La pista «{label}» está bloqueada. Desbloquéala antes de cambiar sus ajustes.")
    if not AUDIO_PART_FIELDS.keys() & step.keys():
        return lane, None
    fallback = selected_part if selected_lane == number else None
    part = fallback if prefer_selection else step.get("clip", fallback)
    if part is None:
        if len(track.clips) != 1:
            raise AudioReviewRequired(f"«{label}» tiene {len(track.clips)} segmentos. "
                                      "¿Cuál quieres ajustar? Indica su número o selecciona el segmento.")
        part = 1
    return lane, _index(track.clips, part, "Segmento de audio")


def _audio(edit, step, media, selected, prefer_selection):
    if step["accion"] == "agregar_audio":
        source = _asset(media, step["medio"])
        if not source.has_audio:
            raise MediaError("El medio elegido no tiene audio.")
        start = _range(step.get("inicio", 0), 0, max(0, edit.duration - 1 / edit.fps), "Inicio de la música")
        origin = _range(step.get("origen", 0), 0, source.duration, "Inicio en el archivo")
        available = min(edit.duration - start, source.duration - origin)
        duration = _range(step.get("duracion", available), 0.001, available + 1e-9, "Duración de la música")
        index = len(edit.audio_tracks)
        track = AudioClip(source, start, duration, origin)
        part = 0
        previous = None
    elif step["pista"] == "musica":
        if "capa" in step or not step.keys() & (AUDIO_PART_FIELDS.keys() | {"volumen"}):
            raise MediaError("Indica el volumen, el inicio o los fundidos de la música.")
        index, part = _audio_target(edit, step, selected, prefer_selection)
        previous = track = edit.audio_tracks[index]
    else:
        if step.keys() & (AUDIO_PART_FIELDS.keys() | {"audio"}) or "volumen" not in step:
            raise MediaError("En video y capas se puede ajustar el volumen. Los fundidos se aplican a la música.")
        if step["pista"] == "video":
            if "capa" in step:
                raise MediaError("Elige un clip de video para cambiar su volumen.")
            clips = list(edit.clips)
            index = _index(clips, step.get("clip", 1), "Clip")
            clip = clips[index]
            clips[index] = replace(clip, volume=step["volumen"])
            return edit.with_clips(clips), f"Clip de video {index + 1} · {_change('Volumen', clip.volume, step['volumen'], '%')}"
        if "clip" in step:
            raise MediaError("Elige una capa para cambiar su volumen.")
        index = _index(edit.overlays, step.get("capa", 1), "Capa")
        layers = list(edit.overlays)
        layer = layers[index]
        layers[index] = replace(layer, volume=step["volumen"])
        return edit.with_overlays(layers), f"Capa {index + 1} · {_change('Volumen', layer.volume, step['volumen'], '%')}"
    label = audio_track_name(track, index)
    changes = [label]
    if "volumen" in step:
        changes.append(_change("Volumen de pista", previous.volume if previous else None, step["volumen"], "%"))
        track = replace(track, volume=step["volumen"])
    if part is not None:
        clips = list(track.clips)
        sound = clips[part]
        changes.append(f"Segmento {part + 1} · {sound.media.path.name}")
        values = {}
        if previous is None:
            changes.append(f"Añadido en {_interval(sound.start, sound.end)} · origen {format_time(sound.source_start)}")
        else:
            for key, maximum in (("inicio", max(0, edit.duration - 1 / edit.fps)),
                                 ("origen", sound.media.duration - sound.duration + 1e-9)):
                if key in step:
                    field, name = AUDIO_PART_FIELDS[key]
                    values[field] = _range(step[key], 0, maximum, name)
                    changes.append(_change(name, getattr(sound, field), values[field], "s"))
        for key in ("entrada", "salida"):
            if key in step:
                field, name = AUDIO_PART_FIELDS[key]
                values[field] = _range(step[key], 0, sound.duration, name)
                values[f"{field}_phase"] = None
                changes.append(_change(name, getattr(sound, field) if previous else None, values[field], "s"))
        clips[part] = replace(sound, **values)
        track = track.with_clips(clips)
    tracks = edit.audio_tracks
    return edit.with_audio_tracks((*tracks[:index], track, *tracks[index + 1:])), "\n   ".join(changes)


def _trim(edit, step):
    before = edit
    frames = round(edit.duration * edit.fps)
    first = round(_range(step["inicio"], 0, edit.duration, "Inicio del recorte") * edit.fps)
    last = round(_range(step["fin"], 0, edit.duration, "Fin del recorte") * edit.fps)
    if first >= last:
        raise MediaError("El tramo conservado debe durar al menos un fotograma.")
    if last < frames:
        edit = cut_at_head(edit, last / edit.fps, from_left=False)
    count_before_left = len(edit.clips)
    if first:
        edit = cut_at_head(edit, first / edit.fps, from_left=True)
    offset = count_before_left - len(edit.clips)
    old_spans, new_spans = montage(before.clips, before.fps), montage(edit.clips, edit.fps)
    changes = [_change("Duración del montaje", format_time(before.duration), format_time(edit.duration))]
    for index, span in enumerate(old_spans):
        title = f"Clip de video {index + 1} · {span.clip.media.path.name}"
        old = _interval(span.start / before.fps, (span.start + span.frames) / before.fps)
        if not offset <= index < offset + len(new_spans):
            changes.append(f"{title} · {old} → quitado")
            continue
        target = new_spans[index - offset]
        new = _interval(target.start / edit.fps, (target.start + target.frames) / edit.fps)
        if target != span:
            changes.append(_change(title, old, new))
    for label, old, new in (("Subtítulos", before.cues, edit.cues), ("Capas", before.overlays, edit.overlays),
                            ("Títulos", before.titles, edit.titles),
                            ("Segmentos de audio", audio_items(before.audio_tracks), audio_items(edit.audio_tracks))):
        if old != new:
            changes.append(f"{_change(label, len(old), len(new))} · recorte o traslado de los bloques conservados")
    return edit, "\n   ".join(changes)


def persist_prepared_backgrounds(project, prepared, tools, cancel, progress):
    """Conserva las capas nuevas del borrador al confirmar, sin repetir la IA."""
    old_paths = {media.path for media in project.media}
    cache = ai_runtime.background_cache().resolve()
    temporary = {layer.media.path: layer.media for layer in prepared.edit.overlays
                 if layer.media.path not in old_paths and layer.media.path.is_relative_to(cache)}
    permanent = {}
    for index, (path, media) in enumerate(temporary.items(), 1):
        permanent[path] = persist_matte(tools, media, cancel)
        progress(round(100 * index / len(temporary)))
    if not permanent:
        return prepared
    layers = [replace(layer, media=permanent[layer.media.path]) if layer.media.path in permanent else layer
              for layer in prepared.edit.overlays]
    media = tuple(dict.fromkeys(permanent.get(item.path, item) for item in prepared.media))
    return replace(prepared, media=media, edit=prepared.edit.with_overlays(layers))


def evaluate(project, plan, *, tools=None, cancel=None, progress=None, preview=False,
             selected_audio=None, prefer_selection=False):
    """Calcula un borrador o ejecuta la IA tras confirmar. Devuelve un proyecto nuevo."""
    edit = project.edit
    if edit is None:
        raise MediaError("Importa un video antes de usar el asistente.")
    edit.validate()
    media = list(project.media)
    descriptions = []
    selection_changed = False
    for i, step in enumerate(plan.operations):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Edición cancelada.")
        action = step["accion"]
        names = {
            "recortar": "Conservar el tramo del montaje", "superponer": "Añadir superposición",
            "posicionar_capa": "Ajustar posición de la capa", "quitar_fondo": "Quitar fondo y añadir como capa",
            "agregar_audio": "Añadir una pista de audio", "ajustar_audio": "Ajustar audio",
            "generar_subtitulos": "Generar o sustituir subtítulos con Whisper",
            "estilo_subtitulos": "Aplicar estilo de subtítulos",
            "exportar": "Exportar MP4 (elegirás la ubicación)",
        }
        label = names[action]
        details = ""

        def step_progress(value):
            if progress:
                progress(round((i * 100 + value) / len(plan.operations)))

        if action == "recortar":
            tracks = edit.audio_tracks
            edit, details = _trim(edit, step)
            selection_changed |= tracks != edit.audio_tracks
        elif action in ("superponer", "quitar_fondo"):
            source = _asset(project.media, step["medio"])
            if action == "quitar_fondo":
                if not source.has_video or source.still:
                    raise MediaError("Quitar el fondo de una persona requiere un video.")
                if tools is not None:
                    if not ai_available() or not HUMAN.available():
                        raise MediaError("Prepara PP-HumanSeg en Componentes y dependencias.")
                    process = remove_background if preview else persistent_background
                    source = process(tools, source, step.get("calidad", next(iter(MODES))), cancel, step_progress)
                    if source not in media:
                        media.append(source)
            edit = _add_layer(edit, source, step)
            layer = edit.overlays[-1]
            name = _asset(project.media, step["medio"]).path.name
            details = (f"Capa {len(edit.overlays)} · {name} · añadida en {_interval(layer.start, layer.start + layer.duration)}"
                       f" · posición ({layer.x} %, {layer.y} %) · escala {layer.scale} %")
            if layer.loop:
                details += f" · ciclo de {layer.loop.seconds:g} s"
        elif action == "posicionar_capa":
            layers = list(edit.overlays)
            index = _index(layers, step["capa"], "Capa")
            fields = {"x": "x", "y": "y", "escala": "scale", "inicio": "start", "opacidad": "opacity"}
            values = {target: step[key] for key, target in fields.items() if key in step}
            if not values:
                raise MediaError("Indica qué ajuste de la capa debe cambiar.")
            if "start" in values:
                _range(values["start"], 0, max(0, edit.duration - 1 / edit.fps), "Inicio de la capa")
            previous = layers[index]
            layers[index] = replace(layers[index], **values)
            edit = edit.with_overlays(layers)
            field_labels = {"x": "Posición X", "y": "Posición Y", "scale": "Escala", "start": "Inicio", "opacity": "Opacidad"}
            changes = [_change(field_labels[field], getattr(previous, field), value, "s" if field == "start" else "%")
                       for field, value in values.items()]
            details = f"Capa {index + 1} · {previous.media.path.name}\n   " + "\n   ".join(changes)
        elif action in ("agregar_audio", "ajustar_audio"):
            if (selection_changed and selected_audio and step.get("pista") == "musica"
                    and (prefer_selection or "audio" not in step or
                         (step["audio"] == selected_audio[0] and "clip" not in step and AUDIO_PART_FIELDS.keys() & step.keys()))):
                raise AudioReviewRequired("El recorte cambia la selección de audio. Indica la pista y el segmento "
                                          "del montaje recortado o aplica primero el recorte.")
            edit, details = _audio(edit, step, project.media, selected_audio, prefer_selection)
        elif action == "generar_subtitulos":
            kind = step.get("fuente", "pista" if "audio" in step else "video")
            if ("audio" in step) != (kind == "pista"):
                raise MediaError("Indica qué pista de audio se debe transcribir.")
            source = step["audio"] - 1 if kind == "pista" else "mix" if kind == "mezcla" else None
            available = dict(speech_sources(edit))
            if source not in available:
                raise MediaError("La fuente de voz elegida no contiene audio dentro del montaje.")
            model = SPEECH[step.get("modelo", WHISPER.label.split()[-1].lower())]
            previous = edit.cues
            details = f"{available[source]} · {model.label}"
            if previous:
                affected = "Se reemplaza 1 fila" if len(previous) == 1 else f"Se reemplazan {len(previous)} filas"
                details += (f"\n   {affected} de subtítulos de "
                            f"{_interval(min(cue.start for cue in previous), max(cue.end for cue in previous))}.")
            if tools is not None:
                if not ai_available() or not model.available():
                    raise MediaError(f"Prepara {model.label} en Componentes y dependencias.")
                cues, _ = subtitles_from_audio(tools, edit, None if step.get("idioma", "auto") == "auto"
                                               else step["idioma"], cancel, step_progress, model=model, source=source)
                edit = replace(edit, cues=cues)
                details += f"\n   Filas resultantes {len(cues)}."
        elif action == "estilo_subtitulos":
            if len(step) == 1:
                raise MediaError("Indica un estilo o una altura para los subtítulos.")
            before = edit
            edit = replace(edit, style=step.get("estilo", edit.style),
                           caption_height=_range(step.get("altura", edit.caption_height), 0,
                                                 MAX_CAPTION_HEIGHT, "Altura de subtítulos"))
            changes = []
            if "estilo" in step:
                changes.append(_change("Estilo", before.style, edit.style))
            if "altura" in step:
                changes.append(_change("Altura", before.caption_height, edit.caption_height, "%"))
            details = "\n   ".join(changes)
        edit.validate()
        descriptions.append(f"{label}\n   {details}" if details else label)
        step_progress(100)
    if cancel is not None and cancel.is_set():
        raise Cancelled("Edición cancelada.")
    return replace(project, media=tuple(media), edit=edit), tuple(descriptions)
