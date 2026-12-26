"""Biblioteca local de recursos reutilizables y persistentes."""

import hashlib
import json
import logging
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .media import Cancelled, MediaError, capture, components_root, publish_output
from .managed_assets import ASSET_BLOCK_SIZE, matches_content
from .overlay_geometry import OverlayLoop
from .render import ChromaSettings, DEFAULT_CHROMA, MAX_TIMELINE_TIME, Overlay


def chroma_available(media, settings):
    return not media.alpha or (settings is not None and settings.chroma_settings is not None)


@dataclass(frozen=True)
class MemeSettings:
    source_start: float
    duration: float
    scale: int
    x: int
    y: int
    opacity: int
    volume: int
    chroma_settings: ChromaSettings | None = None
    loop: OverlayLoop | None = None

    def __post_init__(self):
        if (type(self.source_start) not in (int, float) or not 0 <= self.source_start <= MAX_TIMELINE_TIME
                or type(self.duration) not in (int, float) or not 0 < self.duration <= MAX_TIMELINE_TIME):
            raise ValueError("El recorte del meme no es válido.")
        for value, minimum, maximum in ((self.scale, 5, 100), (self.x, 0, 100), (self.y, 0, 100),
                                        (self.opacity, 0, 100), (self.volume, 0, 200)):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("Los ajustes de la capa del meme no son válidos.")
        if isinstance(self.chroma_settings, dict):
            object.__setattr__(self, "chroma_settings", ChromaSettings(**self.chroma_settings))
        elif self.chroma_settings is not None and not isinstance(self.chroma_settings, ChromaSettings):
            raise ValueError("Los ajustes de chroma del meme no son válidos.")
        if isinstance(self.loop, dict):
            object.__setattr__(self, "loop", OverlayLoop(**self.loop))
        elif self.loop is not None and not isinstance(self.loop, OverlayLoop):
            raise ValueError("El ciclo del meme no es válido.")

    @classmethod
    def from_overlay(cls, layer):
        settings = layer.chroma_settings
        if layer.chroma and layer.media.alpha and settings is None:
            settings = DEFAULT_CHROMA
        return cls(layer.source_start, layer.duration, layer.scale, layer.x, layer.y, layer.opacity, layer.volume,
                   settings, layer.loop)

    def overlay(self, media, *, chroma):
        if not media.has_video or (self.source_start != 0 if media.still else self.source_start >= media.duration):
            raise MediaError("El archivo del meme no cubre el inicio de origen guardado.")
        if self.loop is not None and (media.still or self.source_start + self.loop.seconds > media.duration + 1e-7):
            raise MediaError("El archivo del meme no cubre el ciclo guardado.")
        return Overlay(media, 0, self.duration, scale=self.scale, x=self.x, y=self.y, opacity=self.opacity,
                       volume=self.volume, chroma=chroma and chroma_available(media, self),
                       source_start=self.source_start, chroma_settings=self.chroma_settings, loop=self.loop)


@dataclass(frozen=True)
class LibraryEntry:
    identifier: str
    asset: str
    name: str
    category: str
    tags: str
    chroma: bool = False
    settings: MemeSettings | None = None

    def __post_init__(self):
        if not re.fullmatch(r"[a-f0-9]{32}", self.identifier) or not re.fullmatch(r"[a-f0-9]{64}\.[a-z0-9]+", self.asset):
            raise ValueError("Los datos de la biblioteca contienen una referencia inválida.")
        if not all(isinstance(value, str) for value in (self.name, self.category, self.tags)) or not self.name.strip():
            raise ValueError("El elemento necesita un nombre.")
        if type(self.chroma) is not bool:
            raise ValueError("La opción de fondo verde debe estar activada o desactivada.")
        if isinstance(self.settings, dict):
            object.__setattr__(self, "settings", MemeSettings(**self.settings))
        elif self.settings is not None and not isinstance(self.settings, MemeSettings):
            raise ValueError("Los ajustes del meme no son válidos.")


@dataclass(frozen=True)
class LibraryCard:
    entry: LibraryEntry
    thumbnail: Path | None
    asset_error: str = ""


@dataclass(frozen=True)
class LibraryIssue:
    filename: str
    message: str
    identifier: str | None = None


@dataclass(frozen=True)
class LibraryScan:
    cards: tuple[LibraryCard, ...]
    issues: tuple[LibraryIssue, ...]


def library_root():
    return components_root().parent / ".library"


def _internal_path(root, *parts):
    path = root
    for part in ("", *parts):
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise MediaError("La ruta contiene un enlace o una redirección.")
    return path


def asset_path(entry):
    return _internal_path(library_root(), "assets", entry.asset)


def thumbnail_path(entry):
    return _internal_path(library_root(), "thumbnails", f"{entry.asset}.png")


def verify_asset(entry, cancel, *, expected_size=None):
    """Devuelve el recurso si coincide con el SHA-256 declarado en la ficha."""
    if cancel.is_set():
        raise Cancelled("Verificación del meme cancelada.")
    path = asset_path(entry)
    damaged = (f"El archivo guardado {path.name} está dañado. "
               "Restaura esa copia desde el original o un respaldo antes de reutilizarla.")
    try:
        valid = matches_content(path, entry.asset.partition(".")[0], cancel, expected_size=expected_size)
    except OSError as error:
        raise MediaError(f"No se pudo verificar el archivo guardado {path.name}. "
                         "Comprueba que esté disponible y vuelve a intentarlo.") from error
    if not valid:
        raise MediaError(damaged)
    return path


def inspect_library(cancel=None):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Lectura de la biblioteca cancelada.")
    cards, issues = [], []
    root = library_root()
    try:
        _internal_path(root)
        paths = sorted(path for path in root.iterdir() if path.suffix.lower() == ".json")
    except FileNotFoundError:
        return LibraryScan((), ())
    except (MediaError, OSError):
        return LibraryScan((), (LibraryIssue(root.name, "No se pudo leer la carpeta de la biblioteca."),))
    for path in paths:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Lectura de la biblioteca cancelada.")
        try:
            record = _internal_path(root, path.name)
            entry = LibraryEntry(**json.loads(record.read_text(encoding="utf-8")))
        except (MediaError, OSError, TypeError, ValueError, RecursionError):
            issues.append(LibraryIssue(path.name, "La ficha es inválida o no se puede leer."))
            continue
        if path.stem != entry.identifier:
            issues.append(LibraryIssue(path.name, "El nombre del archivo no coincide con el identificador de la ficha."))
            continue
        asset_error = ""
        try:
            asset = _internal_path(root, "assets", entry.asset)
            if not asset.is_file():
                raise FileNotFoundError
            with asset.open("rb") as source:
                if not source.read(1):
                    raise OSError
        except FileNotFoundError:
            asset_error = "Falta el archivo del meme."
        except (MediaError, OSError):
            asset_error = "El archivo del meme está vacío, no se puede leer o contiene una redirección."
        if asset_error:
            issues.append(LibraryIssue(path.name, asset_error, entry.identifier))
        thumbnail = None
        try:
            candidate = _internal_path(root, "thumbnails", f"{entry.asset}.png")
            if candidate.is_file():
                with candidate.open("rb") as source:
                    if source.read(8) != b"\x89PNG\r\n\x1a\n":
                        raise OSError
                thumbnail = candidate
            else:
                issues.append(LibraryIssue(path.name, "Falta la miniatura.", entry.identifier))
        except (MediaError, OSError):
            issues.append(LibraryIssue(path.name, "No se pudo acceder a la miniatura.", entry.identifier))
        cards.append(LibraryCard(entry, thumbnail, asset_error))
    cards.sort(key=lambda card: (card.entry.category.casefold(), card.entry.name.casefold()))
    return LibraryScan(tuple(cards), tuple(issues))


def list_entries():
    return tuple(card.entry for card in inspect_library().cards)


def entry_record(entry):
    record = asdict(entry)
    if entry.settings is None:
        del record["settings"]
    else:
        for name in ("chroma_settings", "loop"):
            if getattr(entry.settings, name) is None:
                del record["settings"][name]
    return record


def _save_entry(entry, overwrite):
    root = library_root()
    target = _internal_path(root, f"{entry.identifier}.json")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="mvs-library-", dir=root) as directory:
        staged = Path(directory) / "entry.json"
        staged.write_text(json.dumps(entry_record(entry), ensure_ascii=False, indent=2), encoding="utf-8")
        publish_output(staged, target, overwrite)
    return entry


def save_asset(media, name, category, tags, cancel, progress, *, tools=None, chroma=False, settings=None):
    suffix = media.path.suffix.lower()
    if not media.has_video or not re.fullmatch(r"\.[a-z0-9]+", suffix):
        raise MediaError("Selecciona un video o una imagen que tenga extensión de archivo.")
    assets = _internal_path(library_root(), "assets")
    assets.mkdir(parents=True, exist_ok=True)
    original = media.path.stat()
    digest = hashlib.sha256()
    with TemporaryDirectory(prefix="mvs-asset-", dir=assets) as directory:
        staged = Path(directory) / "asset.part"
        with media.path.open("rb") as source, staged.open("wb") as target:
            while chunk := source.read(ASSET_BLOCK_SIZE):
                if cancel.is_set():
                    raise Cancelled("Guardado en biblioteca cancelado.")
                digest.update(chunk)
                target.write(chunk)
                progress(min(96, round(target.tell() * 96 / max(1, original.st_size))))
        if cancel.is_set():
            raise Cancelled("Guardado en biblioteca cancelado.")
        current = media.path.stat()
        if (original.st_size, original.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
            raise MediaError("El archivo cambió mientras se guardaba. Vuelve a intentarlo.")
        entry = LibraryEntry(uuid4().hex, digest.hexdigest() + suffix, name, category, tags, chroma, settings)
        if entry.settings is not None:
            entry.settings.overlay(media, chroma=entry.chroma)
        try:
            publish_output(staged, asset_path(entry), False)
        except FileExistsError:
            verify_asset(entry, cancel, expected_size=original.st_size)
        if tools is not None:
            try:
                if not thumbnail_path(entry).is_file():
                    _thumbnail(entry, media, tools, cancel)
            except Cancelled:
                raise
            except (MediaError, OSError) as error:
                logging.getLogger(__name__).warning("No se pudo crear la miniatura: %s", error)
        if cancel.is_set():
            raise Cancelled("Guardado en biblioteca cancelado.")
        _save_entry(entry, False)
    progress(100)
    return entry


def _thumbnail(entry, media, tools, cancel):
    target = thumbnail_path(entry)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="mvs-thumb-", dir=target.parent) as directory:
        staged = Path(directory) / "thumb.png"
        try:
            capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-protocol_whitelist", "file,pipe",
                     *media.alpha_decoder(), "-i", asset_path(entry), "-map", f"0:{media.video_index}",
                     "-vf", "scale=128:72:force_original_aspect_ratio=decrease", "-frames:v", "1", "-threads", "1", staged], cancel)
            staged.replace(target)
        except Cancelled:
            raise
        except MediaError as error:
            logging.getLogger(__name__).warning("No se pudo crear la miniatura: %s", error)


def update_entry(entry):
    if not _internal_path(library_root(), f"{entry.identifier}.json").is_file():
        raise MediaError("El elemento ya no está en la biblioteca.")
    return _save_entry(entry, True)


def remove_entry(entry):
    _internal_path(library_root(), f"{entry.identifier}.json").unlink(missing_ok=True)
