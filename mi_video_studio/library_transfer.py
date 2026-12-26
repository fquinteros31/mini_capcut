"""Intercambio local de fichas y recursos de la biblioteca."""

import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import library
from .managed_assets import file_signature, matches_content
from .media import Cancelled, MediaError, publish_output
from .project_copy import copy_verified, project_folder

MANIFEST = "biblioteca.json"
VERSION = 1
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
ASSET_NAME = re.compile(r"[a-f0-9]{64}\.[a-z0-9]+")
MEDIA_FORMATS = ("mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,flv,asf,ogg,mxf,ivf,"
                 "gif,apng,png_pipe,jpeg_pipe,webp_pipe,bmp_pipe,tiff_pipe")


@dataclass(frozen=True)
class TransferAsset:
    filename: str
    size: int

    @property
    def digest(self):
        return self.filename.partition(".")[0]


@dataclass(frozen=True)
class ImportPlan:
    directory: Path
    assets: tuple[tuple[TransferAsset, str], ...]
    additions: tuple[library.LibraryEntry, ...]
    observed: tuple[tuple[str, bool, library.LibraryEntry | None], ...]
    skipped: int
    collisions: int


def _check(cancel):
    if cancel.is_set():
        raise Cancelled("Transferencia de biblioteca cancelada.")


def _directory(directory):
    path = Path(os.path.abspath(directory))
    path = library._internal_path(Path(path.anchor), *path.parts[1:])
    if not path.is_dir():
        raise MediaError("Selecciona una carpeta de biblioteca disponible.")
    return path.resolve(strict=True)


def _separate(path):
    local = library.library_root().resolve()
    if path.is_relative_to(local) or local.is_relative_to(path):
        raise MediaError("Selecciona una carpeta separada de la biblioteca local.")


def _space(parent, total):
    if shutil.disk_usage(parent).free < total:
        raise MediaError("No hay espacio suficiente para los recursos de la biblioteca.")


def _advance(total, progress):
    done = 0
    previous = -1

    def report(amount):
        nonlocal done, previous
        done += amount
        value = min(99, 99 * done // max(1, total))
        if value != previous:
            progress(value)
            previous = value

    return report


def _unique_object(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def _read(folder):
    manifest = library._internal_path(folder, MANIFEST)
    if not manifest.is_file():
        raise MediaError("La carpeta seleccionada no contiene biblioteca.json.")
    try:
        with manifest.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if (not isinstance(record, dict) or set(record) != {"version", "entries", "assets"}
                or type(record["version"]) is not int or record["version"] != VERSION):
            raise MediaError("El manifiesto de biblioteca tiene un formato o una versión incompatible.")
        if not isinstance(record["entries"], list) or not isinstance(record["assets"], dict):
            raise ValueError
        entries = tuple(library.LibraryEntry(**item) for item in record["entries"])
        assets = tuple(TransferAsset(name, size) for name, size in record["assets"].items())
        if (len({entry.identifier for entry in entries}) != len(entries)
                or any(not ASSET_NAME.fullmatch(asset.filename) or type(asset.size) is not int or asset.size <= 0
                       for asset in assets)
                or len({asset.digest for asset in assets}) != len(assets)
                or {entry.asset for entry in entries} != {asset.filename for asset in assets}):
            raise ValueError
    except (ValueError, TypeError, RecursionError) as error:
        raise MediaError("El manifiesto de biblioteca contiene fichas o recursos inválidos.") from error
    return entries, assets


def _source(folder, asset):
    path = library._internal_path(folder, "assets", asset.filename)
    if not path.is_file() or not path.resolve(strict=True).is_relative_to(folder):
        raise MediaError(f"Falta el recurso de biblioteca {asset.filename}.")
    return path


def export_library(entries, directory, name, cancel, progress):
    _check(cancel)
    parent = _directory(directory)
    target = project_folder(parent, name)
    _separate(target)
    if os.path.lexists(target):
        raise MediaError("Ya existe una carpeta o archivo con ese nombre.")
    entries = tuple(entries)
    if not entries or len({entry.identifier for entry in entries}) != len(entries):
        raise MediaError("Selecciona fichas distintas para exportar.")
    resources = {}
    exported = []
    checked = set()
    for entry in entries:
        _check(cancel)
        digest = entry.asset.partition(".")[0]
        if digest not in resources:
            source = library.asset_path(entry)
            if not source.is_file():
                raise MediaError(f"Falta el archivo del meme «{entry.name}».")
            resources[digest] = (source, source.stat())
        source, _ = resources[digest]
        if entry.asset != source.name and entry.asset not in checked:
            library.verify_asset(entry, cancel)
            checked.add(entry.asset)
        exported.append(library.entry_record(replace(entry, asset=source.name)))
    sizes = {source.name: info.st_size for source, info in resources.values()}
    if not all(sizes.values()):
        raise MediaError("Un recurso de la biblioteca está vacío.")
    manifest = json.dumps({"version": VERSION, "entries": exported, "assets": sizes},
                          ensure_ascii=False, indent=2).encode("utf-8")
    if len(manifest) > MAX_MANIFEST_BYTES:
        raise MediaError("El manifiesto es demasiado grande. Exporta menos fichas por carpeta.")
    _space(parent, sum(sizes.values()) + len(manifest))
    advance = _advance(2 * sum(sizes.values()), progress)
    with TemporaryDirectory(dir=parent, prefix=".mvs-biblioteca-") as directory:
        folder = Path(directory) / "biblioteca"
        (folder / "assets").mkdir(parents=True)
        for digest, (source, info) in resources.items():
            _check(cancel)
            copy_verified(source, folder / "assets" / source.name, info.st_size, info.st_mtime_ns,
                          cancel, advance, expected_hash=digest)
        (folder / MANIFEST).write_bytes(manifest)
        _check(cancel)
        if os.path.lexists(target):
            raise MediaError("El destino ya existe. Elige otro nombre.")
        folder.rename(target)
    progress(100)
    return target


def _observed(identifiers, cancel):
    root = library.library_root()
    local = {card.entry.identifier: card.entry for card in library.inspect_library(cancel).cards}
    return tuple((identifier, os.path.lexists(root / f"{identifier}.json"), local.get(identifier))
                 for identifier in identifiers)


def _local_asset_names():
    root = library._internal_path(library.library_root(), "assets")
    if not root.exists():
        return {}
    names = {}
    for path in sorted(root.iterdir()):
        if ASSET_NAME.fullmatch(path.name):
            names.setdefault(path.stem, []).append(path.name)
    return names


def plan_import(directory, tools, cancel, progress):
    _check(cancel)
    folder = _directory(directory)
    _separate(folder)
    entries, assets = _read(folder)
    known = _local_asset_names()
    observed = _observed((entry.identifier for entry in entries), cancel)
    media_by_name, targets = {}, {}
    advance = _advance(len(assets), progress)
    for asset in assets:
        _check(cancel)
        source = _source(folder, asset)
        signature = file_signature(source.stat())
        if not matches_content(source, asset.digest, cancel, expected_size=asset.size):
            raise MediaError(f"El tamaño o SHA-256 del recurso {asset.filename} es incorrecto.")
        media = tools.probe(source, cancel, formats=MEDIA_FORMATS)
        if file_signature(source.stat()) != signature:
            raise MediaError("El recurso cambió durante la revisión. Vuelve a revisar la importación.")
        if not media.has_video:
            raise MediaError(f"El recurso {asset.filename} necesita video o una imagen.")
        media_by_name[asset.filename] = media
        aliases = known.get(asset.digest, ())
        candidates = dict.fromkeys((asset.filename, *aliases))
        targets[asset.filename] = asset.filename
        for candidate in candidates:
            path = library._internal_path(library.library_root(), "assets", candidate)
            if not os.path.lexists(path):
                continue
            if not matches_content(path, asset.digest, cancel, expected_size=asset.size):
                raise MediaError(f"La copia local de {candidate} está dañada. Restaura el recurso antes de importar.")
            if candidate != asset.filename and media.still:
                # El reconocimiento de una imagen fija también depende de la extensión.
                try:
                    if not tools.probe(path, cancel, formats=MEDIA_FORMATS).still:
                        continue
                except Cancelled:
                    raise
                except MediaError:
                    continue
            targets[asset.filename] = candidate
            break
        advance(1)
    additions = []
    skipped = collisions = 0
    occupied = {entry.identifier for entry in entries}
    for incoming, (_, exists, current) in zip(entries, observed):
        _check(cancel)
        if incoming.settings is not None:
            incoming.settings.overlay(media_by_name[incoming.asset], chroma=incoming.chroma)
        entry = replace(incoming, asset=targets[incoming.asset])
        if current is not None and current.asset.partition(".")[0] == incoming.asset.partition(".")[0]:
            if replace(entry, asset=current.asset) == current:
                library.verify_asset(current, cancel)
                skipped += 1
                continue
        if exists:
            identifier = uuid4().hex
            while identifier in occupied or os.path.lexists(library.library_root() / f"{identifier}.json"):
                identifier = uuid4().hex
            occupied.add(identifier)
            entry = replace(entry, identifier=identifier)
            collisions += 1
        additions.append(entry)
    progress(100)
    return ImportPlan(folder, tuple((asset, targets[asset.filename]) for asset in assets), tuple(additions),
                      observed, skipped, collisions)


def import_library(plan, tools, cancel, progress):
    _check(cancel)
    if _observed((identifier for identifier, _, _ in plan.observed), cancel) != plan.observed:
        raise MediaError("La biblioteca cambió después de la revisión. Vuelve a revisar la importación.")
    if not plan.additions:
        progress(100)
        return 0
    root = library.library_root()
    root.parent.mkdir(parents=True, exist_ok=True)
    required = {entry.asset: entry for entry in plan.additions}
    assets = tuple((asset, required[target_name]) for asset, target_name in plan.assets if target_name in required)
    missing = tuple((asset, entry) for asset, entry in assets if not os.path.lexists(library.asset_path(entry)))
    transfer_size = sum(asset.size for asset, _ in missing)
    records = tuple((f"{entry.identifier}.json",
                     json.dumps(library.entry_record(entry), ensure_ascii=False, indent=2).encode("utf-8"))
                    for entry in plan.additions)
    _space(root.parent, transfer_size + sum(len(data) for _, data in records))
    advance = _advance(2 * transfer_size + len(plan.additions), progress)
    created = []
    with TemporaryDirectory(dir=root.parent, prefix=".mvs-importar-") as temporary:
        folder = Path(temporary)
        original = _directory(plan.directory)
        _separate(original)
        staged = {}
        for asset, entry in missing:
            _check(cancel)
            source = _source(original, asset)
            target = folder / entry.asset
            copy_verified(source, target, asset.size, source.stat().st_mtime_ns, cancel, advance,
                          expected_hash=asset.digest)
            staged[entry.asset] = target
        prepared_records = []
        for name, data in records:
            _check(cancel)
            source = folder / name
            source.write_bytes(data)
            target = library._internal_path(root, name)
            prepared_records.append((source, target, file_signature(source.stat())))
        for asset, entry in assets:
            _check(cancel)
            target = library.asset_path(entry)
            if entry.asset in staged:
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    publish_output(staged[entry.asset], target, False)
                except FileExistsError:
                    library.verify_asset(entry, cancel, expected_size=asset.size)
            else:
                library.verify_asset(entry, cancel, expected_size=asset.size)
            try:
                if not library.thumbnail_path(entry).is_file():
                    media = tools.probe(target, cancel, formats=MEDIA_FORMATS)
                    library._thumbnail(entry, media, tools, cancel)
            except Cancelled:
                raise
            except (OSError, MediaError) as error:
                logging.getLogger(__name__).warning("No se pudo preparar la miniatura: %s", error)
        if _observed((identifier for identifier, _, _ in plan.observed), cancel) != plan.observed:
            raise MediaError("La biblioteca cambió después de la revisión. Vuelve a revisar la importación.")
        try:
            for source, target, signature in prepared_records:
                _check(cancel)
                publish_output(source, target, False)
                created.append((target, signature))
                advance(1)
            _check(cancel)
        except (OSError, MediaError):
            for record, signature in reversed(created):
                try:
                    if file_signature(record.stat()) == signature:
                        record.unlink()
                except FileNotFoundError:
                    continue
                except OSError:
                    logging.getLogger(__name__).exception("No se pudo revertir la ficha %s", record.name)
            raise
    progress(100)
    return len(created)
