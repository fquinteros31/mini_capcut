"""Perfiles de marca locales, versionados y con logo gestionado por contenido."""

import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .managed_assets import store_verified_copy
from .media import MediaError, components_root, publish_output
from .titles import TITLE_DESIGNS


FORMAT = "mi-video-studio-marca"
VERSION = 1
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
IDENTIFIER = re.compile(r"[a-f0-9]{32}")
LOGO_NAME = re.compile(r"[a-f0-9]{64}\.[a-z0-9]+")
PALETTE_KEYS = ("primary", "secondary", "accent", "background", "text")
DEFAULT_PALETTE = {
    "primary": "#FF5A36",
    "secondary": "#FFD583",
    "accent": "#00C2A8",
    "background": "#101820",
    "text": "#FFFFFF",
}


def _color(value, label):
    if not isinstance(value, str) or COLOR.fullmatch(value) is None:
        raise ValueError(f"El color {label} debe usar el formato #RRGGBB.")
    return value.upper()


@dataclass(frozen=True)
class BrandPalette:
    primary: str = DEFAULT_PALETTE["primary"]
    secondary: str = DEFAULT_PALETTE["secondary"]
    accent: str = DEFAULT_PALETTE["accent"]
    background: str = DEFAULT_PALETTE["background"]
    text: str = DEFAULT_PALETTE["text"]

    def __post_init__(self):
        for key in PALETTE_KEYS:
            object.__setattr__(self, key, _color(getattr(self, key), key))


@dataclass(frozen=True)
class BrandProfile:
    identifier: str
    name: str
    palette: BrandPalette = BrandPalette()
    font: str = TITLE_DESIGNS["Clásico"].font
    style: str = "Clásico"
    logo: str | None = None

    def __post_init__(self):
        if not isinstance(self.identifier, str) or IDENTIFIER.fullmatch(self.identifier) is None:
            raise ValueError("El identificador del perfil de marca no es válido.")
        if (not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 60
                or self.name.splitlines() != [self.name]):
            raise ValueError("El nombre del perfil debe tener entre 1 y 60 caracteres en una línea.")
        if not isinstance(self.palette, BrandPalette):
            raise ValueError("La paleta del perfil no es válida.")
        if not isinstance(self.style, str) or self.style not in TITLE_DESIGNS:
            raise ValueError("Selecciona un estilo de marca compatible.")
        expected_font = TITLE_DESIGNS[self.style].font
        if self.font != expected_font:
            raise ValueError(f"El estilo {self.style} usa la tipografía {expected_font}.")
        if self.logo is not None and (not isinstance(self.logo, str) or LOGO_NAME.fullmatch(self.logo) is None):
            raise ValueError("La referencia del logo del perfil no es válida.")


def new_profile(name, *, palette=None, style="Clásico", logo=None):
    if not isinstance(style, str) or style not in TITLE_DESIGNS:
        raise ValueError("Selecciona un estilo de marca compatible.")
    return BrandProfile(uuid4().hex, name, palette or BrandPalette(), TITLE_DESIGNS[style].font, style, logo)


def brand_root():
    return components_root().parent / ".brand"


def assets_root():
    return brand_root() / "assets"


def _internal(root, *parts):
    path = Path(root)
    for part in ("", *parts):
        path = path / part if part else path
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        attributes = getattr(info, "st_file_attributes", 0)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if stat.S_ISLNK(info.st_mode) or (reparse and attributes & reparse):
            raise MediaError("La ruta del perfil de marca contiene un enlace o una redirección.")
    return path


def _record(profile):
    return {
        "format": FORMAT,
        "version": VERSION,
        "id": profile.identifier,
        "name": profile.name,
        "palette": {key: getattr(profile.palette, key) for key in PALETTE_KEYS},
        "typography": {"font": profile.font},
        "style": profile.style,
        "logo": profile.logo,
    }


def save_profile(profile, *, root=None):
    if not isinstance(profile, BrandProfile):
        raise MediaError("El perfil de marca no es válido.")
    root = Path(root) if root is not None else brand_root()
    try:
        _internal(root)
        root.mkdir(parents=True, exist_ok=True)
        _internal(root)
    except (OSError, MediaError) as error:
        raise MediaError("No se pudo preparar la carpeta local de perfiles de marca.") from error
    target = _internal(root, f"{profile.identifier}.json")
    with TemporaryDirectory(prefix=".mvs-marca-", dir=root) as directory:
        staged = Path(directory) / "perfil.json"
        try:
            staged.write_text(json.dumps(_record(profile), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                               encoding="utf-8")
        except (OSError, ValueError, TypeError) as error:
            raise MediaError("No se pudo preparar el perfil de marca.") from error
        try:
            publish_output(staged, target, True)
        except OSError as error:
            raise MediaError("No se pudo publicar el perfil de marca.") from error
    return profile


def load_profile(path):
    try:
        target = Path(path)
        data = json.loads(target.read_text(encoding="utf-8"))
        if data.get("format") != FORMAT or data.get("version") != VERSION:
            raise ValueError("Formato o versión de perfil desconocidos.")
        if not isinstance(data["palette"], dict) or set(data["palette"]) != set(PALETTE_KEYS):
            raise ValueError("La paleta no contiene los colores esperados.")
        if not isinstance(data["typography"], dict) or not isinstance(data["typography"].get("font"), str):
            raise ValueError("La tipografía no es válida.")
        profile = BrandProfile(
            data["id"], data["name"], BrandPalette(**data["palette"]),
            data["typography"]["font"], data["style"], data.get("logo"))
        if target.stem != profile.identifier:
            raise ValueError("El archivo no coincide con el identificador del perfil.")
        return profile
    except MediaError:
        raise
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        raise MediaError("El archivo no contiene un perfil de marca compatible.") from error


def list_profiles(root=None):
    root = Path(root) if root is not None else brand_root()
    try:
        _internal(root)
        if not root.is_dir():
            return ()
        paths = sorted(path for path in root.iterdir() if path.suffix.lower() == ".json")
    except (OSError, MediaError):
        return ()
    profiles = []
    for path in paths:
        try:
            profiles.append(load_profile(_internal(root, path.name)))
        except (MediaError, OSError):
            continue
    return tuple(sorted(profiles, key=lambda profile: (profile.name.casefold(), profile.identifier)))


def delete_profile(profile, *, root=None):
    identifier = profile.identifier if isinstance(profile, BrandProfile) else profile
    if not isinstance(identifier, str) or IDENTIFIER.fullmatch(identifier) is None:
        raise MediaError("El identificador del perfil no es válido.")
    root = Path(root) if root is not None else brand_root()
    target = _internal(root, f"{identifier}.json")
    try:
        if target.exists():
            target.unlink()
    except OSError as error:
        raise MediaError("No se pudo quitar el perfil de marca.") from error


def store_logo(source, cancel=None):
    from threading import Event

    source = Path(source)
    if not source.is_file():
        raise MediaError("Selecciona una imagen o archivo de logo disponible.")
    try:
        assets = _internal(assets_root())
        assets.mkdir(parents=True, exist_ok=True)
        _internal(assets)
        stored = store_verified_copy(source, assets, cancel or Event())
    except MediaError:
        raise
    except (OSError, ValueError) as error:
        raise MediaError("No se pudo guardar una copia gestionada del logo.") from error
    return stored.name


def logo_path(profile, *, root=None):
    if profile.logo is None:
        return None
    root = Path(root) if root is not None else brand_root()
    try:
        path = _internal(root, "assets", profile.logo)
        if not path.is_file():
            raise MediaError("El logo gestionado del perfil no está disponible.")
    except OSError as error:
        raise MediaError("El logo gestionado del perfil no está disponible.") from error
    return path
