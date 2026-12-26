"""Intercambio local y selectivo de preferencias portables."""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event

from PySide6.QtCore import QSettings

from . import diagnostics
from .brand_dictionary import read_profiles
from .edit_settings import ExportProfile
from .media import Cancelled, MediaError, components_root
from .subtitles import CaptionStyle

PREFERENCES_FORMAT = "mi-video-studio-preferencias"
PREFERENCES_VERSION = 1
PREFERENCES_MANIFEST = "preferencias-mvs.json"
MAX_PREFERENCES_BYTES = 4 * 1024 * 1024
EXCLUDED_PREFERENCES = (
    "assistant/executable",
    "export_encoder",
    "ffmpeg_folder",
    "library/favorites",
    "library/recent_use",
    "projects/recent",
    "storage/exports",
    "workspace/editor_sizes",
    "workspace/timeline_sizes",
)
PREFERENCE_KEYS = (
    "assistant/enabled",
    "assistant/engine",
    "assistant/model",
    "captions/brandDictionaries",
    "captions/styles",
    "export/profiles",
)


@dataclass(frozen=True)
class PreferencesImportPlan:
    source: Path
    values: tuple[tuple[str, object], ...]
    total_bytes: int

    @property
    def keys(self):
        return tuple(key for key, _ in self.values)

    def as_dict(self):
        return dict(self.values)


@dataclass(frozen=True)
class PreferencesImportResult:
    applied: tuple[str, ...]
    backup: Path | None


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Transferencia de preferencias cancelada.")


def _settings(settings):
    if hasattr(settings, "value") and hasattr(settings, "setValue"):
        return settings
    return QSettings(str(settings), QSettings.Format.IniFormat)


def _settings_path(settings):
    return Path(settings.fileName())


def _types(key):
    return "bool" if key == "assistant/enabled" else "string"


def _validate_styles(raw):
    try:
        entries = json.loads(raw)
        if not isinstance(entries, list):
            raise ValueError
        names = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError
            style = CaptionStyle(**entry)
            if style.name.casefold() in names:
                raise ValueError
            names.add(style.name.casefold())
    except (TypeError, ValueError) as error:
        raise ValueError("Los estilos guardados no tienen un formato válido.") from error
    return entries


def _validate_dictionaries(raw):
    read_profiles(raw)


def _parse_profiles(raw):
    try:
        values = json.loads(raw)
        if not isinstance(values, dict):
            raise ValueError
        for name, data in values.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(data, dict):
                raise ValueError
            ExportProfile(**data)
    except (TypeError, ValueError) as error:
        raise ValueError("Los perfiles de exportación no tienen un formato válido.") from error
    return values


def _validate_profiles(raw):
    values = _parse_profiles(raw)
    if any("encoder" in data for data in values.values()):
        raise ValueError("Los perfiles de exportación importados no pueden incluir codificador local.")
    return values


def _validate_string(key, value, *, limit=300):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value
            or "/" in value or "\\" in value):
        raise ValueError(f"La preferencia {key} no es válida.")
    return value


def _validate_value(key, value):
    if key == "captions/styles":
        if not isinstance(value, str):
            raise ValueError
        _validate_styles(value)
    elif key == "captions/brandDictionaries":
        if not isinstance(value, str):
            raise ValueError
        _validate_dictionaries(value)
    elif key == "export/profiles":
        if not isinstance(value, str):
            raise ValueError
        _validate_profiles(value)
    elif key == "assistant/enabled":
        if type(value) is not bool:
            raise ValueError
    elif key in ("assistant/engine", "assistant/model"):
        _validate_string(key, value)
    else:
        raise ValueError("La preferencia no pertenece al catálogo portátil.")
    return value


def _encode(key, value):
    if _types(key) == "bool":
        return b"true" if value else b"false"
    return str(value).encode("utf-8")


def portable_values(settings):
    target = _settings(settings)
    values = {}
    for key in PREFERENCE_KEYS:
        try:
            if key == "captions/styles":
                raw = target.value(key, "", str)
                if raw:
                    _validate_styles(raw)
                    values[key] = raw
            elif key == "captions/brandDictionaries":
                raw = target.value(key, "", str)
                if raw:
                    _validate_dictionaries(raw)
                    values[key] = raw
            elif key == "export/profiles":
                raw = target.value(key, "", str)
                if raw:
                    profiles = _parse_profiles(raw)
                    clean = {name: {field: value for field, value in data.items() if field != "encoder"}
                             for name, data in profiles.items()}
                    if clean:
                        values[key] = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
            elif key == "assistant/enabled":
                if target.contains(key):
                    values[key] = bool(target.value(key, False, bool))
            elif key in ("assistant/engine", "assistant/model"):
                raw = target.value(key, "", str)
                if raw:
                    values[key] = _validate_string(key, raw)
        except (TypeError, ValueError):
            continue
    return values


def export_preferences(settings, destination, cancel=None, progress=None, *, overwrite=False):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    _check(cancel)
    target_settings = _settings(settings)
    values = portable_values(target_settings)
    entries = []
    for key in PREFERENCE_KEYS:
        if key not in values:
            continue
        value = values[key]
        encoded = _encode(key, value)
        entries.append({"key": key, "type": _types(key), "value": value, "size": len(encoded),
                        "sha256": hashlib.sha256(encoded).hexdigest()})
    manifest = {"format": PREFERENCES_FORMAT, "version": PREFERENCES_VERSION, "entries": entries}
    data = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(data) > MAX_PREFERENCES_BYTES:
        raise MediaError("Las preferencias seleccionadas superan el tamaño máximo del paquete.")
    destination = Path(os.path.abspath(destination))
    if destination.is_dir() or (os.path.lexists(destination) and not overwrite):
        raise MediaError("El destino ya existe. Elige otro archivo para exportar las preferencias.")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise MediaError("No se pudo crear la carpeta de destino de las preferencias.") from error
    _check(cancel)
    staging = None
    try:
        with NamedTemporaryFile("wb", dir=destination.parent, prefix=".mvs-preferencias-", delete=False) as file:
            file.write(data)
            staging = Path(file.name)
        staging.replace(destination)
    except OSError as error:
        if staging is not None:
            staging.unlink(missing_ok=True)
        raise MediaError("No se pudo escribir el paquete de preferencias.") from error
    progress(100)
    return destination


def _unique_object(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def plan_preferences_import(bundle, cancel=None, progress=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    _check(cancel)
    raw_source = Path(bundle)
    if raw_source.is_symlink() or raw_source.is_junction():
        raise MediaError("Selecciona un archivo de preferencias local sin enlaces.")
    try:
        source = raw_source.resolve(strict=True)
    except OSError as error:
        raise MediaError("Selecciona un archivo de preferencias disponible.") from error
    if not source.is_file():
        raise MediaError("Selecciona un archivo de preferencias local sin enlaces.")
    try:
        with source.open("rb") as file:
            raw = file.read(MAX_PREFERENCES_BYTES + 1)
        if len(raw) > MAX_PREFERENCES_BYTES:
            raise ValueError
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if (not isinstance(manifest, dict)
                or set(manifest) != {"format", "version", "entries"}
                or manifest.get("format") != PREFERENCES_FORMAT
                or type(manifest.get("version")) is not int or manifest["version"] != PREFERENCES_VERSION
                or not isinstance(manifest.get("entries"), list)):
            raise ValueError
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError) as error:
        raise MediaError("El manifiesto de preferencias tiene un formato o una versión incompatible.") from error
    entries = []
    seen = set()
    total = 0
    for entry in manifest["entries"]:
        _check(cancel)
        try:
            if (not isinstance(entry, dict)
                    or set(entry) != {"key", "type", "value", "size", "sha256"}
                    or entry["key"] not in PREFERENCE_KEYS or entry["key"] in seen
                    or entry["type"] != _types(entry["key"])
                    or type(entry["size"]) is not int or entry["size"] <= 0):
                raise ValueError
            value = _validate_value(entry["key"], entry["value"])
            encoded = _encode(entry["key"], value)
            if entry["size"] != len(encoded) or entry["sha256"] != hashlib.sha256(encoded).hexdigest():
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise MediaError("El paquete de preferencias contiene entradas inválidas o huellas incorrectas.") from error
        seen.add(entry["key"])
        total += len(encoded)
        entries.append((entry["key"], value))
    progress(100)
    return PreferencesImportPlan(source, tuple(entries), total)


def import_preferences(plan, settings, *, backup_root=None, cancel=None, progress=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    if not isinstance(plan, PreferencesImportPlan):
        raise MediaError("Revisa el paquete de preferencias antes de importarlo.")
    _check(cancel)
    target = _settings(settings)
    path = _settings_path(target)
    try:
        backup = diagnostics.backup_preferences(path, backup_root) if path.is_file() else None
    except OSError as error:
        raise MediaError(f"No se pudo respaldar la configuración actual. {error}") from error
    try:
        for key, value in plan.values:
            _check(cancel)
            target.setValue(key, value)
        target.sync()
        if target.status() != QSettings.Status.NoError:
            raise OSError("No se pudieron guardar las preferencias importadas.")
    except Exception:
        try:
            target.clear()
            target.sync()
            if backup is not None:
                path.write_bytes(backup.read_bytes())
        except OSError:
            pass
        raise
    progress(100)
    return PreferencesImportResult(plan.keys, backup)
