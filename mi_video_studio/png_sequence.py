"""Exporta los fotogramas transparentes de un video a una carpeta nueva."""

import json
import math
import os
import struct
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from .managed_assets import file_signature
from .media import Cancelled, MediaError, capture, error_message, log_tail, owned_process, progress_updates, protect_sources
from .project_copy import project_folder

PATTERN = "fotograma-%06d.png"
AUDIO_NAME = "audio.wav"
PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"


@dataclass(frozen=True)
class PngSequence:
    directory: Path
    frames: int
    fps: Fraction
    audio: str | None


def default_rate(media):
    if math.isfinite(media.fps) and media.fps > 0:
        rate = Fraction(media.fps).limit_denominator(1001)
        if rate:
            return rate
    return Fraction(30)


def estimate_sequence(media, fps, include_audio):
    frames = max(1, math.ceil(media.duration * fps))
    # RGBA sin comprimir más una estimación de WAV PCM multicanal.
    audio = math.ceil(media.duration * 48000 * 8 * 2) if include_audio and media.has_audio else 0
    return frames, frames * (media.width * media.height * 4 + 4096) + audio


def _check(cancel):
    if cancel.is_set():
        raise Cancelled("Exportación de secuencia cancelada.")


def _destination(parent, name):
    parent = Path(parent).resolve(strict=True)
    if not parent.is_dir():
        raise MediaError("Selecciona una carpeta de destino disponible.")
    target = project_folder(parent, name)
    if os.path.lexists(target):
        raise MediaError("Ya existe una carpeta o archivo con ese nombre. Elige uno distinto.")
    return target


def _video_frames(tools, media, fps, expected, work, images, cancel, progress):
    args = [tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-n", "-protocol_whitelist", "file,pipe",
            *media.alpha_decoder(), "-threads", "2", "-i", media.path,
            "-map", f"0:{media.video_index}", "-an", "-filter_threads", "1",
            "-vf", f"fps={fps}:start_time=0:eof_action=pass,format=rgba", "-fps_mode", "passthrough",
            "-c:v", "png", "-threads", "1", "-start_number", "1", "-progress", "pipe:1", PATTERN]
    log, stats = work / "error.txt", work / "avance.txt"
    with log.open("wb") as stderr, stats.open("wb") as stdout, stats.open("rb") as updates:
        with owned_process(args, cwd=images, stdout=stdout, stderr=stderr) as process:
            last = 0
            while process.poll() is None:
                if cancel.wait(0.15):
                    raise Cancelled("Exportación de secuencia cancelada.")
                for line in progress_updates(updates):
                    key, _, value = line.strip().partition(b"=")
                    if key == b"frame" and value.strip().isdigit():
                        current = min(88, 88 * int(value) // expected)
                        if current > last:
                            progress(current)
                            last = current
            _check(cancel)
            if process.returncode:
                raise MediaError(error_message(log_tail(log)))


def _verify_frames(folder, media, cancel):
    count = largest = 0
    with os.scandir(folder) as files:
        for item in files:
            _check(cancel)
            name = item.name
            index = name.removeprefix("fotograma-").removesuffix(".png")
            if not index.isascii() or not index.isdigit():
                raise MediaError("FFmpeg produjo un archivo inesperado en la secuencia.")
            number = int(index)
            if number < 1 or name != PATTERN % number or not item.is_file(follow_symlinks=False):
                raise MediaError("La numeración de los fotogramas no es válida.")
            with open(item.path, "rb") as image:
                header = image.read(26)
            if (len(header) != 26 or not header.startswith(PNG_HEADER)
                    or struct.unpack(">IIBB", header[16:]) != (media.width, media.height, 8, 6)):
                raise MediaError(f"El fotograma {name} no conserva las dimensiones y el canal alfa.")
            count += 1
            largest = max(largest, number)
    if count == 0 or count != largest:
        raise MediaError("La secuencia PNG está vacía o le faltan fotogramas.")
    return count


def _audio(tools, media, images, length, cancel):
    target = images / AUDIO_NAME
    capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-n", "-protocol_whitelist", "file,pipe",
             "-i", media.path, "-map", f"0:a:{media.audio_index}", "-vn", "-af", "aresample=first_pts=0,apad",
             "-c:a", "pcm_s16le", "-rf64", "auto", "-t", f"{length:.9f}", target], cancel)
    result = tools.probe(target, cancel)
    if not result.has_audio or result.has_video or abs(result.duration - length) > 0.01:
        raise MediaError("El WAV no cubre el mismo intervalo que la secuencia PNG.")
    return target.name


def _publish_directory(staged, target, cancel):
    for attempt in range(5):
        _check(cancel)
        if os.path.lexists(target):
            raise MediaError("El destino ya existe. Elige otro nombre.")
        try:
            staged.rename(target)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in {5, 32, 33} or attempt == 4:
                raise
            cancel.wait(0.1)


def export_png_sequence(tools, media, parent, name, fps, include_audio, cancel, progress):
    if not media.has_video or not media.alpha or media.still or not math.isfinite(media.duration) or media.duration <= 0:
        raise MediaError("Selecciona un video con transparencia.")
    if not isinstance(fps, Fraction) or fps <= 0:
        raise MediaError("Selecciona una frecuencia de fotogramas válida.")
    _check(cancel)
    target = _destination(parent, name)
    protect_sources(target, (media.path,))
    source = media.path.resolve(strict=True)
    media = replace(media, path=source)
    before = file_signature(source.stat())
    expected, _ = estimate_sequence(media, fps, include_audio)
    with TemporaryDirectory(prefix=".mvs-png-", dir=target.parent) as staging:
        work = Path(staging)
        images = work / "secuencia"
        images.mkdir()
        _video_frames(tools, media, fps, expected, work, images, cancel, progress)
        frames = _verify_frames(images, media, cancel)
        progress(90)
        audio = _audio(tools, media, images, frames / float(fps), cancel) if include_audio and media.has_audio else None
        record = {"version": 1, "formato": "PNG RGBA", "patron": PATTERN, "primer_fotograma": 1,
                  "fotogramas": frames, "ancho": media.width, "alto": media.height,
                  "fps": {"numerador": fps.numerator, "denominador": fps.denominator}, "audio": audio}
        (images / "secuencia.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if file_signature(source.stat()) != before:
            raise MediaError("El video cambió durante la exportación. Vuelve a importarlo.")
        _publish_directory(images, target, cancel)
    progress(100)
    return PngSequence(target, frames, fps, audio)
