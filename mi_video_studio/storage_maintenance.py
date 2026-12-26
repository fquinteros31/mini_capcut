"""Inventario y liberación segura del almacenamiento local."""

import json
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from . import ai_runtime, brand_profiles, library, models
from .component_catalog import MODEL_SPECS, component_in_use, component_lock, format_bytes
from .media import Cancelled, MediaError, components_root
from .session_cleanup import SESSION_MARKER

SESSION_PREFIXES = ("mi-video-studio-", "mvs-vista-rapida-", "mvs-tramo-", "mvs-meme-previo-")
FFMPEG_ACTIVE_BACKUP = "ffmpeg-respaldo"
FFMPEG_OLD_BACKUP = "ffmpeg-respaldo-"


class StorageCategory(Enum):
    SESSION_TEMP = "session_temp"
    RECOVERY = "recovery"
    BACKGROUNDS = "backgrounds"
    LIBRARY = "library"
    LOCAL_MODELS = "local_models"
    SHARED_MODELS = "shared_models"
    BACKUPS = "backups"
    DERIVED = "derived"
    BRAND = "brand"
    EXPORTS = "exports"


CATEGORY_LABELS = {
    StorageCategory.SESSION_TEMP: "Temporales de sesión",
    StorageCategory.RECOVERY: "Recuperaciones",
    StorageCategory.BACKGROUNDS: "Fondos referenciables",
    StorageCategory.LIBRARY: "Biblioteca",
    StorageCategory.LOCAL_MODELS: "Modelos locales",
    StorageCategory.SHARED_MODELS: "Modelos compartidos",
    StorageCategory.BACKUPS: "Respaldos",
    StorageCategory.DERIVED: "Medios derivados",
    StorageCategory.BRAND: "Perfiles de marca",
    StorageCategory.EXPORTS: "Exportaciones",
}


@dataclass(frozen=True)
class StorageLocations:
    components: Path
    workspace: Path
    recovery: Path
    backgrounds: Path
    library: Path
    derived: Path
    brand: Path
    temp: Path
    shared_models: Path | None = None
    exports: tuple[Path, ...] = ()


@dataclass(frozen=True)
class StorageItem:
    path: Path
    root: Path
    category: StorageCategory
    size_bytes: int
    modified_ns: int
    protection_reason: str = ""
    removable: bool = False
    independent: bool = False
    warning: str = ""
    fingerprint: str = ""
    is_directory: bool = False

    @property
    def label(self):
        return CATEGORY_LABELS[self.category]


@dataclass(frozen=True)
class StorageInventory:
    items: tuple[StorageItem, ...]

    @property
    def total_bytes(self):
        return sum(item.size_bytes for item in self.items)

    @property
    def removable_bytes(self):
        return sum(item.size_bytes for item in self.items if item.removable)

    @property
    def removable_items(self):
        return tuple(item for item in self.items if item.removable)

    def by_path(self):
        return {item.path: item for item in self.items}


@dataclass(frozen=True)
class CleanupResult:
    deleted: tuple[Path, ...]
    skipped: tuple[tuple[Path, str], ...]
    failed: tuple[tuple[Path, str], ...]
    cancelled: bool


@dataclass(frozen=True)
class _TreeInfo:
    size: int
    modified_ns: int
    count: int
    has_link: bool

    @property
    def fingerprint(self):
        return f"{self.size}:{self.modified_ns}:{self.count}"


def _absolute(path):
    return Path(os.path.abspath(os.fspath(path)))


def _key(path):
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _same_path(first, second):
    return _key(first) == _key(second)


def _inside(path, root):
    try:
        return os.path.commonpath((_key(path), _key(root))) == _key(root)
    except ValueError:
        return False


def _is_link(path):
    path = Path(path)
    try:
        info = path.lstat()
    except OSError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(info.st_mode) or bool(reparse and attributes & reparse)


def _contains_link(path):
    if _is_link(path):
        return True
    path = Path(path)
    try:
        if not path.is_dir():
            return False
    except OSError:
        return True
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    candidate = Path(entry.path)
                    if _is_link(candidate):
                        return True
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(candidate)
                    except OSError:
                        return True
        except OSError:
            return True
    return False


def _chain_has_link(root, path):
    if _is_link(root):
        return True
    relative = os.path.relpath(_key(path), _key(root))
    if relative == ".." or relative.startswith(".." + os.sep):
        return True
    current = Path(root)
    if not relative or relative == ".":
        return _is_link(current)
    for part in Path(relative).parts:
        current = current / part
        if _is_link(current):
            return True
    return False


def _tree_info(path, cancel=None):
    path = Path(path)
    try:
        info = path.lstat()
    except OSError:
        return _TreeInfo(0, 0, 0, False)
    if _is_link(path):
        return _TreeInfo(0, info.st_mtime_ns, 1, True)
    if stat.S_ISREG(info.st_mode):
        return _TreeInfo(info.st_size, info.st_mtime_ns, 1, False)
    if not stat.S_ISDIR(info.st_mode):
        return _TreeInfo(0, info.st_mtime_ns, 1, False)
    total = count = 0
    latest = info.st_mtime_ns
    contains_link = False
    stack = [path]
    while stack:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                children = list(entries)
        except OSError:
            continue
        for entry in children:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Inventario de espacio cancelado.")
            candidate = Path(entry.path)
            if _is_link(candidate):
                contains_link = True
                continue
            try:
                child = candidate.lstat()
            except OSError:
                continue
            count += 1
            latest = max(latest, child.st_mtime_ns)
            if stat.S_ISDIR(child.st_mode):
                stack.append(candidate)
            elif stat.S_ISREG(child.st_mode):
                total += child.st_size
    return _TreeInfo(total, latest, count, contains_link)


def _iter_files(root, cancel=None):
    root = Path(root)
    if not root.exists() or _is_link(root):
        return
    stack = [root]
    while stack:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                children = list(entries)
        except OSError:
            continue
        for entry in sorted(children, key=lambda item: item.name.casefold()):
            if cancel is not None and cancel.is_set():
                raise Cancelled("Inventario de espacio cancelado.")
            candidate = Path(entry.path)
            if _is_link(candidate):
                try:
                    info = candidate.lstat()
                except OSError:
                    continue
                yield candidate, True, 0, info.st_mtime_ns, False
                continue
            try:
                info = candidate.lstat()
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode):
                stack.append(candidate)
            elif stat.S_ISREG(info.st_mode):
                yield candidate, False, info.st_size, info.st_mtime_ns, False


def _process_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _session_state(path):
    marker = Path(path) / SESSION_MARKER
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False, False
    if not isinstance(data, dict):
        return True, True
    return _process_alive(data.get("pid")), True


def default_temp_root():
    return Path(tempfile.gettempdir())


def default_locations(exports=()):
    components = _absolute(components_root())
    workspace = components.parent
    shared = models.shared_models_folder()
    unique_exports = tuple(dict.fromkeys(_absolute(path) for path in exports))
    return StorageLocations(
        components=components,
        workspace=workspace,
        recovery=_absolute(workspace / ".cache" / "recovery"),
        backgrounds=_absolute(ai_runtime.background_cache()),
        library=_absolute(library.library_root()),
        derived=_absolute(ai_runtime.derived_media_root()),
        brand=_absolute(brand_profiles.brand_root()),
        temp=_absolute(default_temp_root()),
        shared_models=_absolute(shared) if shared else None,
        exports=unique_exports,
    )


def _scan_temp(locations, cancel):
    items = []
    root = locations.temp
    if not root.is_dir() or _is_link(root):
        return items
    try:
        children = sorted(root.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        return items
    for child in children:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        if not any(child.name.startswith(prefix) for prefix in SESSION_PREFIXES):
            continue
        if _is_link(child):
            info = _tree_info(child)
            items.append(StorageItem(child, root, StorageCategory.SESSION_TEMP, 0, info.modified_ns,
                                     "Enlace o unión; no se sigue.", fingerprint=info.fingerprint))
            continue
        if not child.is_dir():
            continue
        info = _tree_info(child, cancel)
        active, marked = _session_state(child)
        if info.has_link:
            reason, removable = "Contiene un enlace o unión; no se sigue.", False
            warning = ""
        elif not marked:
            reason, removable = "Temporal sin marca de sesión; no se elimina automáticamente.", False
            warning = ""
        elif active:
            reason, removable = "Sesión activa; no se libera.", False
            warning = ""
        else:
            reason, removable = "Temporal de sesión inactivo y regenerable.", True
            warning = ""
        items.append(StorageItem(child, root, StorageCategory.SESSION_TEMP, info.size, info.modified_ns,
                                 reason, removable, warning=warning, fingerprint=info.fingerprint,
                                 is_directory=True))
    return items


def _scan_files(root, category, reason, cancel, *, root_for_item=None):
    items = []
    root = Path(root)
    if not root.exists() or _is_link(root):
        return items
    base = Path(root_for_item) if root_for_item is not None else root
    for path, is_link, size, modified, _ in _iter_files(root, cancel):
        protection = "Enlace o unión; no se sigue." if is_link else reason
        items.append(StorageItem(path, base, category, size, modified, protection))
    return items


def _local_model_directory(locations, spec):
    return locations.components / "models" / spec.model.repo.split("/")[-1] / spec.model.revision


def _scan_models(locations, cancel):
    items = []
    root = _absolute(locations.components / "models")
    if not root.is_dir() or _is_link(root):
        return items
    expected = {_key(_local_model_directory(locations, spec)): spec for spec in MODEL_SPECS}
    repositories = {_key(_local_model_directory(locations, spec).parent) for spec in MODEL_SPECS}
    try:
        children = sorted(root.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        return items
    for child in children:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        if _is_link(child):
            info = _tree_info(child)
            items.append(StorageItem(child, root, StorageCategory.LOCAL_MODELS, 0, info.modified_ns,
                                     "Enlace o unión; no se sigue.", fingerprint=info.fingerprint))
            continue
        if not child.is_dir() or _key(child) not in repositories:
            if child.is_dir():
                info = _tree_info(child, cancel)
                items.append(StorageItem(child, root, StorageCategory.LOCAL_MODELS, info.size, info.modified_ns,
                                         "Carpeta inesperada en models; no se elimina.",
                                         fingerprint=info.fingerprint, is_directory=True))
            continue
        try:
            revisions = sorted(child.iterdir(), key=lambda path: path.name.casefold())
        except OSError:
            continue
        for revision in revisions:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Inventario de espacio cancelado.")
            spec = expected.get(_key(revision))
            if _is_link(revision):
                info = _tree_info(revision)
                items.append(StorageItem(revision, root, StorageCategory.LOCAL_MODELS, 0, info.modified_ns,
                                         "Enlace o unión; no se sigue.", fingerprint=info.fingerprint))
                continue
            if spec is None:
                if revision.is_dir():
                    info = _tree_info(revision, cancel)
                    items.append(StorageItem(revision, root, StorageCategory.LOCAL_MODELS, info.size,
                                             info.modified_ns, "Carpeta inesperada en models; no se elimina.",
                                             fingerprint=info.fingerprint, is_directory=True))
                continue
            info = _tree_info(revision, cancel)
            if info.has_link:
                reason, removable, warning = "Contiene un enlace o unión; no se sigue.", False, ""
            elif component_in_use(spec.key, root=locations.components):
                reason, removable, warning = "Componente en uso; no se libera.", False, ""
            else:
                reason = "Modelo opcional local; requiere selección independiente."
                removable, warning = True, (f"Modelo opcional local. Reinstalarlo requiere descargar "
                                            f"{format_bytes(spec.required_bytes)}.")
            items.append(StorageItem(revision, root, StorageCategory.LOCAL_MODELS, info.size, info.modified_ns,
                                     reason, removable, independent=removable, warning=warning,
                                     fingerprint=info.fingerprint, is_directory=True))
    return items


def _scan_backups(locations, cancel):
    items = []
    root = _absolute(locations.components)
    if not root.is_dir() or _is_link(root):
        return items
    try:
        children = sorted(root.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        return items
    for child in children:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        if not (child.name == FFMPEG_ACTIVE_BACKUP or child.name.startswith(FFMPEG_OLD_BACKUP)):
            continue
        if _is_link(child):
            info = _tree_info(child)
            items.append(StorageItem(child, root, StorageCategory.BACKUPS, 0, info.modified_ns,
                                     "Enlace o unión; no se sigue.", fingerprint=info.fingerprint))
            continue
        if not child.is_dir():
            continue
        info = _tree_info(child, cancel)
        if info.has_link:
            reason, removable = "Contiene un enlace o unión; no se sigue.", False
        elif child.name == FFMPEG_ACTIVE_BACKUP:
            reason, removable = "Respaldo activo de FFmpeg; no se elimina automáticamente.", False
        else:
            reason, removable = "Respaldo anterior de FFmpeg; se puede volver a descargar.", True
        items.append(StorageItem(child, root, StorageCategory.BACKUPS, info.size, info.modified_ns,
                                 reason, removable, warning="Reinstalar FFmpeg requiere descarga desde Componentes."
                                 if removable else "", fingerprint=info.fingerprint, is_directory=True))
    return items


def _scan_exports(locations, cancel):
    items = []
    for path in locations.exports:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        path = _absolute(path)
        if not os.path.lexists(path):
            continue
        if _is_link(path):
            info = _tree_info(path)
            items.append(StorageItem(path, path.parent, StorageCategory.EXPORTS, 0, info.modified_ns,
                                     "Enlace o unión; no se sigue.", fingerprint=info.fingerprint))
            continue
        info = _tree_info(path, cancel)
        items.append(StorageItem(path, path.parent, StorageCategory.EXPORTS, info.size, info.modified_ns,
                                 "Exportación del usuario; no se elimina automáticamente.",
                                 fingerprint=info.fingerprint, is_directory=path.is_dir()))
    return items


def inventory_storage(cancel=None, progress=None, *, exports=(), locations=None):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Inventario de espacio cancelado.")
    locations = locations if locations is not None else default_locations(exports)
    scanners = (
        lambda: _scan_temp(locations, cancel),
        lambda: _scan_files(locations.recovery, StorageCategory.RECOVERY,
                            "Copia de recuperación; no se elimina automáticamente.", cancel),
        lambda: _scan_files(locations.backgrounds, StorageCategory.BACKGROUNDS,
                            "Fondo en caché; puede estar referenciado por proyectos.", cancel),
        lambda: _scan_files(locations.library, StorageCategory.LIBRARY,
                            "Contenido de la biblioteca; administrar desde la biblioteca.", cancel),
        lambda: _scan_models(locations, cancel),
        lambda: _scan_files(locations.shared_models, StorageCategory.SHARED_MODELS,
                            "Modelos compartidos; solo lectura para mantenimiento.", cancel)
        if locations.shared_models is not None else [],
        lambda: _scan_backups(locations, cancel),
        lambda: _scan_files(locations.derived, StorageCategory.DERIVED,
                            "Medio derivado persistente; puede estar referenciado por proyectos.", cancel),
        lambda: _scan_files(locations.brand, StorageCategory.BRAND,
                            "Perfil o recurso de marca local.", cancel),
        lambda: _scan_exports(locations, cancel),
    )
    order = {category: index for index, category in enumerate(StorageCategory)}
    items = []
    for index, scanner in enumerate(scanners):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Inventario de espacio cancelado.")
        items.extend(scanner())
        if progress is not None:
            progress(round((index + 1) * 100 / len(scanners)))
    items.sort(key=lambda item: (order[item.category], -item.modified_ns, str(item.path).casefold()))
    return StorageInventory(tuple(items))


def _validate_cleanup(item, locations, cancel):
    path = _absolute(item.path)
    if not os.path.lexists(path):
        return False, "Ya no existe."
    if _is_link(path):
        return False, "La ruta es un enlace o unión; no se sigue."
    if item.category is StorageCategory.SESSION_TEMP:
        root = locations.temp
        if not _same_path(path.parent, root):
            return False, "La ruta no pertenece a la raíz de temporales administrada."
        if not any(path.name.startswith(prefix) for prefix in SESSION_PREFIXES):
            return False, "Nombre de temporal no reconocido."
        active, marked = _session_state(path)
        if not marked:
            return False, "Temporal sin marca de sesión; no se elimina automáticamente."
        if active:
            return False, "Sesión activa; no se libera."
    elif item.category is StorageCategory.LOCAL_MODELS:
        root = locations.components / "models"
        if not _inside(path, root):
            return False, "El modelo no está dentro de la carpeta local administrada."
        if locations.shared_models is not None and _inside(path, locations.shared_models):
            return False, "No se eliminan modelos de una carpeta compartida."
        spec = next((spec for spec in MODEL_SPECS
                     if _same_path(_local_model_directory(locations, spec), path)), None)
        if spec is None:
            return False, "Carpeta inesperada en models; no se elimina."
        if component_in_use(spec.key, root=locations.components):
            return False, "Componente en uso; no se libera."
    elif item.category is StorageCategory.BACKUPS:
        root = locations.components
        if not _same_path(path.parent, root) or not path.name.startswith(FFMPEG_OLD_BACKUP):
            return False, "Respaldo no reconocido o activo; no se elimina."
        if path.name == FFMPEG_ACTIVE_BACKUP:
            return False, "Respaldo activo de FFmpeg; no se elimina automáticamente."
    else:
        return False, "El elemento está protegido o no es liberable."
    if _chain_has_link(root, path):
        return False, "La ruta contiene un enlace o unión; no se sigue."
    if _contains_link(path):
        return False, "El elemento contiene un enlace o unión; no se sigue."
    try:
        info = _tree_info(path, cancel)
    except OSError as error:
        return False, f"No se pudo revisar el elemento: {error}"
    if info.has_link:
        return False, "El elemento contiene un enlace o unión; no se sigue."
    if info.fingerprint != item.fingerprint:
        return False, "El elemento cambió desde el inventario; vuelve a analizar."
    return True, ""


def cleanup_selected(inventory, selected, cancel=None, progress=None, *, locations=None):
    items = inventory.items if isinstance(inventory, StorageInventory) else tuple(inventory)
    by_path = {_absolute(item.path): item for item in items}
    requested = []
    for value in selected:
        path = _absolute(value.path if isinstance(value, StorageItem) else value)
        if path not in requested:
            requested.append(path)
    locations = locations if locations is not None else default_locations()
    if cancel is not None and cancel.is_set():
        return CleanupResult((), (), (), True)
    deleted, skipped, failed = [], [], []
    cancelled = False
    with component_lock("storage", "mantenimiento de espacio", root=locations.components):
        for index, path in enumerate(requested):
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            item = by_path.get(path)
            if item is None:
                skipped.append((path, "El elemento no pertenece al inventario."))
            elif not item.removable:
                skipped.append((path, item.protection_reason or "Elemento protegido."))
            else:
                ok, reason = _validate_cleanup(item, locations, cancel)
                if not ok:
                    skipped.append((path, reason))
                else:
                    try:
                        if item.is_directory:
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                    except FileNotFoundError:
                        skipped.append((path, "Ya no existe."))
                    except OSError as error:
                        failed.append((path, str(error)))
                    else:
                        deleted.append(path)
            if progress is not None:
                progress(round((index + 1) * 100 / max(1, len(requested))))
        if cancel is not None and cancel.is_set() and not cancelled:
            cancelled = True
    if progress is not None and not cancelled:
        progress(100)
    return CleanupResult(tuple(deleted), tuple(skipped), tuple(failed), cancelled)
