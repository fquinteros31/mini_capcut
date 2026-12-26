"""Modelos de IA locales con revisión y huellas de origen fijas."""

import hashlib
import json
import logging
import os
import shutil
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Event
from urllib.request import urlopen
from uuid import uuid4

from .media import Cancelled, MediaError, components_root

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    digest: str


@dataclass(frozen=True)
class Model:
    label: str
    license: str
    repo: str
    revision: str
    files: tuple[ModelFile, ...]

    @property
    def directory(self):
        return self._in_folder(components_root() / "models")

    def _in_folder(self, root):
        return root / self.repo.split("/")[-1] / self.revision

    def _locations(self):
        shared = shared_models_folder()
        return (self.directory, self._in_folder(shared)) if shared else (self.directory,)

    def locations(self):
        return self._locations()

    def _complete(self, directory):
        try:
            return all((directory / file.name).stat().st_size == file.size for file in self.files)
        except OSError:
            return False

    def available_directory(self):
        return next((directory for directory in self._locations() if self._complete(directory)), None)

    def available(self):
        return self.available_directory() is not None


WHISPER_BASE = Model("Whisper Base", "MIT", "Systran/faster-whisper-base", "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66", (
    ModelFile("config.json", 2309, "867cf1a0fece1394e01d55e287ba2f09a577c046"),
    ModelFile("tokenizer.json", 2203239, "7818adb6de9fa3064d3ff81226fdd675be1f6344"),
    ModelFile("vocabulary.txt", 459861, "c9074644d9d1205686f16d411564729461324b75"),
    ModelFile("model.bin", 145217532, "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"),
))
WHISPER = Model("Whisper Small", "MIT", "Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120", (
    ModelFile("config.json", 2370, "e5047537059bd8f182d9ca64c470201585015187"),
    ModelFile("tokenizer.json", 2203239, "7818adb6de9fa3064d3ff81226fdd675be1f6344"),
    ModelFile("vocabulary.txt", 459861, "c9074644d9d1205686f16d411564729461324b75"),
    ModelFile("model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
))
WHISPER_TINY = Model("Whisper Tiny", "MIT", "Systran/faster-whisper-tiny", "d90ca5fe260221311c53c58e660288d3deb8d356", (
    ModelFile("config.json", 2249, "3baa18e2b321a2f489614607852a729fcd516480"),
    ModelFile("tokenizer.json", 2203239, "7818adb6de9fa3064d3ff81226fdd675be1f6344"),
    ModelFile("vocabulary.txt", 459861, "c9074644d9d1205686f16d411564729461324b75"),
    ModelFile("model.bin", 75538270, "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"),
))
WHISPER_MEDIUM = Model("Whisper Medium", "MIT", "Systran/faster-whisper-medium", "08e178d48790749d25932bbc082711ddcfdfbc4f", (
    ModelFile("config.json", 2257, "242aa06a480a7b5509375c645097e87af5136774"),
    ModelFile("tokenizer.json", 2203239, "7818adb6de9fa3064d3ff81226fdd675be1f6344"),
    ModelFile("vocabulary.txt", 459861, "c9074644d9d1205686f16d411564729461324b75"),
    ModelFile("model.bin", 1527906378, "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"),
))
SPEECH_MODELS = (WHISPER, WHISPER_BASE, WHISPER_TINY, WHISPER_MEDIUM)
HUMAN = Model("PP-HumanSeg", "Apache 2.0", "opencv/human_segmentation_pphumanseg", "e876e63603f6c65c1a22576bfd5fc7c07ecf9eb9", (
    ModelFile("LICENSE", 11437, "94255ff454525b339c7241e8c9bce3cc7d24f3c6"),
    ModelFile("human_segmentation_pphumanseg_2023mar.onnx", 6163938,
              "552d8a984054e59b5d773d24b9b12022b22046ceb2bbc4c9aaeaceb36a9ddf24"),
))

_MODEL_SOURCE = "carpeta-de-modelos.txt"
MODEL_BUNDLE_FORMAT = "mi-video-studio-modelos"
MODEL_BUNDLE_VERSION = 1
MODEL_BUNDLE_MANIFEST = "modelos-mvs.json"
MAX_MODEL_MANIFEST_BYTES = 1_000_000
MODEL_CATALOG = (*SPEECH_MODELS, HUMAN)


@dataclass(frozen=True)
class BundleModel:
    model: Model
    directory: Path


@dataclass(frozen=True)
class ModelImportPlan:
    bundle: Path
    packages: tuple[BundleModel, ...]
    install: tuple[Model, ...]
    total_bytes: int

    @property
    def skipped(self):
        installed = set(self.install)
        return tuple(package.model for package in self.packages if package.model not in installed)


@dataclass(frozen=True)
class ModelImportResult:
    installed: tuple[str, ...]
    skipped: tuple[str, ...]


def shared_models_folder():
    try:
        value = (components_root() / _MODEL_SOURCE).read_text(encoding="utf-8").strip()
        folder = Path(value)
        return folder if folder.is_absolute() else None
    except (OSError, ValueError):
        return None


def set_shared_models_folder(folder):
    config = components_root() / _MODEL_SOURCE
    if folder is None:
        config.unlink(missing_ok=True)
        return
    folder = Path(folder).resolve()
    local = (components_root() / "models").resolve()
    candidates = (folder, folder / "models", folder / "components" / "models",
                  folder / "datos" / "components" / "models")
    location = next((root for root in candidates if any(model._complete(model._in_folder(root))
                                                         for model in (*SPEECH_MODELS, HUMAN))), None)
    if location is None:
        raise MediaError("No se encontró un modelo completo. Selecciona la carpeta de modelos de otra copia de Mi Video Studio.")
    if location.resolve() == local:
        raise MediaError("Esta carpeta ya pertenece a esta copia de Mi Video Studio.")
    config.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=config.parent, delete=False) as staging:
        temporary = Path(staging.name)
        try:
            staging.write(str(location))
            staging.close()
            temporary.replace(config)
        finally:
            temporary.unlink(missing_ok=True)


def _digest(file):
    if len(file.digest) == 64:
        return hashlib.sha256()
    return hashlib.sha1(f"blob {file.size}\0".encode("ascii"), usedforsecurity=False)


def _check_files(model, directory, cancel):
    for file in model.files:
        if cancel.is_set():
            raise Cancelled("Verificación del modelo cancelada.")
        path = directory / file.name
        digest = _digest(file)
        try:
            with path.open("rb") as source:
                while chunk := source.read(512 * 1024):
                    if cancel.is_set():
                        raise Cancelled("Verificación del modelo cancelada.")
                    digest.update(chunk)
        except OSError as error:
            raise MediaError(f"Falta un archivo de {model.label}. Descárgalo en Componentes y dependencias.") from error
        if digest.hexdigest() != file.digest:
            raise MediaError(f"El archivo {file.name} de {model.label} está dañado. Descarga el modelo otra vez.")


def check_model(model, cancel):
    error = None
    for directory in model._locations():
        if model._complete(directory):
            try:
                _check_files(model, directory, cancel)
            except Cancelled:
                raise
            except MediaError as damaged:
                error = damaged
            else:
                return directory
    if error is not None:
        raise error
    raise MediaError(f"Faltan archivos completos de {model.label}. Descarga el modelo o revisa la carpeta vinculada.")


def _valid_existing(file, directory):
    existing = Path(directory) / file.name
    try:
        if not existing.is_file() or existing.stat().st_size != file.size:
            return False
        digest = _digest(file)
        with existing.open("rb") as source:
            while chunk := source.read(512 * 1024):
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == file.digest


def install_model(model, cancel, progress):
    from .component_catalog import (ComponentStatus, component_for_model, component_key_for_model, component_lock,
                                   ensure_free_space, minimal_model_test, record_result)
    if cancel.is_set():
        raise Cancelled("Descarga del modelo cancelada.")
    if model.available():
        try:
            check_model(model, cancel)
        except Cancelled:
            raise
        except MediaError:
            pass
        else:
            progress(100)
            return model.label
    parent = model.directory.parent
    lock_root = model.directory.parents[2]
    with component_lock(component_key_for_model(model), model.label, root=lock_root):
        if model.available():
            try:
                check_model(model, cancel)
            except Cancelled:
                raise
            except MediaError:
                pass
            else:
                progress(100)
                return model.label
        if cancel.is_set():
            raise Cancelled("Descarga del modelo cancelada.")
        parent.mkdir(parents=True, exist_ok=True)
        ensure_free_space(parent, sum(file.size for file in model.files), model.label)
        completed = 0
        expected = sum(file.size for file in model.files)
        last_update = -1
        with TemporaryDirectory(dir=parent, prefix=".mvs-modelo-") as temporary:
            staging_dir = Path(temporary) / "conjunto"
            staging_dir.mkdir()
            for file in model.files:
                if cancel.is_set():
                    raise Cancelled("Descarga del modelo cancelada.")
                destination = staging_dir / file.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if _valid_existing(file, model.directory):
                    shutil.copy2(model.directory / file.name, destination)
                    completed += file.size
                    position = min(99, round(completed * 100 / expected)) if expected else 99
                    if position != last_update:
                        progress(position)
                        last_update = position
                    continue
                url = f"https://huggingface.co/{model.repo}/resolve/{model.revision}/{file.name}?download=true"
                staging = NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False)
                temporary_file = Path(staging.name)
                try:
                    digest = _digest(file)
                    received = 0
                    with staging, urlopen(url, timeout=25) as source:
                        while chunk := source.read(256 * 1024):
                            if cancel.is_set():
                                raise Cancelled("Descarga del modelo cancelada.")
                            received += len(chunk)
                            if received > file.size:
                                raise MediaError(f"La descarga de {file.name} excedió el tamaño previsto.")
                            digest.update(chunk)
                            staging.write(chunk)
                            position = min(99, round((completed + received) * 100 / expected)) if expected else 99
                            if position != last_update:
                                progress(position)
                                last_update = position
                    if received != file.size or digest.hexdigest() != file.digest:
                        raise MediaError(f"La descarga de {file.name} no coincide con la huella publicada.")
                    temporary_file.replace(destination)
                    completed += received
                finally:
                    temporary_file.unlink(missing_ok=True)
            if cancel.is_set():
                raise Cancelled("Descarga del modelo cancelada.")
            _check_files(model, staging_dir, cancel)
            minimal_model_test(model, staging_dir, cancel)
            if cancel.is_set():
                raise Cancelled("Descarga del modelo cancelada.")
            destination = model.directory
            backup = destination.with_name(f".{destination.name}.respaldo-{uuid4().hex[:10]}")
            had_old = destination.exists()
            if had_old:
                destination.rename(backup)
            try:
                staging_dir.rename(destination)
            except OSError:
                if had_old and backup.exists() and not destination.exists():
                    backup.rename(destination)
                raise
            else:
                if backup.exists():
                    try:
                        shutil.rmtree(backup)
                    except OSError as error:
                        LOG.warning("No se pudo retirar el respaldo anterior de %s: %s", model.label, error)
                try:
                    record_result(component_for_model(model), ComponentStatus.VERIFIED,
                                  f"{model.label} instalado y verificado.", location=destination)
                except OSError as error:
                    LOG.warning("No se pudo guardar la última prueba de %s: %s", model.label, error)
        progress(100)
        return model.label


def _transfer_check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Transferencia de modelos cancelada.")


def _model_file_relative(model, file):
    return Path("archivos") / model.repo.split("/")[-1] / model.revision / file.name


def _safe_bundle_file(root, relative, cancel):
    _transfer_check(cancel)
    candidate = root / relative
    try:
        if not candidate.is_file():
            raise MediaError(f"Falta el archivo {relative.as_posix()} del paquete de modelos.")
        cursor = candidate
        while cursor != root:
            if cursor.is_symlink() or cursor.is_junction():
                raise MediaError("El paquete de modelos contiene enlaces o uniones no permitidas.")
            cursor = cursor.parent
        if not candidate.resolve(strict=True).is_relative_to(root):
            raise MediaError("El paquete de modelos contiene una ruta fuera de su carpeta.")
    except OSError as error:
        raise MediaError(f"No se pudo leer {relative.as_posix()} del paquete de modelos.") from error
    return candidate


def _verify_model_file(path, file, cancel, advance=None):
    _transfer_check(cancel)
    try:
        if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_size != file.size:
            raise MediaError(f"El archivo {file.name} no coincide con el tamaño del catálogo local.")
        digest = _digest(file)
        total = 0
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                _transfer_check(cancel)
                digest.update(chunk)
                total += len(chunk)
                if advance is not None:
                    advance(len(chunk))
    except MediaError:
        raise
    except OSError as error:
        raise MediaError(f"No se pudo leer el archivo {file.name} del paquete de modelos.") from error
    if total != file.size or digest.hexdigest() != file.digest:
        raise MediaError(f"La huella de {file.name} no coincide con el catálogo local.")


def _copy_model_file(source, destination, file, label, cancel, advance):
    _transfer_check(cancel)
    try:
        before = source.stat()
        if source.is_symlink() or source.is_junction() or not source.is_file() or before.st_size != file.size:
            raise MediaError(f"El archivo {file.name} de {label} no está disponible.")
        digest = _digest(file)
        count = 0
        with source.open("rb") as original, destination.open("xb") as output:
            while chunk := original.read(1024 * 1024):
                _transfer_check(cancel)
                count += len(chunk)
                digest.update(chunk)
                output.write(chunk)
                if advance is not None:
                    advance(len(chunk))
            output.flush()
            os.fsync(output.fileno())
        after = source.stat()
        if (count != file.size or digest.hexdigest() != file.digest
                or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
            raise MediaError(f"El archivo {file.name} de {label} cambió o no coincide con el catálogo local.")
    except MediaError:
        raise
    except OSError as error:
        raise MediaError(f"No se pudo copiar {file.name} de {label}.") from error
    _verify_model_file(destination, file, cancel)


def _manifest_object(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def _read_model_manifest(root):
    manifest = root / MODEL_BUNDLE_MANIFEST
    if manifest.is_symlink() or manifest.is_junction() or not manifest.is_file():
        raise MediaError("La carpeta seleccionada no contiene un paquete de modelos válido.")
    try:
        with manifest.open("rb") as source:
            raw = source.read(MAX_MODEL_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MODEL_MANIFEST_BYTES:
            raise ValueError
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_manifest_object)
        if (not isinstance(record, dict) or set(record) != {"format", "version", "models"}
                or record.get("format") != MODEL_BUNDLE_FORMAT or type(record.get("version")) is not int
                or record["version"] != MODEL_BUNDLE_VERSION or not isinstance(record.get("models"), list)):
            raise ValueError
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError) as error:
        raise MediaError("El manifiesto de modelos tiene un formato o una versión incompatible.") from error
    return record["models"]


def _bundle_files(root):
    found = []
    for current, directories, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        for name in (*directories, *files):
            path = current_path / name
            if path.is_symlink() or path.is_junction():
                raise MediaError("El paquete de modelos contiene enlaces o uniones no permitidas.")
        for name in files:
            path = current_path / name
            if not path.is_file():
                raise MediaError("El paquete de modelos contiene un elemento que no es un archivo regular.")
            found.append(path.relative_to(root).as_posix())
    return set(found)


def _local_model_ready(model, cancel):
    directory = model.directory
    if not model._complete(directory):
        return False
    try:
        _check_files(model, directory, cancel)
    except Cancelled:
        raise
    except MediaError:
        return False
    return True


def export_models(destination, models=None, cancel=None, progress=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    if models is None:
        selected = []
        for model in MODEL_CATALOG:
            _transfer_check(cancel)
            if model.available_directory() is not None:
                selected.append(model)
        if not selected:
            raise MediaError("No hay modelos disponibles para exportar.")
    else:
        selected = list(models)
    if not selected or len(set(selected)) != len(selected) or any(model not in MODEL_CATALOG for model in selected):
        raise MediaError("Selecciona modelos distintos y conocidos por el catálogo local.")
    verified = []
    for model in selected:
        _transfer_check(cancel)
        verified.append((model, check_model(model, cancel)))
    destination = Path(os.path.abspath(destination))
    if os.path.lexists(destination):
        raise MediaError("El destino ya existe. Elige otra carpeta para exportar los modelos.")
    parent = destination.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise MediaError("No se pudo crear la carpeta de destino de los modelos.") from error
    total = sum(file.size for model, _ in verified for file in model.files)
    try:
        free = shutil.disk_usage(parent).free
    except OSError as error:
        raise MediaError("No se pudo comprobar el espacio para exportar los modelos.") from error
    if free < total + 65536:
        raise MediaError("No hay espacio suficiente para exportar los modelos a esa carpeta.")
    completed, last = 0, -1

    def advance(amount):
        nonlocal completed, last
        completed += amount
        value = min(99, int(99 * completed / max(1, total))) if total else 99
        if value != last:
            progress(value)
            last = value

    with TemporaryDirectory(dir=parent, prefix=".mvs-modelos-export-") as temporary:
        folder = Path(temporary) / "paquete"
        folder.mkdir()
        entries = []
        for model, source_dir in verified:
            files = []
            for file in model.files:
                _transfer_check(cancel)
                relative = _model_file_relative(model, file)
                target = folder / Path(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                _copy_model_file(Path(source_dir) / file.name, target, file, model.label, cancel, advance)
                files.append({"name": file.name, "size": file.size, "digest": file.digest,
                              "path": relative.as_posix()})
            entries.append({"repo": model.repo, "revision": model.revision, "label": model.label,
                            "files": files})
        manifest = {"format": MODEL_BUNDLE_FORMAT, "version": MODEL_BUNDLE_VERSION, "models": entries}
        (folder / MODEL_BUNDLE_MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
        _transfer_check(cancel)
        if os.path.lexists(destination):
            raise MediaError("El destino ya existe. Elige otra carpeta para exportar los modelos.")
        folder.rename(destination)
    progress(100)
    return destination


def plan_model_import(bundle, cancel=None, progress=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    _transfer_check(cancel)
    source_folder = Path(bundle)
    if source_folder.is_symlink() or source_folder.is_junction():
        raise MediaError("El paquete de modelos debe ser una carpeta local sin enlaces.")
    try:
        root = source_folder.resolve(strict=True)
    except OSError as error:
        raise MediaError("Selecciona una carpeta de modelos disponible.") from error
    if not root.is_dir():
        raise MediaError("El paquete de modelos debe ser una carpeta local sin enlaces.")
    records = _read_model_manifest(root)
    if not records or len(records) > len(MODEL_CATALOG):
        raise MediaError("El manifiesto de modelos no contiene una selección válida.")
    catalog = {(model.repo, model.revision): model for model in MODEL_CATALOG}
    packages = []
    seen_models = set()
    expected_files = []
    for record in records:
        _transfer_check(cancel)
        try:
            if (not isinstance(record, dict) or set(record) != {"repo", "revision", "label", "files"}
                    or not isinstance(record["files"], list)):
                raise ValueError
            model = catalog.get((record["repo"], record["revision"]))
            if model is None or record["label"] != model.label:
                raise MediaError("El paquete contiene un modelo o una revisión que no pertenece al catálogo local.")
            if model in seen_models:
                raise ValueError
            seen_models.add(model)
            file_records = {}
            for item in record["files"]:
                if not isinstance(item, dict) or set(item) != {"name", "size", "digest", "path"}:
                    raise ValueError
                name = item["name"]
                if name in file_records:
                    raise ValueError
                file_records[name] = item
            expected = {file.name: file for file in model.files}
            if set(file_records) != set(expected):
                raise MediaError(f"El paquete no contiene exactamente los archivos de {model.label}.")
            for name, file in expected.items():
                item = file_records[name]
                relative = _model_file_relative(model, file)
                if (type(item["size"]) is not int or item["size"] != file.size or item["digest"] != file.digest
                        or item["path"] != relative.as_posix()):
                    raise MediaError(f"El archivo {name} no coincide con el catálogo confiable local.")
                expected_files.append((model, file, relative))
            packages.append(BundleModel(model, root / "archivos" / model.repo.split("/")[-1] / model.revision))
        except MediaError:
            raise
        except (KeyError, TypeError, ValueError) as error:
            raise MediaError("El manifiesto de modelos contiene entradas inválidas.") from error
    expected_names = {relative.as_posix() for _, _, relative in expected_files}
    if _bundle_files(root) != expected_names | {MODEL_BUNDLE_MANIFEST}:
        raise MediaError("El paquete de modelos contiene archivos no declarados o le faltan archivos.")
    total = sum(file.size for _, file, _ in expected_files)
    completed, last = 0, -1

    def advance(amount):
        nonlocal completed, last
        completed += amount
        value = min(99, int(99 * completed / max(1, total))) if total else 99
        if value != last:
            progress(value)
            last = value

    for model, file, relative in expected_files:
        source = _safe_bundle_file(root, relative, cancel)
        _verify_model_file(source, file, cancel, advance)
    install = tuple(package.model for package in packages if not _local_model_ready(package.model, cancel))
    progress(100)
    return ModelImportPlan(root, tuple(packages), install, total)


def import_models(plan, cancel=None, progress=None):
    cancel = cancel if cancel is not None else Event()
    progress = progress if progress is not None else (lambda _: None)
    if not isinstance(plan, ModelImportPlan):
        raise MediaError("Revisa el paquete de modelos antes de importarlo.")
    skipped = tuple(package.model.label for package in plan.packages if package.model not in plan.install)
    if not plan.install:
        progress(100)
        return ModelImportResult((), skipped)
    packages = {package.model: package for package in plan.packages}
    if any(model not in packages for model in plan.install) or any(model not in MODEL_CATALOG for model in plan.install):
        raise MediaError("El plan de modelos no coincide con el catálogo local.")
    from .component_catalog import (ComponentStatus, component_for_model, component_key_for_model,
                                   component_lock, ensure_free_space, minimal_model_test, record_result)
    _transfer_check(cancel)
    root = Path(plan.bundle).resolve(strict=True)
    local_root = components_root() / "models"
    if local_root.is_symlink() or local_root.is_junction():
        raise MediaError("La carpeta local de modelos está redirigida. Revísala antes de importar.")
    total = sum(file.size for model in plan.install for file in model.files)
    ensure_free_space(local_root, total, "importación de modelos")
    try:
        local_root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise MediaError("No se pudo preparar la carpeta local de modelos.") from error
    completed, last = 0, -1

    def advance(amount):
        nonlocal completed, last
        completed += amount
        value = min(99, int(99 * completed / max(1, total))) if total else 99
        if value != last:
            progress(value)
            last = value

    with ExitStack() as stack:
        for model in plan.install:
            stack.enter_context(component_lock(component_key_for_model(model), model.label, root=components_root()))
        with TemporaryDirectory(dir=local_root, prefix=".mvs-importar-") as temporary:
            stages = {}
            for model in plan.install:
                _transfer_check(cancel)
                stage = Path(temporary) / f"{model.repo.split('/')[-1]}-{model.revision[:12]}"
                stage.mkdir()
                for file in model.files:
                    relative = _model_file_relative(model, file)
                    source = _safe_bundle_file(root, relative, cancel)
                    _copy_model_file(source, stage / file.name, file, model.label, cancel, advance)
                    _transfer_check(cancel)
                minimal_model_test(model, stage, cancel)
                stages[model] = stage
            _transfer_check(cancel)
            activated = []
            try:
                for model in plan.install:
                    destination = model.directory
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    backup = destination.with_name(f".{destination.name}.respaldo-{uuid4().hex[:10]}")
                    had_old = destination.exists()
                    if had_old:
                        destination.rename(backup)
                    try:
                        stages[model].rename(destination)
                    except OSError:
                        if had_old and backup.exists() and not destination.exists():
                            backup.rename(destination)
                        raise
                    activated.append((model, destination, backup, had_old))
            except Exception:
                for model, destination, backup, had_old in reversed(activated):
                    try:
                        if destination.exists():
                            shutil.rmtree(destination)
                        if backup.exists():
                            backup.rename(destination)
                    except OSError:
                        LOG.exception("No se pudo revertir la importación de %s", model.label)
                raise
            installed = []
            for model, destination, backup, had_old in activated:
                if backup.exists():
                    try:
                        shutil.rmtree(backup)
                    except OSError as error:
                        LOG.warning("No se pudo retirar el respaldo anterior de %s: %s", model.label, error)
                try:
                    record_result(component_for_model(model), ComponentStatus.VERIFIED,
                                  f"{model.label} importado sin conexión y verificado.", location=destination)
                except OSError as error:
                    LOG.warning("No se pudo guardar la última prueba de %s: %s", model.label, error)
                installed.append(model.label)
    progress(100)
    return ModelImportResult(tuple(installed), skipped)
