"""Actualización local, compatible y recuperable de la aplicación o un componente."""

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from threading import Event
from uuid import uuid4

from . import diagnostics
from .media import Cancelled, MediaError, components_root

UPDATE_FORMAT = "mi-video-studio-actualizacion"
UPDATE_VERSION = 1
UPDATE_MANIFEST = "actualizacion-mvs.json"
MAX_UPDATE_MANIFEST_BYTES = 1_000_000
VERSION_PATTERN = re.compile(
    r"^(?P<main>[0-9]+\.[0-9]+\.[0-9]+)(?:-(?P<pre>[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*))?"
    r"(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
PROTECTED_NAMES = frozenset({"portable.flag", "mvs-installed.flag", UPDATE_MANIFEST.casefold()})


@dataclass(frozen=True)
class UpdateFile:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class UpdatePlan:
    package: Path
    target: Path
    data_root: Path
    workspace: Path
    kind: str
    mode: str
    target_mode: str
    previous_version: str
    new_version: str
    changes: tuple[str, ...]
    files: tuple[UpdateFile, ...]
    total_bytes: int
    backup_bytes: int
    settings_bytes: int
    free_bytes: int
    backup_files: tuple[str, ...]
    settings_path: Path

    @property
    def required_bytes(self):
        return self.total_bytes + self.backup_bytes + self.settings_bytes

    @property
    def recovery(self):
        return (
            f"Se guardará una copia completa de la versión {self.previous_version} y de la configuración "
            f"compatible en {self.workspace / 'backups'}.",
            "Si la activación o la verificación posterior fallan, se restaurarán automáticamente los "
            "archivos y la configuración anteriores.",
            f"Tras completar la actualización se conservará la copia de {self.previous_version} para "
            "recuperación manual y se eliminará el estado pendiente.",
        )


@dataclass(frozen=True)
class UpdateResult:
    previous_version: str
    new_version: str
    backup_directory: Path
    config_backup: Path | None
    files: int
    changes: tuple[str, ...]


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Actualización local cancelada.")


def _version_key(value):
    if not isinstance(value, str):
        raise MediaError("La versión de la actualización no es válida.")
    match = VERSION_PATTERN.fullmatch(value)
    if match is None:
        raise MediaError(f"La versión «{value}» no es válida.")
    main = tuple(int(part) for part in match.group("main").split("."))
    pre = match.group("pre")
    if pre is None:
        return main, 1, ()
    parts = []
    for part in re.split(r"[.-]", pre):
        parts.append((0, int(part)) if part.isdigit() else (1, part.casefold()))
    return main, 0, tuple(parts)


def deployment_mode(target):
    target = Path(target)
    if (target / "portable.flag").is_file():
        return "portable"
    if (target / "mvs-installed.flag").is_file():
        return "instalada"
    return "desarrollo"


def installed_version(target):
    path = Path(target) / "version.txt"
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise MediaError("No se encontró version.txt en la carpeta de destino.") from error
    _version_key(value)
    return value


def _data_root_for(target, mode, data_root):
    if data_root is None:
        if mode == "portable":
            data_root = target / "datos"
        elif mode == "instalada":
            data_root = components_root().parent
        else:
            data_root = target / "datos"
    data_root = Path(os.path.abspath(data_root))
    resolved_data = data_root.resolve()
    resolved_target = target.resolve()
    if mode == "portable":
        datos = target / "datos"
        if datos.is_symlink() or datos.is_junction():
            raise MediaError("La carpeta datos del portable no puede ser un enlace o una unión.")
        expected = datos.resolve()
        if resolved_data != expected:
            raise MediaError("La actualización portable debe usar la carpeta datos de esa misma copia.")
    elif resolved_data == resolved_target or resolved_data.is_relative_to(resolved_target):
        raise MediaError("La actualización instalada debe conservar sus datos fuera de la carpeta del programa.")
    return data_root


def _valid_relative_path(value):
    if (not isinstance(value, str) or not value or len(value) > 300 or "\\" in value or ":" in value
            or "\x00" in value):
        raise MediaError("El manifiesto contiene una ruta de archivo inválida.")
    pure = PurePosixPath(value)
    if pure.is_absolute() or str(pure) != value or not pure.parts:
        raise MediaError("El manifiesto contiene una ruta de archivo inválida.")
    for part in pure.parts:
        if (part in ("", ".", "..") or part != part.strip() or part.endswith(".")
                or any(char in part for char in '<>"|?*') or PureWindowsPath(part).is_reserved()
                or part.casefold().startswith(".mvs-")):
            raise MediaError("El manifiesto contiene una ruta de archivo protegida o inválida.")
    if pure.parts[0].casefold() in ("datos", ".cache"):
        raise MediaError("La actualización no puede escribir en los datos personales ni en la caché.")
    if pure.name.casefold() in PROTECTED_NAMES:
        raise MediaError("La actualización no puede reemplazar las marcas de instalación del programa.")
    return "/".join(pure.parts)


def _safe_target_path(target, relative):
    parts = PurePosixPath(relative).parts
    cursor = target
    for index, part in enumerate(parts):
        cursor = cursor / part
        if os.path.lexists(cursor):
            if cursor.is_symlink() or cursor.is_junction():
                raise MediaError("La carpeta de destino contiene enlaces o uniones no permitidas.")
            if index < len(parts) - 1 and not cursor.is_dir():
                raise MediaError("La actualización entra en conflicto con un archivo existente.")
            if index == len(parts) - 1 and not cursor.is_file():
                raise MediaError("La actualización entra en conflicto con una carpeta existente.")
    return cursor


def _walk_files(root, *, skip_data=False):
    found = []
    for current, directories, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        if skip_data and current_path == root and "datos" in directories:
            datos = root / "datos"
            if datos.is_symlink() or datos.is_junction():
                raise MediaError("La carpeta datos de la copia no puede ser un enlace o una unión.")
            directories.remove("datos")
        for name in (*directories, *files):
            path = current_path / name
            if path.is_symlink() or path.is_junction():
                raise MediaError("El paquete o la copia contiene enlaces o uniones no permitidas.")
        for name in files:
            path = current_path / name
            if not path.is_file():
                raise MediaError("El paquete o la copia contiene un elemento que no es un archivo regular.")
            found.append((path.relative_to(root).as_posix(), path))
    return tuple(found)


def _unique_object(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def _read_manifest(package):
    manifest = package / UPDATE_MANIFEST
    if manifest.is_symlink() or manifest.is_junction() or not manifest.is_file():
        raise MediaError("La carpeta seleccionada no contiene actualizacion-mvs.json.")
    try:
        with manifest.open("rb") as source:
            raw = source.read(MAX_UPDATE_MANIFEST_BYTES + 1)
        if len(raw) > MAX_UPDATE_MANIFEST_BYTES:
            raise ValueError
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError) as error:
        raise MediaError("El manifiesto de actualización no se pudo leer o está dañado.") from error
    expected = {"format", "version", "kind", "mode", "new_version", "min_version", "changes", "files"}
    if (not isinstance(record, dict) or set(record) != expected or record.get("format") != UPDATE_FORMAT
            or type(record.get("version")) is not int or record["version"] != UPDATE_VERSION):
        raise MediaError("El manifiesto de actualización tiene un formato o una versión incompatible.")
    return record


def _manifest_files(record):
    if not isinstance(record["files"], list) or not record["files"]:
        raise MediaError("El manifiesto de actualización no contiene archivos.")
    files = []
    seen = set()
    for entry in record["files"]:
        if (not isinstance(entry, dict) or set(entry) != {"path", "size", "sha256"}
                or type(entry["size"]) is not int or entry["size"] < 0
                or not isinstance(entry["sha256"], str) or SHA256_PATTERN.fullmatch(entry["sha256"]) is None):
            raise MediaError("El manifiesto contiene un archivo de actualización inválido.")
        relative = _valid_relative_path(entry["path"])
        folded = relative.casefold()
        if folded in seen:
            raise MediaError("El manifiesto contiene rutas de archivo repetidas.")
        seen.add(folded)
        files.append(UpdateFile(relative, entry["size"], entry["sha256"]))
    if "version.txt" not in seen:
        raise MediaError("El paquete de actualización debe incluir version.txt.")
    return tuple(files)


def _hash_file(path, size, expected, cancel, advance=None, label=None):
    _check(cancel)
    try:
        if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_size != size:
            raise MediaError(f"El archivo {label or path.name} no coincide con el tamaño del manifiesto.")
        digest = hashlib.sha256()
        count = 0
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                _check(cancel)
                count += len(chunk)
                digest.update(chunk)
                if advance is not None:
                    advance(len(chunk))
    except MediaError:
        raise
    except OSError as error:
        raise MediaError(f"No se pudo leer el archivo {label or path.name} de la actualización.") from error
    if count != size or digest.hexdigest() != expected:
        raise MediaError(f"La huella de {label or path.name} no coincide con el manifiesto verificado.")


def _copy_verified(source, destination, size, expected, cancel, advance=None, label=None):
    _check(cancel)
    try:
        before = source.stat()
        if source.is_symlink() or source.is_junction() or not source.is_file() or before.st_size != size:
            raise MediaError(f"El archivo {label or source.name} de la actualización no está disponible.")
        digest = hashlib.sha256()
        count = 0
        with source.open("rb") as original, destination.open("xb") as output:
            while chunk := original.read(1024 * 1024):
                _check(cancel)
                count += len(chunk)
                digest.update(chunk)
                output.write(chunk)
                if advance is not None:
                    advance(len(chunk))
            output.flush()
            os.fsync(output.fileno())
        after = source.stat()
        if (count != size or digest.hexdigest() != expected
                or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
            raise MediaError(f"El archivo {label or source.name} cambió o su huella no coincide con el manifiesto.")
    except MediaError:
        raise
    except OSError as error:
        raise MediaError(f"No se pudo copiar {label or source.name} de la actualización.") from error
    _hash_file(destination, size, expected, cancel, None, label)


def _disk_free(path):
    probe = Path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError as error:
        raise MediaError("No se pudo comprobar el espacio disponible para la actualización.") from error


def plan_local_update(package, target, *, data_root=None, current_version=None, cancel=None, progress=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    _check(cancel)
    raw_package, raw_target = Path(package), Path(target)
    if raw_package.is_symlink() or raw_package.is_junction():
        raise MediaError("El paquete de actualización debe ser una carpeta local sin enlaces.")
    if raw_target.is_symlink() or raw_target.is_junction():
        raise MediaError("La carpeta de destino debe ser un directorio local existente.")
    try:
        package = raw_package.resolve(strict=True)
        target = raw_target.resolve(strict=True)
    except OSError as error:
        raise MediaError("Selecciona un paquete y una carpeta de destino disponibles.") from error
    if not package.is_dir():
        raise MediaError("El paquete de actualización debe ser una carpeta local sin enlaces.")
    if not target.is_dir():
        raise MediaError("La carpeta de destino debe ser un directorio local existente.")
    record = _read_manifest(package)
    kind = record["kind"]
    if kind not in ("aplicacion", "componente"):
        raise MediaError("El tipo de actualización debe ser aplicación o componente.")
    target_mode = deployment_mode(target)
    mode = record["mode"]
    if mode not in ("portable", "instalada", "cualquiera"):
        raise MediaError("El modo de destino del paquete no es válido.")
    if mode != "cualquiera" and mode != target_mode:
        raise MediaError("El paquete corresponde a una copia distinta de la carpeta de destino.")
    if target_mode == "desarrollo" and mode != "cualquiera":
        raise MediaError("La carpeta de destino no identifica una copia portable o instalada.")
    data_root = _data_root_for(target, target_mode, data_root)
    workspace = data_root / ".cache" / "updates"
    settings_path = data_root / "components" / "settings.ini"
    previous = current_version if current_version is not None else installed_version(target)
    _version_key(previous)
    new_version = record["new_version"]
    _version_key(new_version)
    minimum = record["min_version"]
    _version_key(minimum)
    if _version_key(previous) < _version_key(minimum):
        raise MediaError(f"La actualización requiere como mínimo la versión {minimum}; la versión actual es {previous}.")
    if _version_key(new_version) <= _version_key(previous):
        raise MediaError("La versión nueva debe ser posterior a la versión actual.")
    changes = record["changes"]
    if (not isinstance(changes, list) or not 1 <= len(changes) <= 50
            or any(not isinstance(item, str) or not item.strip() or len(item) > 300 or "\n" in item
                   or "\r" in item for item in changes)):
        raise MediaError("El manifiesto debe describir los cambios en una lista breve de texto.")
    changes = tuple(item.strip() for item in changes)
    files = _manifest_files(record)
    package_files = _walk_files(package)
    package_names = {relative for relative, _ in package_files}
    expected_names = {item.path for item in files}
    if package_names != expected_names | {UPDATE_MANIFEST}:
        raise MediaError("El paquete contiene archivos no declarados o le faltan archivos del manifiesto.")
    version_file = next(item for item in files if item.path.casefold() == "version.txt")
    try:
        package_version = (package / version_file.path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as error:
        raise MediaError("No se pudo leer version.txt del paquete de actualización.") from error
    if package_version != new_version:
        raise MediaError("version.txt del paquete no coincide con la versión nueva declarada.")
    total = sum(item.size for item in files)
    for item in files:
        _check(cancel)
        target_path = _safe_target_path(target, item.path)
        source = package / Path(*PurePosixPath(item.path).parts)
        if not source.is_file():
            raise MediaError("Falta un archivo declarado en el paquete de actualización.")
        if target_path.exists() and target_path.is_dir():
            raise MediaError("La actualización intenta reemplazar una carpeta con un archivo.")
    completed, last = 0, -1

    def advance(amount):
        nonlocal completed, last
        completed += amount
        value = min(99, int(99 * completed / max(1, total))) if total else 99
        if value != last:
            progress(value)
            last = value

    for item in files:
        source = package / Path(*PurePosixPath(item.path).parts)
        _hash_file(source, item.size, item.sha256, cancel, advance, item.path)
    backup_files = _walk_files(target, skip_data=target_mode == "portable")
    backup_bytes = sum(path.stat().st_size for _, path in backup_files if not path.is_symlink())
    settings_bytes = settings_path.stat().st_size if settings_path.is_file() else 0
    required = total + backup_bytes + settings_bytes
    free_target = _disk_free(target)
    free_workspace = _disk_free(workspace)
    if free_target < total or free_workspace < backup_bytes + settings_bytes:
        raise MediaError(
            f"No hay espacio suficiente para la actualización. Se requieren {required} bytes y hay "
            f"{min(free_target, free_workspace)} bytes libres.")
    progress(100)
    return UpdatePlan(
        package, target, data_root, workspace, kind, mode, target_mode, previous, new_version, changes, files,
        total, backup_bytes, settings_bytes, min(free_target, free_workspace),
        tuple(relative for relative, _ in backup_files), settings_path)


def _copy_old_file(source, destination, cancel, advance=None):
    _check(cancel)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        before = source.stat()
        digest = hashlib.sha256()
        count = 0
        with source.open("rb") as original, destination.open("xb") as output:
            while chunk := original.read(1024 * 1024):
                _check(cancel)
                count += len(chunk)
                digest.update(chunk)
                output.write(chunk)
                if advance is not None:
                    advance(len(chunk))
            output.flush()
            os.fsync(output.fileno())
        shutil.copystat(source, destination)
        after = source.stat()
    except OSError as error:
        raise MediaError(f"No se pudo respaldar el archivo {source.name} de la versión actual.") from error
    if (count != before.st_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
        raise MediaError(f"El archivo {source.name} cambió mientras se respaldaba la versión actual.")
    _hash_file(destination, count, digest.hexdigest(), cancel, None, source.name)
    return count, digest.hexdigest()


def _write_json(path, record):
    staging = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        staging.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def _copy_restore(source, destination, expected_size, expected_hash):
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        staging = destination.with_name(f".{destination.name}.restaurar-{uuid4().hex}.tmp")
        with source.open("rb") as original, staging.open("xb") as output:
            shutil.copyfileobj(original, output)
            output.flush()
            os.fsync(output.fileno())
        staging.replace(destination)
    except OSError as error:
        raise MediaError(f"No se pudo restaurar {destination.name} desde la copia de seguridad.") from error
    _hash_file(destination, expected_size, expected_hash, None, None, destination.name)


def _restore_from_marker(marker, marker_path):
    target = Path(marker["target"])
    backup_dir = Path(marker["backup_dir"])
    previous_dir = backup_dir / "anterior"
    old_files = {item["path"]: item for item in marker["old_files"]}
    for item in marker["new_files"]:
        relative = _valid_relative_path(item["path"])
        destination = target / Path(*PurePosixPath(relative).parts)
        if relative in old_files:
            old = old_files[relative]
            _copy_restore(previous_dir / Path(*PurePosixPath(relative).parts), destination,
                          old["size"], old["sha256"])
            for parent in destination.parents:
                if parent == target:
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break
        elif destination.is_file():
            destination.unlink()
            for parent in destination.parents:
                if parent == target:
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break
    config_backup = marker.get("config_backup", "")
    settings_path = Path(marker["settings_path"]) if marker.get("settings_path") else None
    if config_backup and settings_path is not None and Path(config_backup).is_file():
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_bytes(Path(config_backup).read_bytes())
    if marker.get("previous_version"):
        version_path = target / "version.txt"
        try:
            restored = version_path.read_text(encoding="utf-8").strip() if version_path.is_file() else None
        except (OSError, UnicodeError):
            restored = None
        if restored != marker["previous_version"]:
            raise MediaError("No se pudo confirmar la restauración de la versión anterior.")
    try:
        marker_path.unlink()
    except OSError as error:
        raise MediaError("Se restauró la versión anterior, pero no se pudo retirar el estado pendiente.") from error


def recover_pending_update(data_root):
    workspace = Path(data_root) / ".cache" / "updates"
    recovered = []
    if not workspace.is_dir():
        return ()
    for marker_path in sorted(workspace.glob("pending-*.json")):
        if marker_path.is_symlink() or marker_path.is_junction() or not marker_path.is_file():
            continue
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
            if not isinstance(marker, dict) or marker.get("format") != "mi-video-studio-actualizacion-pendiente":
                continue
            _restore_from_marker(marker, marker_path)
        except (OSError, ValueError, KeyError, MediaError) as error:
            raise MediaError(f"No se pudo recuperar una actualización pendiente: {error}") from error
        recovered.append(str(marker.get("previous_version", "")))
    return tuple(recovered)


def activate_local_update(plan, *, cancel=None, progress=None, verifier=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    if not isinstance(plan, UpdatePlan):
        raise MediaError("Revisa el plan de actualización antes de aplicarlo.")
    _check(cancel)
    if plan.target.is_symlink() or plan.target.is_junction() or not plan.target.is_dir():
        raise MediaError("La carpeta de destino ya no está disponible.")
    if installed_version(plan.target) != plan.previous_version:
        raise MediaError("La versión instalada cambió después de revisar la actualización. Vuelve a planificarla.")
    token = uuid4().hex
    backup_dir = plan.workspace / "backups" / f"{token}-{plan.previous_version}"
    previous_dir = backup_dir / "anterior"
    config_dir = backup_dir / "configuracion"
    marker_path = plan.workspace / f"pending-{token}.json"
    staging = plan.target / f".mvs-update-{token}"
    marker = None
    try:
        try:
            plan.workspace.mkdir(parents=True, exist_ok=True)
            config_dir.mkdir(parents=True, exist_ok=True)
            staging.mkdir()
        except OSError as error:
            raise MediaError("No se pudo preparar el espacio de trabajo de la actualización.") from error
        staged = 0
        last = -1

        def report_staged(amount):
            nonlocal staged, last
            staged += amount
            value = min(40, int(40 * staged / max(1, plan.total_bytes))) if plan.total_bytes else 40
            if value != last:
                progress(value)
                last = value

        for item in plan.files:
            _check(cancel)
            destination = staging / Path(*PurePosixPath(item.path).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = plan.package / Path(*PurePosixPath(item.path).parts)
            _copy_verified(source, destination, item.size, item.sha256, cancel, report_staged, item.path)
        backup_done = 0
        old_files = []
        last = -1

        def report_backup(amount):
            nonlocal backup_done, last
            backup_done += amount
            value = 40 + min(30, int(30 * backup_done / max(1, plan.backup_bytes))) if plan.backup_bytes else 70
            if value != last:
                progress(value)
                last = value

        for relative in plan.backup_files:
            _check(cancel)
            source = plan.target / Path(*PurePosixPath(relative).parts)
            destination = previous_dir / Path(*PurePosixPath(relative).parts)
            size, digest = _copy_old_file(source, destination, cancel, report_backup)
            old_files.append({"path": relative, "size": size, "sha256": digest})
        config_backup = None
        if plan.settings_path.is_file():
            try:
                config_backup = diagnostics.backup_preferences(plan.settings_path, config_dir)
            except OSError as error:
                raise MediaError(f"No se pudo respaldar la configuración compatible. {error}") from error
        marker_data = {
            "format": "mi-video-studio-actualizacion-pendiente",
            "version": 1,
            "target": str(plan.target),
            "backup_dir": str(backup_dir),
            "previous_version": plan.previous_version,
            "new_version": plan.new_version,
            "old_files": old_files,
            "new_files": [{"path": item.path} for item in plan.files],
            "settings_path": str(plan.settings_path),
            "config_backup": str(config_backup) if config_backup is not None else "",
        }
        _write_json(marker_path, marker_data)
        marker = marker_data
        _check(cancel)
        created_dirs = []
        try:
            for index, item in enumerate(plan.files, 1):
                _check(cancel)
                destination = _safe_target_path(plan.target, item.path)
                parent = destination.parent
                missing = []
                while parent != plan.target and not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for directory in reversed(missing):
                    directory.mkdir()
                    created_dirs.append(directory)
                os.replace(staging / Path(*PurePosixPath(item.path).parts), destination)
                progress(70 + int(15 * index / len(plan.files)))
            _check(cancel)
            for item in plan.files:
                _check(cancel)
                destination = plan.target / Path(*PurePosixPath(item.path).parts)
                _hash_file(destination, item.size, item.sha256, cancel, None, item.path)
            if (plan.target / "version.txt").read_text(encoding="utf-8").strip() != plan.new_version:
                raise MediaError("La versión activada no coincide con la versión nueva.")
            if verifier is not None:
                verifier(plan)
            progress(100)
        except Exception as error:
            try:
                _restore_from_marker(marker, marker_path)
            except Exception as rollback_error:
                raise MediaError(
                    f"La actualización falló y la recuperación también tuvo problemas: {rollback_error}") from error
            if isinstance(error, Cancelled):
                raise Cancelled("Actualización cancelada; se restauró la versión anterior.") from error
            raise MediaError(f"La actualización falló y se restauró la versión anterior. {error}") from error
        else:
            marker_path.unlink(missing_ok=True)
            return UpdateResult(plan.previous_version, plan.new_version, backup_dir, config_backup,
                                len(plan.files), plan.changes)
    except Exception:
        if marker is None:
            shutil.rmtree(backup_dir, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if marker is not None and not marker_path.exists():
            try:
                (plan.workspace / "backups").mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
