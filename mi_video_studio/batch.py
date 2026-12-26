"""Exportación secuencial de proyectos guardados."""

from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PureWindowsPath

from .export_review import review_export
from .media import Cancelled, MediaError, protect_sources, validate_mp4_name
from .projects import MissingMedia, load_project
from .render import export_mp4


class BatchState(Enum):
    PENDING = auto()
    CHECKING = auto()
    READY = auto()
    EXPORTING = auto()
    EXPORTED = auto()
    FAILED = auto()
    CANCELLED = auto()


@dataclass(frozen=True)
class BatchEntry:
    project: Path
    output: Path


def plan_batch(projects, directory):
    folder = Path(directory).resolve()
    if not folder.is_dir():
        raise MediaError("Selecciona una carpeta de destino que exista.")
    reserved = {entry.name.casefold() for entry in folder.iterdir()}
    entries = []
    for project in dict.fromkeys(Path(path).resolve() for path in projects):
        stem = project.stem
        if PureWindowsPath(f"{stem}.mp4").is_reserved():
            stem = f"Proyecto {stem}"
        name = f"{stem}.mp4"
        number = 2
        while name.casefold() in reserved:
            name = f"{stem} ({number}).mp4"
            number += 1
        reserved.add(name.casefold())
        entries.append(BatchEntry(project, folder / name))
    return tuple(entries)


def export_batch(tools, entries, encoder, cancel, progress, report, *, sample=False):
    states = [BatchState.PENDING] * len(entries)
    if not entries:
        return tuple(states)

    def update(index, state, detail=""):
        states[index] = state
        report(index, state, detail)

    inspected = {}

    def probe(path, cancel):
        info = path.stat()
        stamp = (info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)
        cached = inspected.get(path)
        if cached is None or cached[0] != stamp:
            cached = stamp, tools.probe(path, cancel)
            inspected[path] = cached
        return cached[1]

    prepared = []
    try:
        # Abre todos los proyectos antes de escribir salidas. Un MP4 del lote
        # no puede pasar accidentalmente por un medio faltante de otro proyecto.
        for index, entry in enumerate(entries):
            if cancel.is_set():
                raise Cancelled("Lote cancelado.")
            update(index, BatchState.CHECKING)
            try:
                project = load_project(entry.project, tools, cancel, lambda _: None, probe=probe)
                if project.edit is None:
                    raise MediaError("El proyecto no contiene un montaje.")
                validate_mp4_name(entry.output)
                protect_sources(entry.output, (*project.sources, *(media.path for media in project.media)))
                issues = review_export(tools, project.edit, cancel, sample=sample,
                                       inspected={media.path: media for media in project.media})
                detail = "\n".join(("Error · " if issue.blocking else "Aviso · ") + issue.message for issue in issues)
                if any(issue.blocking for issue in issues):
                    raise MediaError(detail)
            except Cancelled:
                raise
            except MissingMedia as error:
                names = ", ".join(path.name for path in error.paths[:3])
                suffix = "…" if len(error.paths) > 3 else ""
                update(index, BatchState.FAILED, f"{error} {names}{suffix}")
            except (MediaError, OSError) as error:
                update(index, BatchState.FAILED, str(error))
            else:
                prepared.append((index, project.edit, detail))
                update(index, BatchState.READY, detail)
            progress(round(10 * (index + 1) / len(entries)))

        for position, (index, edit, detail) in enumerate(prepared):
            if cancel.is_set():
                raise Cancelled("Lote cancelado.")
            entry = entries[index]
            update(index, BatchState.EXPORTING, detail)

            def render_progress(value):
                progress(round(10 + 90 * (position + value / 100) / len(prepared)))

            try:
                export_mp4(tools, edit, entry.output, cancel, render_progress, encoder=encoder)
            except Cancelled:
                raise
            except (MediaError, OSError) as error:
                update(index, BatchState.FAILED, "\n".join(filter(None, (str(error), detail))))
            else:
                update(index, BatchState.EXPORTED, detail)
            render_progress(100)
    except Cancelled:
        for index, state in enumerate(states):
            if state not in (BatchState.EXPORTED, BatchState.FAILED):
                update(index, BatchState.CANCELLED)
    else:
        progress(100)
    return tuple(states)
