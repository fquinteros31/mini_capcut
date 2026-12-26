"""Catálogo común de componentes, estados y verificación local."""

import json
import logging
import os
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile

from .components import VERSION as FFMPEG_VERSION
from .media import Cancelled, MediaError, components_root
from .models import HUMAN, WHISPER, WHISPER_BASE, WHISPER_MEDIUM, WHISPER_TINY, Model

LOG = logging.getLogger(__name__)
FFMPEG_REQUIRED_BYTES = 350_000_000
AI_REQUIRED_BYTES = 550_000_000
STATE_FILE = "estado-componentes.json"


class ComponentStatus(Enum):
    MISSING = "missing"
    INCOMPLETE = "incomplete"
    DETECTED = "detected"
    VERIFIED = "verified"
    DAMAGED = "damaged"
    IN_USE = "in_use"


STATUS_LABELS = {
    ComponentStatus.MISSING: "Pendiente",
    ComponentStatus.INCOMPLETE: "Incompleto",
    ComponentStatus.DETECTED: "Detectado por tamaño",
    ComponentStatus.VERIFIED: "Verificado",
    ComponentStatus.DAMAGED: "Dañado",
    ComponentStatus.IN_USE: "En uso",
}
STATUS_PRIORITY = {
    ComponentStatus.MISSING: 1,
    ComponentStatus.INCOMPLETE: 2,
    ComponentStatus.DAMAGED: 3,
    ComponentStatus.DETECTED: 4,
    ComponentStatus.VERIFIED: 5,
}


@dataclass(frozen=True)
class ComponentSpec:
    key: str
    name: str
    category: str
    version: str
    license: str
    capabilities: tuple[str, ...]
    required_bytes: int
    actions: tuple[str, ...]
    model: Model | None = None


def _model_spec(key, name, capabilities, model):
    return ComponentSpec(key, name, "Voz" if model in (WHISPER, WHISPER_BASE, WHISPER_MEDIUM, WHISPER_TINY)
                         else "Segmentación", model.revision, model.license, capabilities,
                         sum(file.size for file in model.files),
                         ("Verificar modelo", "Descargar modelo", "Reparar modelo"), model)


CATALOG = {
    spec.key: spec for spec in (
        ComponentSpec("ffmpeg", "FFmpeg y FFprobe", "Multimedia", FFMPEG_VERSION, "GPLv3",
                      ("Codificación y decodificación", "Sondeo de medios", "Subtítulos ASS"),
                      FFMPEG_REQUIRED_BYTES, ("Seleccionar carpeta", "Verificar", "Instalar", "Reparar")),
        ComponentSpec("ia", "Motor de IA local", "Inteligencia artificial",
                      "faster-whisper 1.2.1 · CTranslate2 4.6.0 · ONNX Runtime 1.23.2", "MIT y HPND",
                      ("Transcripción de voz", "Alineación", "Segmentación de fondo"),
                      AI_REQUIRED_BYTES, ("Verificar entorno", "Instalar entorno")),
        _model_spec("whisper", WHISPER.label, ("Transcripción de voz", "Alineación"), WHISPER),
        _model_spec("whisper-base", WHISPER_BASE.label, ("Transcripción de voz", "Alineación"), WHISPER_BASE),
        _model_spec("whisper-tiny", WHISPER_TINY.label, ("Transcripción de voz", "Alineación"), WHISPER_TINY),
        _model_spec("whisper-medium", WHISPER_MEDIUM.label, ("Transcripción de voz", "Alineación"), WHISPER_MEDIUM),
        _model_spec("human", HUMAN.label, ("Recorte de persona", "Fondo transparente"), HUMAN),
    )
}
PREPARATION_KEYS = ("ffmpeg", "ia", "whisper", "whisper-base", "human")
MODEL_SPECS = tuple(spec for spec in CATALOG.values() if spec.model is not None)
COMPONENT_ALIASES = {"segmentacion": "human"}


@dataclass(frozen=True)
class ComponentInventory:
    spec: ComponentSpec
    status: ComponentStatus
    usable: bool
    location: Path | None
    linked: bool
    in_use: bool
    last_status: ComponentStatus | None
    last_test_at: str | None
    last_message: str | None
    fingerprint: str
    present_bytes: int

    @property
    def label(self):
        return STATUS_LABELS[self.status]

    @property
    def ready(self):
        return self.usable


def resolve_key(key):
    if not isinstance(key, str):
        raise KeyError(key)
    return COMPONENT_ALIASES.get(key, key)


def get_component(key):
    actual = resolve_key(key)
    try:
        return CATALOG[actual]
    except KeyError as error:
        raise KeyError(f"Componente desconocido: {key}") from error


def component_key_for_model(model):
    for spec in MODEL_SPECS:
        if spec.model == model:
            return spec.key
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", model.repo).strip("-")
    return f"modelo-{slug}-{model.revision[:8]}"


def component_for_model(model):
    for spec in MODEL_SPECS:
        if spec.model == model:
            return spec
    return ComponentSpec(component_key_for_model(model), model.label, "Modelo local", model.revision,
                         model.license, ("Modelo local de prueba",),
                         sum(file.size for file in model.files),
                         ("Verificar modelo", "Descargar modelo", "Reparar modelo"), model)


def format_bytes(value):
    if value >= 1024 ** 3:
        return f"{value / (1024 ** 3):.1f} GiB"
    if value >= 1024 ** 2:
        return f"{value / (1024 ** 2):.0f} MiB"
    if value >= 1024:
        return f"{value / 1024:.0f} KiB"
    return f"{value} B"


def ensure_free_space(path, required_bytes, label):
    probe = Path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError as error:
        raise MediaError(f"No se pudo comprobar el espacio libre para {label}.") from error
    if free < required_bytes:
        raise MediaError(f"Espacio insuficiente para {label}. Se requieren {format_bytes(required_bytes)} "
                         f"y hay {format_bytes(free)} libres.")


def state_path():
    return components_root() / STATE_FILE


def _load_records():
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    values = data.get("components", {}) if isinstance(data, dict) else {}
    return values if isinstance(values, dict) else {}


def _save_records(records):
    target = state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, suffix=".tmp", delete=False) as staging:
        temporary = Path(staging.name)
        try:
            json.dump({"version": 1, "components": records}, staging, ensure_ascii=False, indent=2)
            staging.flush()
        except Exception:
            staging.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(target)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def record_result(key_or_spec, status, message="", *, tools=None, location=None, checked_at=None):
    spec = key_or_spec if isinstance(key_or_spec, ComponentSpec) else get_component(key_or_spec)
    status = ComponentStatus(status)
    if status not in (ComponentStatus.VERIFIED, ComponentStatus.DAMAGED):
        raise ValueError("Solo se registran pruebas verificadas o dañadas.")
    records = _load_records()
    resolved_location, fingerprint, _present, _linked = _locate(spec, tools, Path(location) if location else None)
    checked = checked_at or datetime.now().astimezone().isoformat(timespec="seconds")
    records[spec.key] = {
        "status": status.value,
        "message": str(message) if message else STATUS_LABELS[status],
        "checked_at": checked,
        "location": str(resolved_location) if resolved_location is not None else "",
        "fingerprint": fingerprint,
    }
    _save_records(records)


def _record_matches(record, status, location, fingerprint):
    if not isinstance(record, dict) or record.get("status") != status.value:
        return False
    if not location or record.get("fingerprint") != fingerprint:
        return False
    try:
        return Path(record.get("location", "")).resolve() == Path(location).resolve()
    except OSError:
        return record.get("location") == str(location)


def lock_root(root=None):
    return Path(root) if root is not None else components_root()


def lock_path(key, root=None):
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "-", resolve_key(key) if key in CATALOG or key in COMPONENT_ALIASES else str(key))
    return lock_root(root) / "locks" / f"{safe}.lock"


@contextmanager
def component_lock(key, label, *, root=None):
    path = lock_path(key, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        from msvcrt import LK_NBLCK, LK_UNLCK, locking

        with path.open("a+b") as file:
            try:
                locking(file.fileno(), LK_NBLCK, 1)
            except OSError as error:
                raise MediaError(f"Otra instancia está preparando {label}. Vuelve a intentarlo cuando termine.") from error
            try:
                yield
            finally:
                try:
                    locking(file.fileno(), LK_UNLCK, 1)
                except OSError:
                    pass
    else:
        import fcntl

        with path.open("a+b") as file:
            try:
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise MediaError(f"Otra instancia está preparando {label}. Vuelve a intentarlo cuando termine.") from error
            try:
                yield
            finally:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)


def component_in_use(key, *, root=None):
    path = lock_path(key, root)
    if not path.is_file():
        return False
    if os.name == "nt":
        from msvcrt import LK_NBLCK, LK_UNLCK, locking

        with path.open("a+b") as file:
            try:
                locking(file.fileno(), LK_NBLCK, 1)
            except OSError:
                return True
            try:
                locking(file.fileno(), LK_UNLCK, 1)
            except OSError:
                pass
        return False
    import fcntl

    with path.open("a+b") as file:
        try:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(file.fileno(), fcntl.LOCK_UN)
        return False


def _model_fingerprint(model, directory):
    parts = []
    for file in model.files:
        path = Path(directory) / file.name
        try:
            info = path.stat()
        except OSError:
            parts.append(f"{file.name}:missing")
        else:
            parts.append(f"{file.name}:{info.st_size}:{info.st_mtime_ns}")
    return "|".join(parts)


def _model_presence(model, directory):
    present_bytes = 0
    present = exact = 0
    entries = False
    parts = False
    directory = Path(directory)
    try:
        for item in directory.iterdir():
            entries = True
            if item.name.endswith(".part"):
                parts = True
    except OSError:
        pass
    for file in model.files:
        path = directory / file.name
        try:
            info = path.stat()
            if not path.is_file():
                continue
        except OSError:
            continue
        present += 1
        present_bytes += info.st_size
        if info.st_size == file.size:
            exact += 1
    return present, exact, entries, parts, present_bytes


def _inspect_model(spec, record):
    model = spec.model
    best = None
    last_location = None
    for directory in model.locations():
        directory = Path(directory)
        present, exact, entries, parts, present_bytes = _model_presence(model, directory)
        fingerprint = _model_fingerprint(model, directory)
        if exact == len(model.files):
            if _record_matches(record, ComponentStatus.VERIFIED, directory, fingerprint):
                status = ComponentStatus.VERIFIED
            elif _record_matches(record, ComponentStatus.DAMAGED, directory, fingerprint):
                status = ComponentStatus.DAMAGED
            else:
                status = ComponentStatus.DETECTED
            location = directory
        elif _record_matches(record, ComponentStatus.DAMAGED, directory, fingerprint) and present:
            status = ComponentStatus.DAMAGED
            location = directory
        elif entries or present or parts:
            status = ComponentStatus.INCOMPLETE
            location = directory
        else:
            status = ComponentStatus.MISSING
            location = None
        if location is not None:
            last_location = location
            linked = _same_path(directory, model.directory) is False
        else:
            linked = False
        candidate = ComponentInventory(spec, status, status in (ComponentStatus.DETECTED, ComponentStatus.VERIFIED),
                                       location, linked, False, None, None, None, fingerprint, present_bytes)
        if best is None or STATUS_PRIORITY[status] > STATUS_PRIORITY[best.status]:
            best = candidate
        if status is ComponentStatus.VERIFIED:
            break
    if best is None:
        best = ComponentInventory(spec, ComponentStatus.MISSING, False, None, False, False,
                                  None, None, None, _model_fingerprint(model, model.directory), 0)
    if best.status is ComponentStatus.MISSING and last_location is not None:
        best = ComponentInventory(best.spec, best.status, best.usable, None, False, False,
                                  best.last_status, best.last_test_at, best.last_message, best.fingerprint, 0)
    return best


def _same_path(first, second):
    try:
        return Path(first).resolve() == Path(second).resolve()
    except OSError:
        return False


def _ffmpeg_fingerprint(tools):
    if tools is None:
        return ""
    parts = []
    for path in (tools.ffmpeg, tools.ffprobe):
        path = Path(path)
        try:
            info = path.stat()
        except OSError:
            parts.append(f"{path.resolve()}:missing")
        else:
            parts.append(f"{path.resolve()}:{info.st_size}:{info.st_mtime_ns}")
    return "|".join(parts)


def _inspect_ffmpeg(spec, tools, record):
    if tools is not None:
        ffmpeg, ffprobe = Path(tools.ffmpeg), Path(tools.ffprobe)
        present = [path for path in (ffmpeg, ffprobe) if path.is_file()]
        if len(present) == 2:
            fingerprint = _ffmpeg_fingerprint(tools)
            location = ffmpeg.parent
            if _record_matches(record, ComponentStatus.VERIFIED, location, fingerprint):
                status = ComponentStatus.VERIFIED
            elif _record_matches(record, ComponentStatus.DAMAGED, location, fingerprint):
                status = ComponentStatus.DAMAGED
            else:
                status = ComponentStatus.DETECTED
            present_bytes = sum(path.stat().st_size for path in present)
            return ComponentInventory(spec, status, status in (ComponentStatus.DETECTED, ComponentStatus.VERIFIED),
                                      location, False, False, None, None, None, fingerprint, present_bytes)
    present_bytes = 0
    root = components_root()
    for path in (root / "ffmpeg", root / "ffmpeg-respaldo"):
        binaries = list((path / "bin").glob("ffmpeg*")) + list((path / "bin").glob("ffprobe*")) if path.exists() else []
        if path.exists():
            present_bytes = sum(item.stat().st_size for item in binaries if item.is_file())
            fingerprint = f"managed:{path.resolve()}"
            return ComponentInventory(spec, ComponentStatus.INCOMPLETE, False, path, False, False,
                                      None, None, None, fingerprint, present_bytes)
    return ComponentInventory(spec, ComponentStatus.MISSING, False, None, False, False, None, None, None, "", 0)


def _ai_paths():
    from . import ai_runtime

    worker = ai_runtime.packaged_worker()
    python = ai_runtime.ai_python()
    if worker is not None and worker.is_file():
        return worker, worker.parent
    return python, python.parent.parent


def _ai_fingerprint(path, location):
    parts = []
    try:
        info = path.stat()
    except OSError:
        parts.append(f"{path.resolve()}:missing")
    else:
        parts.append(f"{path.resolve()}:{info.st_size}:{info.st_mtime_ns}")
    from . import ai_runtime

    python = ai_runtime.ai_python()
    libraries = python.parent.parent / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    for name in ("faster_whisper", "onnxruntime", "PIL"):
        folder = libraries / name
        try:
            info = folder.stat()
        except OSError:
            parts.append(f"{name}:missing")
        else:
            parts.append(f"{name}:{info.st_size}:{info.st_mtime_ns}")
    return "|".join(parts)


def _inspect_ai(spec, record):
    from . import ai_runtime

    path, location = _ai_paths()
    available = ai_runtime.ai_available()
    fingerprint = _ai_fingerprint(path, location)
    if available:
        if _record_matches(record, ComponentStatus.VERIFIED, location, fingerprint):
            status = ComponentStatus.VERIFIED
        elif _record_matches(record, ComponentStatus.DAMAGED, location, fingerprint):
            status = ComponentStatus.DAMAGED
        else:
            status = ComponentStatus.DETECTED
        return ComponentInventory(spec, status, status in (ComponentStatus.DETECTED, ComponentStatus.VERIFIED),
                                  location, False, False, None, None, None, fingerprint, 0)
    if path.exists() or location.exists():
        return ComponentInventory(spec, ComponentStatus.INCOMPLETE, False, location if location.exists() else None,
                                  False, False, None, None, None, fingerprint, 0)
    return ComponentInventory(spec, ComponentStatus.MISSING, False, None, False, False, None, None, None,
                              fingerprint, 0)


def _locate(spec, tools=None, location=None):
    if location is not None:
        directory = Path(location)
        if spec.model is not None:
            return directory, _model_fingerprint(spec.model, directory), 0, False
        if spec.key == "ffmpeg":
            if tools is not None:
                return directory, _ffmpeg_fingerprint(tools), 0, False
            found = _ffmpeg_from_directory(directory)
            return directory, _ffmpeg_fingerprint(found), 0, False
        if spec.key == "ia":
            path, default_location = _ai_paths()
            return directory, _ai_fingerprint(path, directory), 0, False
    inventory = _inspect_spec(spec, tools, {}, check_lock=False)
    return inventory.location, inventory.fingerprint, inventory.present_bytes, inventory.linked


def _ffmpeg_from_directory(directory):
    from .media import Tools

    directory = Path(directory)
    for name in ("ffmpeg.exe", "ffmpeg"):
        ffmpeg = directory / name
        if ffmpeg.is_file():
            for probe_name in ("ffprobe.exe", "ffprobe"):
                ffprobe = directory / probe_name
                if ffprobe.is_file():
                    return Tools(ffmpeg, ffprobe)
    return None


def _inspect_spec(spec, tools, records, *, check_lock=True):
    record = records.get(spec.key)
    if spec.model is not None:
        base = _inspect_model(spec, record)
    elif spec.key == "ffmpeg":
        base = _inspect_ffmpeg(spec, tools, record)
    elif spec.key == "ia":
        base = _inspect_ai(spec, record)
    else:
        raise KeyError(spec.key)
    last_status = None
    last_at = last_message = None
    if isinstance(record, dict):
        try:
            last_status = ComponentStatus(record.get("status"))
        except ValueError:
            last_status = None
        last_at = record.get("checked_at") if isinstance(record.get("checked_at"), str) else None
        last_message = record.get("message") if isinstance(record.get("message"), str) else None
    in_use = check_lock and component_in_use(spec.key)
    status = ComponentStatus.IN_USE if in_use else base.status
    return ComponentInventory(spec, status, base.usable, base.location, base.linked, in_use,
                              last_status, last_at, last_message, base.fingerprint, base.present_bytes)


def inspect_component(key_or_spec, tools=None):
    spec = key_or_spec if isinstance(key_or_spec, ComponentSpec) else get_component(key_or_spec)
    return _inspect_spec(spec, tools, _load_records())


def inventory(tools=None, keys=None):
    records = _load_records()
    selected = tuple(CATALOG[key] for key in keys) if keys is not None else tuple(CATALOG.values())
    return tuple(_inspect_spec(spec, tools, records) for spec in selected)


def ready_map(tools=None, keys=PREPARATION_KEYS):
    return {item.spec.key: item.ready for item in inventory(tools, keys)}


def minimal_model_test(model, directory, cancel):
    if cancel.is_set():
        raise Cancelled("Prueba del modelo cancelada.")
    directory = Path(directory)
    for file in model.files:
        path = directory / file.name
        if not path.is_file() or path.stat().st_size != file.size:
            raise MediaError(f"El conjunto preparado de {model.label} está incompleto.")
        with path.open("rb") as source:
            if cancel.is_set():
                raise Cancelled("Prueba del modelo cancelada.")
            source.read(min(file.size, 4096))
    config = directory / "config.json"
    if config.is_file():
        try:
            parsed = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise MediaError(f"La configuración de {model.label} no es válida.") from error
        if not isinstance(parsed, dict):
            raise MediaError(f"La configuración de {model.label} no es válida.")
