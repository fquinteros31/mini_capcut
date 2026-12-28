"""Exportación secuencial de proyectos guardados por perfil."""

import re
import time
from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path, PureWindowsPath

from .edit_settings import ExportOptions, ExportProfile, H264Encoder
from .export_review import review_export
from .media import Cancelled, MediaError, protect_sources, validate_mp4_name
from .projects import MissingMedia, load_project
from .render import export_mp4

DEFAULT_PROFILE_NAME = "Formato del proyecto"
INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class BatchState(Enum):
    PENDING = auto()
    CHECKING = auto()
    READY = auto()
    EXPORTING = auto()
    EXPORTED = auto()
    FAILED = auto()
    CANCELLED = auto()


@dataclass(frozen=True)
class BatchRequest:
    project: Path
    profile_name: str = DEFAULT_PROFILE_NAME
    profile: ExportProfile | None = None
    export_options: ExportOptions | None = None

    def __post_init__(self):
        if not isinstance(self.profile_name, str) or not self.profile_name.strip():
            raise ValueError("El nombre del perfil del lote no es válido.")
        if self.profile is not None and not isinstance(self.profile, ExportProfile):
            raise ValueError("El perfil del lote no es válido.")
        if self.export_options is not None and not isinstance(self.export_options, ExportOptions):
            raise ValueError("Los ajustes de calidad del lote no son válidos.")


@dataclass(frozen=True)
class BatchEntry:
    project: Path
    output: Path
    profile_name: str = DEFAULT_PROFILE_NAME
    profile: ExportProfile | None = None
    export_options: ExportOptions | None = None

    @property
    def request(self):
        return BatchRequest(self.project, self.profile_name, self.profile, self.export_options)


def _profile_segment(name):
    text = INVALID_NAME_CHARS.sub("-", name)
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = text[:60].rstrip(" .")
    return text or "Perfil"


def _request_stem(request):
    stem = request.project.stem
    if request.profile is None and request.profile_name == DEFAULT_PROFILE_NAME:
        return stem
    return f"{stem} - {_profile_segment(request.profile_name)}"


def _unique_output(base, reserved):
    if PureWindowsPath(f"{base}.mp4").is_reserved():
        base = f"Proyecto {base}"
    name = f"{base}.mp4"
    number = 2
    while name.casefold() in reserved:
        name = f"{base} ({number}).mp4"
        number += 1
    reserved.add(name.casefold())
    return name


def plan_batch(requests, directory, *, reserved=()):
    folder = Path(directory).resolve()
    if not folder.is_dir():
        raise MediaError("Selecciona una carpeta de destino que exista.")
    taken = {entry.name.casefold() for entry in folder.iterdir()}
    taken.update(Path(name).name.casefold() for name in reserved)
    entries = []
    seen = set()
    for value in requests:
        request = value if isinstance(value, BatchRequest) else BatchRequest(Path(value))
        request = BatchRequest(Path(request.project).resolve(), request.profile_name,
                               request.profile, request.export_options)
        if request in seen:
            continue
        seen.add(request)
        name = _unique_output(_request_stem(request), taken)
        entries.append(BatchEntry(request.project, folder / name, request.profile_name,
                                  request.profile, request.export_options))
    return tuple(entries)


def retry_failed(entries, states, directory):
    if len(entries) != len(states):
        raise ValueError("Las entradas y los estados del lote no coinciden.")
    requests = tuple(entry.request for entry, state in zip(entries, states) if state == BatchState.FAILED)
    return plan_batch(requests, directory)


def apply_export_profile(edit, profile):
    if profile is None:
        return edit
    return replace(edit, aspect=profile.aspect, edge=profile.edge, fps=profile.fps,
                   custom_width=profile.custom_width, custom_height=profile.custom_height)


def export_batch(tools, entries, encoder, cancel, progress, report, *, sample=False, job_progress=None):
    states = [BatchState.PENDING] * len(entries)
    if not entries:
        return tuple(states)
    clock = time.monotonic
    started = {}
    percent = {}

    def notify(index):
        if job_progress is None:
            return
        start = started.get(index)
        elapsed = 0.0 if start is None else max(0.0, clock() - start)
        job_progress(index, int(percent.get(index, 0)), elapsed)

    def update(index, state, detail=""):
        states[index] = state
        report(index, state, detail)

    def start_job(index):
        started[index] = clock()
        percent[index] = 0

    inspected = {}

    def probe(path, cancel, *, audio_index=0):
        info = path.stat()
        stamp = (info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)
        key = (path, audio_index)
        cached = inspected.get(key)
        if cached is None or cached[0] != stamp:
            media = tools.probe(path, cancel, audio_index=audio_index) if audio_index else tools.probe(path, cancel)
            cached = stamp, media
            inspected[key] = cached
        return cached[1]

    prepared = []
    try:
        # Abre todos los proyectos antes de escribir salidas. Un MP4 del lote
        # no puede pasar accidentalmente por un medio faltante de otro proyecto.
        for index, entry in enumerate(entries):
            if cancel.is_set():
                raise Cancelled("Lote cancelado.")
            start_job(index)
            update(index, BatchState.CHECKING)
            notify(index)
            try:
                project = load_project(entry.project, tools, cancel, lambda _: None, probe=probe)
                if project.edit is None:
                    raise MediaError("El proyecto no contiene un montaje.")
                edit = apply_export_profile(project.edit, entry.profile)
                edit.validate()
                validate_mp4_name(entry.output)
                protect_sources(entry.output, (*project.sources, *(media.path for media in project.media)))
                issues = review_export(tools, edit, cancel, sample=sample,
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
                notify(index)
            except (MediaError, OSError) as error:
                update(index, BatchState.FAILED, str(error))
                notify(index)
            else:
                prepared.append((index, edit, detail, entry))
                update(index, BatchState.READY, detail)
                notify(index)
            progress(round(10 * (index + 1) / len(entries)))

        for position, (index, edit, detail, entry) in enumerate(prepared):
            if cancel.is_set():
                raise Cancelled("Lote cancelado.")
            start_job(index)
            update(index, BatchState.EXPORTING, detail)
            notify(index)

            def render_progress(value):
                value = max(0.0, min(100.0, float(value)))
                percent[index] = round(value)
                notify(index)
                progress(round(10 + 90 * (position + value / 100) / len(prepared)))

            requested = encoder
            if entry.profile is not None and entry.profile.encoder is not None:
                requested = H264Encoder(entry.profile.encoder)
            options = {}
            if entry.export_options is not None:
                options["export_options"] = entry.export_options
            try:
                export_mp4(tools, edit, entry.output, cancel, render_progress,
                           encoder=requested, **options)
            except Cancelled:
                raise
            except (MediaError, OSError) as error:
                update(index, BatchState.FAILED, "\n".join(filter(None, (str(error), detail))))
                notify(index)
            else:
                percent[index] = 100
                update(index, BatchState.EXPORTED, detail)
                notify(index)
            progress(round(10 + 90 * (position + 1) / len(prepared)))
    except Cancelled:
        for index, state in enumerate(states):
            if state not in (BatchState.EXPORTED, BatchState.FAILED):
                update(index, BatchState.CANCELLED)
                notify(index)
    else:
        progress(100)
    return tuple(states)
