"""Modelos de IA locales con revisión y huellas de origen fijas."""

import hashlib
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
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
