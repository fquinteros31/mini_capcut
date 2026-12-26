"""Contratos y operaciones del asistente. El modelo solo propone datos."""

import json
import re
from dataclasses import dataclass, replace

from . import ai_runtime
from .ai_runtime import (LANGUAGES, MODES, ai_available, persist_matte, persistent_background,
                         remove_background, speech_sources, subtitles_from_audio)
from .audio_tracks import audio_items
from .media import Cancelled, MediaError
from .models import HUMAN, SPEECH_MODELS, WHISPER
from .overlay_geometry import MAX_TIMELINE_TIME, OverlayLoop
from .render import AudioClip, Overlay
from .sequence import montage
from .subtitles import MAX_CAPTION_HEIGHT, STYLES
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
                                 "inicio": NUMBER}),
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
                            "volumen": sound.volume, "silenciada": sound.muted, "bloqueada": sound.locked}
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


def bind_voice_selection(plan, instruction, selected_block):
    """Resuelve referencias explícitas a la selección con el estado real del editor."""
    refers_to_selection = re.search(
        r"\b(?:esta pista|este audio|(?:la )?pista (?:de audio )?seleccionada|(?:el )?audio seleccionado)\b",
        instruction.casefold())
    if not refers_to_selection or not any(step["accion"] == "generar_subtitulos" for step in plan.operations):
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


def _audio(edit, step, media):
    if step["accion"] == "agregar_audio":
        source = _asset(media, step["medio"])
        if not source.has_audio:
            raise MediaError("El medio elegido no tiene audio.")
        start = _range(step.get("inicio", 0), 0, max(0, edit.duration - 1 / edit.fps), "Inicio de la música")
        origin = _range(step.get("origen", 0), 0, source.duration, "Inicio en el archivo")
        available = min(edit.duration - start, source.duration - origin)
        duration = _range(step.get("duracion", available), 0.001, available + 1e-9, "Duración de la música")
        sound = AudioClip(source, start, duration, origin)
        index = len(edit.audio_tracks)
    elif step["pista"] == "musica":
        if step.keys() & {"clip", "capa"} or not step.keys() & {"volumen", "entrada", "salida", "inicio"}:
            raise MediaError("Indica el volumen, el inicio o los fundidos de la música.")
        if not edit.audio_tracks:
            raise MediaError("Añade música antes de ajustar esa pista.")
        if len(edit.audio_tracks) > 1 and "audio" not in step:
            raise MediaError("Indica qué pista de audio quieres ajustar.")
        index = _index(edit.audio_tracks, step.get("audio", 1), "Audio")
        sound = edit.audio_tracks[index]
        if sound.locked:
            raise MediaError("Desbloquea la pista de audio para cambiar sus ajustes.")
    else:
        if set(step) & {"entrada", "salida", "inicio", "audio"} or "volumen" not in step:
            raise MediaError("En video y capas se puede ajustar el volumen. Los fundidos se aplican a la música.")
        if step["pista"] == "video":
            if "capa" in step:
                raise MediaError("Elige un clip de video para cambiar su volumen.")
            clips = list(edit.clips)
            index = _index(clips, step.get("clip", 1), "Clip")
            clips[index] = replace(clips[index], volume=step["volumen"])
            return edit.with_clips(clips)
        if "clip" in step:
            raise MediaError("Elige una capa para cambiar su volumen.")
        index = _index(edit.overlays, step.get("capa", 1), "Capa")
        layers = list(edit.overlays)
        layers[index] = replace(layers[index], volume=step["volumen"])
        return edit.with_overlays(layers)
    start = _range(step.get("inicio", sound.start), 0, max(0, edit.duration - 1 / edit.fps), "Inicio de la música")
    fades = {}
    for key, field, label in (("entrada", "fade_in", "Fundido de entrada"),
                              ("salida", "fade_out", "Fundido de salida")):
        if key in step:
            fades[field] = _range(step[key], 0, sound.duration, label)
            fades[f"{field}_phase"] = None
    changed = replace(sound, start=start, volume=step.get("volumen", sound.volume), **fades)
    tracks = edit.audio_tracks
    return edit.with_audio_tracks((*tracks[:index], changed, *tracks[index + 1:]))


def _trim(edit, step):
    frames = round(edit.duration * edit.fps)
    first = round(_range(step["inicio"], 0, edit.duration, "Inicio del recorte") * edit.fps)
    last = round(_range(step["fin"], 0, edit.duration, "Fin del recorte") * edit.fps)
    if first >= last:
        raise MediaError("El tramo conservado debe durar al menos un fotograma.")
    if last < frames:
        edit = cut_at_head(edit, last / edit.fps, from_left=False)
    if first:
        edit = cut_at_head(edit, first / edit.fps, from_left=True)
    return edit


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


def evaluate(project, plan, *, tools=None, cancel=None, progress=None, preview=False):
    """Calcula un borrador o ejecuta la IA tras confirmar. Devuelve un proyecto nuevo."""
    edit = project.edit
    if edit is None:
        raise MediaError("Importa un video antes de usar el asistente.")
    edit.validate()
    media = list(project.media)
    descriptions = []
    for i, step in enumerate(plan.operations):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Edición cancelada.")
        action = step["accion"]
        details = ", ".join(f"{key}={value}" for key, value in step.items() if key != "accion")
        names = {
            "recortar": "Conservar el tramo del montaje", "superponer": "Añadir superposición",
            "posicionar_capa": "Ajustar posición de la capa", "quitar_fondo": "Quitar fondo y añadir como capa",
            "agregar_audio": "Añadir una pista de audio", "ajustar_audio": "Ajustar audio",
            "generar_subtitulos": "Generar o sustituir subtítulos con Whisper",
            "estilo_subtitulos": "Aplicar estilo de subtítulos",
            "exportar": "Exportar MP4 (elegirás la ubicación)",
        }
        label = names[action]
        if "medio" in step:
            label += f" · {_asset(project.media, step['medio']).path.name}"
        descriptions.append(f"{label} ({details})" if details else label)

        def step_progress(value):
            if progress:
                progress(round((i * 100 + value) / len(plan.operations)))

        if action == "recortar":
            edit = _trim(edit, step)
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
        elif action == "posicionar_capa":
            layers = list(edit.overlays)
            index = _index(layers, step["capa"], "Capa")
            fields = {"x": "x", "y": "y", "escala": "scale", "inicio": "start", "opacidad": "opacity"}
            values = {target: step[key] for key, target in fields.items() if key in step}
            if not values:
                raise MediaError("Indica qué ajuste de la capa debe cambiar.")
            if "start" in values:
                _range(values["start"], 0, max(0, edit.duration - 1 / edit.fps), "Inicio de la capa")
            layers[index] = replace(layers[index], **values)
            edit = edit.with_overlays(layers)
        elif action in ("agregar_audio", "ajustar_audio"):
            edit = _audio(edit, step, project.media)
        elif action == "generar_subtitulos":
            kind = step.get("fuente", "pista" if "audio" in step else "video")
            if ("audio" in step) != (kind == "pista"):
                raise MediaError("Indica qué pista de audio se debe transcribir.")
            source = step["audio"] - 1 if kind == "pista" else "mix" if kind == "mezcla" else None
            available = dict(speech_sources(edit))
            if source not in available:
                raise MediaError("La fuente de voz elegida no contiene audio dentro del montaje.")
            model = SPEECH[step.get("modelo", WHISPER.label.split()[-1].lower())]
            descriptions[-1] += f" · {available[source]} · {model.label}"
            if tools is not None:
                if not ai_available() or not model.available():
                    raise MediaError(f"Prepara {model.label} en Componentes y dependencias.")
                cues, _ = subtitles_from_audio(tools, edit, None if step.get("idioma", "auto") == "auto"
                                               else step["idioma"], cancel, step_progress, model=model, source=source)
                edit = replace(edit, cues=cues)
        elif action == "estilo_subtitulos":
            if len(step) == 1:
                raise MediaError("Indica un estilo o una altura para los subtítulos.")
            edit = replace(edit, style=step.get("estilo", edit.style),
                           caption_height=_range(step.get("altura", edit.caption_height), 0,
                                                 MAX_CAPTION_HEIGHT, "Altura de subtítulos"))
        edit.validate()
        step_progress(100)
    return replace(project, media=tuple(media), edit=edit), tuple(descriptions)
