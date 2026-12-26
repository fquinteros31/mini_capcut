"""Instalación local y verificable de los componentes esenciales."""

import hashlib
import logging
import os
import zipfile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from uuid import uuid4

from .media import Cancelled, MediaError, Tools, capture, managed_ffmpeg_paths

LOG = logging.getLogger(__name__)
VERSION = "9.1"
ARCHIVE = f"ffmpeg-{VERSION}-essentials_build"
URL = f"https://github.com/GyanD/codexffmpeg/releases/download/{VERSION}/{ARCHIVE}.zip"
SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"


def verify_ffmpeg(tools, cancel):
    from .component_catalog import ComponentStatus, record_result
    try:
        versions = []
        for binary in (tools.ffmpeg, tools.ffprobe):
            output = capture([binary, "-version"], cancel).splitlines()
            if not output:
                raise MediaError(f"No se pudo leer la versión de {binary.name}.")
            versions.append(output[0].split(" Copyright")[0])
        has_ass = tools.verify(cancel)
        message = f"{versions[0]}\n{versions[1]}\n" + (
            "Codificación, decodificación y subtítulos ASS comprobados."
            if has_ass else "Codificación y decodificación correctas. Falta el filtro ASS para subtítulos."
        )
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        try:
            record_result("ffmpeg", ComponentStatus.DAMAGED, str(error), tools=tools,
                          location=tools.ffmpeg.parent)
        except OSError as state_error:
            LOG.warning("No se pudo guardar la última prueba de FFmpeg: %s", state_error)
        raise
    try:
        record_result("ffmpeg", ComponentStatus.VERIFIED, message, tools=tools, location=tools.ffmpeg.parent)
    except OSError as error:
        LOG.warning("No se pudo guardar la última prueba de FFmpeg: %s", error)
    return message


@contextmanager
def component_lock(path, label):
    from msvcrt import LK_NBLCK, locking

    with path.open("a+b") as file:
        try:
            locking(file.fileno(), LK_NBLCK, 1)
        except OSError as error:
            raise MediaError(f"Otra instancia está preparando {label}. Vuelve a intentarlo cuando termine.") from error
        yield


def install_ffmpeg(cancel, progress, *, repair=False):
    from .component_catalog import (ComponentStatus, component_lock, ensure_free_space, get_component,
                                    record_result)
    if os.name != "nt" or os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() != "AMD64":
        raise MediaError("Esta descarga corresponde a Windows x64.")
    destination, backup = managed_ffmpeg_paths()
    root = destination.parent
    root.mkdir(parents=True, exist_ok=True)
    with component_lock("ffmpeg", "FFmpeg", root=root):
        if not repair and (destination.exists() or backup.exists()):
            raise MediaError("Ya existe una copia administrada. Usa Reparar FFmpeg en Componentes y dependencias.")
        ensure_free_space(root, get_component("ffmpeg").required_bytes, "FFmpeg y FFprobe")
        with TemporaryDirectory(dir=root, prefix="staging-ffmpeg-") as temporary:
            package = _stage_ffmpeg(Path(temporary), cancel, progress)
            if cancel.is_set():
                raise Cancelled("Instalación cancelada.")
            if destination.exists():
                if backup.exists():
                    backup.rename(root / f"ffmpeg-respaldo-{uuid4().hex[:12]}")
                destination.rename(backup)
            try:
                package.rename(destination)
            except OSError:
                if backup.exists() and not destination.exists():
                    backup.rename(destination)
                raise
    progress(100)
    bin_dir = destination.resolve() / "bin"
    result = Tools(bin_dir / "ffmpeg.exe", bin_dir / "ffprobe.exe")
    try:
        record_result("ffmpeg", ComponentStatus.VERIFIED, "Paquete FFmpeg activo y verificado.",
                      tools=result, location=bin_dir)
    except OSError as error:
        LOG.warning("No se pudo guardar la última prueba de FFmpeg: %s", error)
    return result


def _stage_ffmpeg(directory, cancel, progress):
    downloaded = directory / "ffmpeg.zip"
    digest = hashlib.sha256()
    if cancel.is_set():
        raise Cancelled("Descarga cancelada.")
    with urlopen(URL, timeout=15) as response, downloaded.open("wb") as archive:
        received = 0
        total = int(response.headers.get("Content-Length", "0"))
        while chunk := response.read(256 * 1024):
            if cancel.is_set():
                raise Cancelled("Descarga cancelada.")
            received += len(chunk)
            if received > 160 * 1024 * 1024:
                raise MediaError("La descarga excede el tamaño previsto.")
            archive.write(chunk)
            digest.update(chunk)
            if total:
                progress(min(90, round(received * 90 / total)))
    if digest.hexdigest() != SHA256:
        raise MediaError("El archivo descargado no coincide con el SHA-256 publicado.")

    package = directory / "package"
    (package / "bin").mkdir(parents=True)
    with zipfile.ZipFile(downloaded) as source:
        for name in ("bin/ffmpeg.exe", "bin/ffprobe.exe", "LICENSE", "README.txt"):
            with source.open(f"{ARCHIVE}/{name}") as entry, (package / name).open("wb") as target:
                while chunk := entry.read(256 * 1024):
                    if cancel.is_set():
                        raise Cancelled("Instalación cancelada.")
                    target.write(chunk)
    progress(94)
    tools = Tools.detect(package / "bin")
    if tools is None or not tools.verify(cancel):
        raise MediaError("El paquete no superó la prueba de codificación con subtítulos.")
    return package
