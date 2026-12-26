"""Copias transportables de proyectos sin depender de las rutas originales."""

import hashlib
import os
import shutil
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from .media import Cancelled, MediaError
from .projects import Project, referenced_paths, save_project


@dataclass(frozen=True)
class CopyPlan:
    project: Project
    files: tuple[tuple[Path, int, int], ...]
    used: frozenset[Path]
    auxiliary: tuple[Path, ...]

    def selected(self, only_used, include_text):
        return tuple(entry for entry in self.files if
                     (include_text if entry[0] in self.auxiliary else not only_used or entry[0] in self.used))


def _check(cancel):
    if cancel.is_set():
        raise Cancelled("Copia del proyecto cancelada.")


def plan_copy(project, cancel):
    used = frozenset(referenced_paths(project.edit))
    paths = dict.fromkeys(m.path for m in project.media)
    if not used.issubset(paths):
        raise MediaError("Faltan medios del montaje en la biblioteca del proyecto.")
    auxiliary = tuple(dict.fromkeys(p for p in project.sources if p not in paths and
                                    p.suffix.lower() in {".srt", ".vtt", ".ass", ".txt"}))
    files = []
    for path in (*paths, *auxiliary):
        _check(cancel)
        try:
            info = path.stat()
            if not path.is_file():
                raise OSError
            files.append((path, info.st_size, info.st_mtime_ns))
        except OSError:
            files.append((path, -1, 0))
    return CopyPlan(project, tuple(files), used, auxiliary)


def project_folder(directory, name):
    name = name.strip()
    if (not name or name.endswith(".") or not name.isprintable() or PureWindowsPath(name).is_reserved()
            or any(c in name for c in '<>:"/\\|?*')):
        raise MediaError("Escribe un nombre de carpeta válido y sin barras.")
    return Path(directory) / name


def copy_verified(source, destination, size, modified, cancel, advance, *, expected_hash=None):
    def digest(handle, output=None):
        checksum = hashlib.sha256()
        count = 0
        while True:
            _check(cancel)
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            if output is not None:
                output.write(chunk)
            checksum.update(chunk)
            count += len(chunk)
            advance(len(chunk))
        return checksum.digest(), count

    with source.open("rb") as original, destination.open("xb") as output:
        checksum, count = digest(original, output)
        output.flush()
        os.fsync(output.fileno())
    if count != size or source.stat().st_mtime_ns != modified:
        raise MediaError(f"El archivo cambió durante la preparación. Vuelve a copiar {source.name}.")
    if expected_hash is not None and checksum.hex() != expected_hash:
        raise MediaError(f"El contenido de {source.name} no coincide con su SHA-256.")
    with destination.open("rb") as copied:
        if digest(copied) != (checksum, count):
            raise MediaError(f"No se pudo verificar la copia de {source.name}.")


def copy_project(plan, directory, name, cancel, progress, *, only_used=False, include_text=False):
    _check(cancel)
    parent = Path(directory).resolve(strict=True)
    target = project_folder(parent, name)
    if os.path.lexists(target):
        raise MediaError("Ya existe una carpeta o archivo con ese nombre. Elige otro nombre.")
    entries = plan.selected(only_used, include_text)
    if not entries:
        raise MediaError("Elige al menos un archivo para copiar.")
    for path, size, _ in entries:
        if size < 0:
            raise MediaError(f"No está disponible el archivo {path}.")
    total = sum(size for _, size, _ in entries)
    if shutil.disk_usage(parent).free < total:
        raise MediaError("No hay espacio suficiente para los medios. Elige otra carpeta o copia solo el montaje.")
    completed = 0
    last = -1

    def advance(amount):
        nonlocal completed, last
        completed += amount
        value = min(99, int(99 * completed / max(1, 2 * total)))
        if value != last:
            progress(value)
            last = value

    with TemporaryDirectory(prefix=".mvs-copia-", dir=parent) as staging:
        folder = Path(staging) / "proyecto"
        media = folder / "Medios"
        media.mkdir(parents=True)
        copied = {}
        names = set()
        for source, size, modified in entries:
            _check(cancel)
            filename = source.name
            number = 2
            while filename.casefold() in names:
                filename = f"{source.stem} ({number}){source.suffix}"
                number += 1
            names.add(filename.casefold())
            destination = media / filename
            copy_verified(source, destination, size, modified, cancel, advance)
            copied[source] = destination
        project = replace(plan.project, media=tuple(m for m in plan.project.media if m.path in copied),
                          sources=plan.auxiliary if include_text else ())
        manifest = folder / (target.name + ".mvs")
        save_project(manifest, project, copied_paths=copied)
        _check(cancel)
        if os.path.lexists(target):
            raise MediaError("El destino ya existe. Elige otro nombre.")
        folder.rename(target)
    progress(100)
    return target / manifest.name
