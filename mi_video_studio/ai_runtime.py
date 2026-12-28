"""Coordina el proceso de IA aislado y valida sus resultados."""

import hashlib
import json
import logging
import math
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .audio_tracks import audio_track_name
from .composition import extract_primary_voice
from .media import (Cancelled, MediaError, capture, components_root, error_message, log_tail, owned_process,
                    progress_updates, protect_sources, publish_output)
from .managed_assets import file_signature, store_verified_copy
from .matte_settings import DEFAULT_MATTE_SETTINGS, MATTE_SAMPLE_SECONDS, MatteSettings
from .models import HUMAN, WHISPER, check_model
from .overlay_geometry import overlay_span
from .render import extract_edit_voice
from .speech import MAX_ALIGNMENT, MIN_ALIGNMENT
from .subtitles import Cue, Word, format_time

APP_ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger(__name__)
LANGUAGES = {"Automático": None, "Español": "es", "Inglés": "en", "Portugués": "pt"}
MODES = {"Rápido": (480, 24, 36), "Equilibrado": (720, 30, 30), "Alta calidad": (1080, 60, 24)}


def ai_python():
    return components_root() / "ai" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def packaged_worker():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "components" / "ai-runtime" / "MiVideoStudioAI.exe"
    return None


def ai_available():
    try:
        worker = packaged_worker()
        if worker is not None:
            return worker.is_file()
        python = ai_python()
        libraries = python.parent.parent / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
        return python.is_file() and all((libraries / name).is_dir() for name in ("faster_whisper", "onnxruntime", "PIL"))
    except OSError:
        return False


def _ai_location():
    worker = packaged_worker()
    if worker is not None and worker.is_file():
        return worker.parent
    return ai_python().parent.parent


def install_ai(cancel, progress):
    from .component_catalog import ComponentStatus, component_lock, ensure_free_space, get_component, record_result
    if getattr(sys, "frozen", False):
        raise MediaError("Esta compilación requiere un entorno de IA externo preparado para la aplicación.")
    python = ai_python()
    root = python.parent.parent
    root.parent.mkdir(parents=True, exist_ok=True)
    with component_lock("ia", "Motor de IA local", root=root.parent):
        ensure_free_space(root.parent, get_component("ia").required_bytes, "Motor de IA local")
        base = sys._base_executable
        if not python.is_file():
            capture([base, "-m", "venv", "--without-pip", root], cancel)
        progress(10)
        with TemporaryDirectory(dir=root.parent, prefix="pip-") as work:
            env = dict(os.environ, TMP=work, TEMP=work, TMPDIR=work)
            capture([base, "-m", "pip", "--python", root, "--isolated", "--disable-pip-version-check",
                     "--no-cache-dir", "install", "--retries", "1", "--timeout", "20",
                     "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
                     "-r", APP_ROOT / "requirements-ai.txt"], cancel, env=env)
        message = verify_ai(cancel, progress)
        try:
            record_result("ia", ComponentStatus.VERIFIED, message, location=_ai_location())
        except OSError as error:
            LOG.warning("No se pudo guardar la última prueba del motor de IA: %s", error)
        return message


def verify_ai(cancel, progress):
    from .component_catalog import ComponentStatus, record_result
    try:
        message = _run({"operation": "verify"}, cancel, progress)["message"]
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        try:
            record_result("ia", ComponentStatus.DAMAGED, str(error), location=_ai_location())
        except OSError as state_error:
            LOG.warning("No se pudo guardar la última prueba del motor de IA: %s", state_error)
        raise
    try:
        record_result("ia", ComponentStatus.VERIFIED, message, location=_ai_location())
    except OSError as error:
        LOG.warning("No se pudo guardar la última prueba del motor de IA: %s", error)
    return message


def speech_sources(edit):
    duration = edit.duration
    primary = any(clip.media.has_audio for clip in edit.clips)
    sources = [(None, "Audio del video principal")] if primary else []
    audible = any(clip.media.has_audio and clip.volume for clip in edit.clips)
    for index, track in enumerate(edit.audio_tracks):
        if any(clip.start < duration for clip in track.clips):
            sources.append((index, f"Pista {index + 1} · {audio_track_name(track, index)}"))
            audible |= not track.muted and track.volume > 0
    audible |= any(layer.media.has_audio and layer.volume > 0 and overlay_span(layer, duration) > 0
                   for layer in edit.overlays)
    if audible:
        sources.append(("mix", "Mezcla completa"))
    return sources


def alignment_bounds(duration, start, end, *, long_alignment=False):
    if not 0 <= start < end <= duration:
        raise MediaError("El fin debe ser posterior al inicio y quedar dentro del montaje.")
    length = end - start
    if not long_alignment and not MIN_ALIGNMENT - 1e-9 <= length <= MAX_ALIGNMENT + 1e-9:
        raise MediaError("Selecciona un tramo de entre 0,1 y 29,5 segundos.")
    if long_alignment and length < MIN_ALIGNMENT - 1e-9:
        raise MediaError("Selecciona al menos 0,1 segundos de audio.")
    return start, end


def subtitles_from_audio(tools, edit, language, cancel, progress, *, transcript=None, model=WHISPER, source=None,
                         fragment=None, long_alignment=False):
    if source is None and not any(clip.media.has_audio for clip in edit.clips):
        raise MediaError("Añade al menos un clip con voz a la pista de video.")
    replace(edit, overlay=None, extra_overlays=(), sound=None, extra_audio=()).validate()
    if transcript is not None:
        if not transcript.strip():
            raise MediaError("Ingresa la transcripción del tramo.")
        start, end = fragment if fragment is not None else (0, edit.duration)
        bounds = alignment_bounds(edit.duration, start, end, long_alignment=long_alignment)
        long_alignment = long_alignment and end - start > MAX_ALIGNMENT + 1e-9
    elif fragment is not None or long_alignment:
        raise MediaError("La selección por tramo requiere una transcripción.")
    if cancel.is_set():
        raise Cancelled("Procesamiento de voz cancelado.")
    directory = check_model(model, cancel)
    with TemporaryDirectory(prefix="mvs-voice-") as work:
        audio = Path(work) / "audio.wav"
        if fragment is not None:
            extract_edit_voice(tools, edit, source, audio, cancel, fragment=bounds)
        elif source is None:
            extract_primary_voice(tools, edit.clips, edit.fps, audio, cancel)
        else:
            extract_edit_voice(tools, edit, source, audio, cancel)
        progress(10)
        request = {"operation": "speech", "audio": str(audio), "model": str(directory),
                   "language": language, "transcript": transcript}
        if long_alignment:
            request["long_alignment"] = True
        result = _run(request, cancel, progress)
    if long_alignment and "review_interval" in result:
        message = result["message"]
        if result["review_interval"] is not None:
            start, end = result["review_interval"]
            origin = bounds[0]
            message += f" Revisa el tramo entre {format_time(origin + start)} y {format_time(origin + end)}."
        return (), message
    cues = tuple(Cue(cue["start"], cue["end"], cue["text"], tuple(Word(**word) for word in cue["words"]))
                 for cue in result["cues"])
    if fragment is not None:
        start, end = bounds
        def project_time(time):
            return min(end, start + time)

        cues = tuple(replace(cue, start=project_time(cue.start), end=project_time(cue.end),
                             words=tuple(replace(word, start=project_time(word.start), end=project_time(word.end))
                                         for word in cue.words if project_time(word.start) < end))
                     for cue in cues if project_time(cue.start) < end)
        if not cues:
            raise MediaError("No quedaron subtítulos dentro del tramo elegido.")
    return cues, result["message"]


def background_cache():
    return components_root().parent / ".cache" / "backgrounds"


def derived_media_root():
    return components_root().parent / ".derived"


def persistent_background(tools, media, mode, cancel, progress):
    matte = remove_background(tools, media, mode, cancel, lambda value: progress(round(value * 0.95)))
    result = persist_matte(tools, matte, cancel)
    progress(100)
    return result


def persist_matte(tools, matte, cancel):
    stored = store_verified_copy(matte.path, derived_media_root(), cancel)
    return tools.probe(stored, cancel)


def remove_background(tools, media, mode, cancel, progress, *, settings=DEFAULT_MATTE_SETTINGS):
    return _background(tools, media, mode, cancel, progress, settings)


def preview_background(tools, media, mode, settings, start, target, cancel, progress):
    if type(start) not in (int, float) or not math.isfinite(start) or not 0 <= start < media.duration:
        raise MediaError("Selecciona un inicio de prueba dentro del video.")
    target = Path(target).resolve()
    protect_sources(target, (media.path,))
    if target.suffix.lower() != ".webm" or target.exists():
        raise MediaError("La prueba necesita un archivo WebM temporal nuevo.")
    return _background(tools, media, mode, cancel, progress, settings, (start, target))


def _background(tools, media, mode, cancel, progress, settings, sample=None):
    if not media.has_video or media.still:
        raise MediaError("Selecciona un video para quitar su fondo.")
    if not isinstance(settings, MatteSettings) or mode not in MODES:
        raise MediaError("Revisa el modo y los ajustes del recorte.")
    edge, fps_limit, quality = MODES[mode]
    model = check_model(HUMAN, cancel) / HUMAN.files[-1].name
    source_stat = media.path.stat()
    factor = min(1, edge / min(media.width, media.height))
    width, height = (max(2, round(side * factor / 2) * 2) for side in (media.width, media.height))
    fps = min(media.fps or fps_limit, fps_limit)
    start, duration = (sample[0], min(MATTE_SAMPLE_SECONDS, media.duration - sample[0])) if sample else (0, media.duration)

    def valid(candidate):
        return (candidate.alpha and candidate.has_audio == media.has_audio
                and (candidate.width, candidate.height) == (width, height)
                and abs(candidate.duration - duration) <= max(0.15, 2 / fps))

    def check_source():
        if cancel.is_set():
            raise Cancelled("Procesamiento de fondo cancelado.")
        if file_signature(source_stat) != file_signature(media.path.stat()):
            raise MediaError("El video cambió durante el procesamiento. Vuelve a importarlo.")

    if sample is None:
        # Los WebM de la caché anterior podían contener cualquier flujo de la fuente.
        key = f"matte-v3:{HUMAN.revision}:{edge}:{fps_limit}:{quality}:audio:{media.audio_index}"
        if settings != DEFAULT_MATTE_SETTINGS:
            key += f":mask:{settings.edge_smoothing}:{settings.stabilization}"
        digest = hashlib.sha256(key.encode("ascii"))
        with media.path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                if cancel.is_set():
                    raise Cancelled("Procesamiento de fondo cancelado.")
                digest.update(chunk)
        check_source()
        cache = background_cache()
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / f"{digest.hexdigest()}.webm"
        if target.is_file():
            try:
                candidate = tools.probe(target, cancel)
            except Cancelled:
                raise
            except (MediaError, OSError):
                candidate = None
            check_source()
            if candidate is not None and valid(candidate):
                progress(100)
                return candidate
    else:
        target = sample[1]
    check_source()
    record = asdict(media) | {"path": str(media.path), "ffmpeg": str(tools.ffmpeg), "model": str(model),
                              "width": width, "height": height, "fps": fps, "quality": quality,
                              "operation": "background", "mask": asdict(settings), "duration": duration}
    if sample is not None:
        record["sample_start"] = start
    with TemporaryDirectory(dir=target.parent, prefix="render-") as work:
        output = Path(work) / "output.webm"
        _run(record | {"output": str(output)}, cancel, lambda value: progress(min(value, 98)))
        info = tools.probe(output, cancel)
        check_source()
        if not valid(info):
            raise MediaError("El recorte no conservó la transparencia, la duración o el audio esperado.")
        if cancel.is_set():
            raise Cancelled("Procesamiento de fondo cancelado.")
        if sample is None:
            output.replace(target)
        else:
            publish_output(output, target, False)
    progress(100)
    return replace(info, path=target.resolve())


def save_transparent(media, destination, overwrite, cancel, progress):
    target = Path(destination).resolve()
    if not media.alpha or media.path.suffix.lower() != ".webm" or target.suffix.lower() != ".webm":
        raise MediaError("Selecciona un video WebM con transparencia y guarda con extensión .webm.")
    protect_sources(target, (media.path,))
    if target.exists() and not overwrite:
        raise MediaError("El archivo de destino ya existe.")
    total = media.path.stat().st_size
    with TemporaryDirectory(dir=target.parent, prefix="mvs-alpha-") as temporary:
        stage = Path(temporary) / "output.webm"
        with media.path.open("rb") as source, stage.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                if cancel.is_set():
                    raise Cancelled("Exportación cancelada.")
                output.write(chunk)
                progress(min(99, round(output.tell() * 100 / total)))
        if cancel.is_set():
            raise Cancelled("Exportación cancelada.")
        if stage.stat().st_size != total:
            raise MediaError("El archivo original cambió durante la exportación.")
        publish_output(stage, target, overwrite)
    progress(100)
    return target


AI_CANCEL_GRACE = 5


@contextmanager
def _worker_directory():
    temporary = TemporaryDirectory(prefix="mvs-ai-")
    try:
        yield Path(temporary.name)
    finally:
        # Windows puede retener un descriptor de los registros tras detener el último proceso.
        deadline = time.monotonic() + 2
        while True:
            try:
                temporary.cleanup()
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) != 32 or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)


def _run(payload, cancel, progress):
    if cancel.is_set():
        raise Cancelled("Operación cancelada.")
    if not ai_available():
        raise MediaError("Instala el entorno de IA desde Componentes y dependencias.")
    with _worker_directory() as work:
        (work / "request.json").write_text(json.dumps(payload), encoding="utf-8")
        log = work / "error.txt"
        stats = work / "progress.txt"
        worker = packaged_worker()
        args = [worker, work] if worker else [ai_python(), "-s", "-u", "-m", "mi_video_studio.ai_worker", work]
        env = dict(os.environ, HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", PYTHONIOENCODING="utf-8",
                   MVS_OWNED_WORKER="1")
        env.pop("PYTHONPATH", None)
        with log.open("wb") as stderr, stats.open("wb") as stdout, stats.open("rb") as updates:
            with owned_process(args, cwd=worker.parent if worker else APP_ROOT, env=env,
                               stdout=stdout, stderr=stderr) as process:
                (work / "ready").touch()
                stopped = None
                while process.poll() is None:
                    time.sleep(0.12)
                    if cancel.is_set():
                        if stopped is None:
                            stopped = time.monotonic()
                            (work / "cancel").touch()
                        elif time.monotonic() - stopped > AI_CANCEL_GRACE:
                            break
                    for line in progress_updates(updates):
                        if line.strip().isdigit():
                            progress(min(99, int(line.strip())))
                status = process.poll()
        if cancel.is_set():
            raise Cancelled("Operación cancelada.")
        if status:
            raise MediaError(error_message(log_tail(log)))
        response = json.loads((work / "result.json").read_text(encoding="utf-8"))
    progress(100)
    return response
