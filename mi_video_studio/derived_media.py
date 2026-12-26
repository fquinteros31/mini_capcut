"""Fotogramas congelados y clips invertidos guardados como derivados persistentes."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from .managed_assets import file_signature, store_verified_copy
from .media import Cancelled, MediaError, capture


REVERSE_MEMORY_BUDGET = 128 * 1024 * 1024
REVERSE_FPS_FALLBACK = 30.0


def _check(cancel, message):
    if cancel.is_set():
        raise Cancelled(message)


def _report(progress, value):
    if progress is not None:
        progress(value)


def _derived_root(root):
    if root is not None:
        return Path(root)
    from . import ai_runtime

    return ai_runtime.derived_media_root()


def _resolve_source(media):
    try:
        return media.path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise MediaError(f"No se pudo abrir el medio original. Archivo: {media.path.name}") from error


def freeze_frame(tools, media, source_time, cancel, *, root=None, progress=None):
    """Extrae un fotograma del video original y lo conserva en el almacén derivado."""
    if not media.has_video or media.still:
        raise MediaError("Selecciona un video para congelar un fotograma.")
    if (type(source_time) not in (int, float) or not math.isfinite(source_time)
            or not 0 <= source_time < media.duration):
        raise MediaError("Elige un instante dentro del video original.")
    _check(cancel, "Extracción del fotograma cancelada.")
    _report(progress, 5)
    _check(cancel, "Extracción del fotograma cancelada.")
    source = _resolve_source(media)
    try:
        before = file_signature(source.stat())
    except OSError as error:
        raise MediaError("No se pudo leer el video original.") from error
    with TemporaryDirectory(prefix="mvs-congelado-") as directory:
        staged = Path(directory) / "fotograma.png"
        args = [tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", "-protocol_whitelist", "file,pipe",
                *media.alpha_decoder(), "-threads", "2", "-ss", f"{source_time:.6f}", "-i", source,
                "-map", f"0:{media.video_index}", "-frames:v", "1", "-an",
                "-pix_fmt", "rgba" if media.alpha else "rgb24", "-threads", "1", "-update", "1", staged]
        capture(args, cancel)
        _check(cancel, "Extracción del fotograma cancelada.")
        if not staged.is_file() or not staged.stat().st_size:
            raise MediaError("No se pudo extraer el fotograma elegido.")
        try:
            changed = file_signature(source.stat()) != before
        except OSError as error:
            raise MediaError("El video original cambió durante la extracción.") from error
        if changed:
            raise MediaError("El video cambió mientras se extraía el fotograma. Vuelve a importarlo.")
        _report(progress, 55)
        _check(cancel, "Extracción del fotograma cancelada.")
        stored = store_verified_copy(staged, _derived_root(root), cancel)
    _check(cancel, "Extracción del fotograma cancelada.")
    try:
        result = tools.probe(stored, cancel)
    except Cancelled:
        raise
    except (OSError, MediaError, ValueError) as error:
        raise MediaError("La imagen derivada del fotograma no se pudo verificar.") from error
    if not result.still or not result.has_video or not result.width or not result.height or result.has_audio:
        raise MediaError("La imagen derivada del fotograma no es válida.")
    _report(progress, 100)
    return result


def reverse_chunk_frames(media, memory_budget=REVERSE_MEMORY_BUDGET):
    """Fotogramas máximos por fragmento según el presupuesto de memoria indicado."""
    if type(memory_budget) not in (int, float) or not math.isfinite(memory_budget) or memory_budget <= 0:
        raise ValueError("El presupuesto de memoria debe ser un número positivo.")
    bytes_per_frame = max(1, int(media.width) * int(media.height) * 2)
    return max(1, int(memory_budget // bytes_per_frame))


def reverse_chunk_seconds(media, memory_budget=REVERSE_MEMORY_BUDGET):
    fps = media.fps if math.isfinite(media.fps) and media.fps > 0 else REVERSE_FPS_FALLBACK
    return reverse_chunk_frames(media, memory_budget) / fps


def _reverse_chunk(tools, media, source, start, length, include_audio, target, cancel):
    args = [tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", "-protocol_whitelist", "file,pipe",
            *media.alpha_decoder(), "-threads", "2", "-ss", f"{start:.6f}", "-t", f"{length:.6f}", "-i", source,
            "-map", f"0:{media.video_index}", "-vf", "reverse,setpts=PTS-STARTPTS"]
    if media.alpha:
        args.extend(["-c:v", "ffv1", "-pix_fmt", "yuva420p"])
    else:
        pixel_format = "yuv444p" if media.width % 2 or media.height % 2 else "yuv420p"
        args.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", pixel_format])
    if include_audio:
        args.extend(["-map", f"0:a:{media.audio_index}", "-af", "areverse,asetpts=PTS-STARTPTS",
                     "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"])
    else:
        args.append("-an")
    args.extend(["-sn", target])
    capture(args, cancel)


def reverse_media(tools, media, start, end, cancel, *, reverse_audio=True, root=None,
                  progress=None, memory_budget=REVERSE_MEMORY_BUDGET):
    """Invierte solo el tramo indicado en fragmentos acotados y guarda un derivado persistente."""
    if not media.has_video or media.still:
        raise MediaError("Selecciona un video para invertir.")
    if type(reverse_audio) is not bool:
        raise MediaError("Elige si quieres invertir el audio o silenciar el clip.")
    if (type(start) not in (int, float) or type(end) not in (int, float)
            or not math.isfinite(start) or not math.isfinite(end)
            or not 0 <= start < end <= media.duration + 1e-6):
        raise MediaError("Elige un tramo válido dentro del video original.")
    end = min(float(end), media.duration)
    if end <= start:
        raise MediaError("Elige un tramo válido dentro del video original.")
    _check(cancel, "Inversión del clip cancelada.")
    _report(progress, 2)
    _check(cancel, "Inversión del clip cancelada.")
    source = _resolve_source(media)
    try:
        before = file_signature(source.stat())
    except OSError as error:
        raise MediaError("No se pudo leer el video original.") from error
    duration = end - start
    fps = media.fps if math.isfinite(media.fps) and media.fps > 0 else REVERSE_FPS_FALLBACK
    chunk_seconds = reverse_chunk_seconds(media, memory_budget)
    count = max(1, math.ceil(duration / chunk_seconds - 1e-9))
    include_audio = bool(reverse_audio and media.has_audio)
    with TemporaryDirectory(prefix="mvs-invertido-") as directory:
        work = Path(directory)
        parts = []
        for done in range(count):
            _check(cancel, "Inversión del clip cancelada.")
            index = count - 1 - done
            chunk_start = start + index * chunk_seconds
            chunk_end = min(end, start + (index + 1) * chunk_seconds)
            length = chunk_end - chunk_start
            if length <= 1e-6:
                continue
            part = work / f"parte-{done:06d}.mkv"
            _reverse_chunk(tools, media, source, chunk_start, length, include_audio, part, cancel)
            parts.append(part)
            _report(progress, 4 + int(84 * (done + 1) / count))
            _check(cancel, "Inversión del clip cancelada.")
        if not parts:
            raise MediaError("No se pudo preparar ningún fragmento del clip invertido.")
        listing = work / "lista.txt"
        listing.write_text("".join(f"file '{part.name}'\n" for part in parts), encoding="ascii")
        final = work / "invertido.mkv"
        capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y",
                 "-f", "concat", "-safe", "0", "-i", listing.name, "-c", "copy", final.name],
                cancel, cwd=work)
        _check(cancel, "Inversión del clip cancelada.")
        try:
            changed = file_signature(source.stat()) != before
        except OSError as error:
            raise MediaError("El video original cambió durante la inversión.") from error
        if changed:
            raise MediaError("El video cambió durante la inversión. Vuelve a importarlo.")
        _report(progress, 92)
        _check(cancel, "Inversión del clip cancelada.")
        stored = store_verified_copy(final, _derived_root(root), cancel)
    _check(cancel, "Inversión del clip cancelada.")
    try:
        result = tools.probe(stored, cancel)
    except Cancelled:
        raise
    except (OSError, MediaError, ValueError) as error:
        raise MediaError("El clip invertido no se pudo verificar.") from error
    tolerance = max(0.15, 2.0 / fps)
    if (not result.has_video or result.width != media.width or result.height != media.height
            or abs(result.duration - duration) > tolerance or result.has_audio != include_audio):
        raise MediaError("El clip invertido no conserva las dimensiones, la duración o el audio esperados.")
    _report(progress, 100)
    return result
