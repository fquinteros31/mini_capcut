"""Copias locales persistentes identificadas por el hash de su contenido."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .media import Cancelled, MediaError, publish_output


ASSET_BLOCK_SIZE = 1024 * 1024


def file_signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _hash_stream(source, cancel, *, output=None):
    digest = hashlib.sha256()
    while not cancel.is_set():
        chunk = source.read(ASSET_BLOCK_SIZE)
        if not chunk:
            return digest.hexdigest()
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    raise Cancelled("Verificación del recurso cancelada.")


def matches_content(path, expected, cancel, *, expected_size=None):
    if cancel.is_set():
        raise Cancelled("Verificación del recurso cancelada.")
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise OSError("El recurso debe ser un archivo local sin redirecciones.")
    observed = path.stat()
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        if file_signature(observed) != file_signature(before):
            raise OSError("El archivo cambió antes de la lectura.")
        if not before.st_size or (expected_size is not None and expected_size != before.st_size):
            return False
        digest = _hash_stream(source, cancel)
    if file_signature(before) != file_signature(path.stat()):
        raise OSError("El archivo cambió durante la lectura.")
    return digest == expected


def store_verified_copy(source, root, cancel):
    if root.is_symlink() or root.is_junction():
        raise MediaError("La carpeta de derivados está redirigida.")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix="mvs-derivado-") as folder:
        staged = Path(folder) / "recurso.part"
        with source.open("rb") as original, staged.open("xb") as output:
            before = os.fstat(original.fileno())
            digest = _hash_stream(original, cancel, output=output)
        if file_signature(before) != file_signature(source.stat()):
            raise MediaError("El recorte cambió durante la copia.")
        if not matches_content(staged, digest, cancel, expected_size=before.st_size):
            raise MediaError("No se pudo verificar la copia del recorte.")
        if cancel.is_set():
            raise Cancelled("Guardado del recorte cancelado.")
        target = root / (digest + source.suffix.lower())
        try:
            publish_output(staged, target, False)
        except FileExistsError:
            if not matches_content(target, digest, cancel, expected_size=before.st_size):
                raise MediaError("La copia persistente del recorte está dañada. Restaúrala desde un respaldo.")
        return target
