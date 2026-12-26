"""Descarga y activa la distribución portable oficial de Ollama."""

import hashlib
import json
import platform
import re
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from stat import S_ISLNK
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

from .components import component_lock
from .local_assistant import managed_root
from .media import Cancelled, MediaError, capture


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    digest: str
    url: str


def _cancel(cancel):
    if cancel.is_set():
        raise Cancelled("Instalación local de Ollama cancelada.")


def latest_release(cancel):
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise MediaError("La descarga portable administrada está disponible para Windows x64.")
    _cancel(cancel)
    endpoint = "https://api.github.com/repos/ollama/ollama/releases/latest"
    with urlopen(Request(endpoint, headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": "MiVideoStudio"}), timeout=20) as response:
        data = json.loads(response.read(4_000_000))
    _cancel(cancel)
    tag = data.get("tag_name", "")
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise MediaError("No se pudo identificar una versión estable de Ollama.")
    name = "ollama-windows-amd64.zip"
    expected_url = f"https://github.com/ollama/ollama/releases/download/{tag}/{name}"
    for asset in data.get("assets", ()):
        digest = asset.get("digest", "") or ""
        size = asset.get("size", 0)
        if (asset.get("name") == name and asset.get("browser_download_url") == expected_url
                and type(size) is int and 0 < size <= 8_000_000_000
                and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)):
            return Release(tag, size, digest[7:], expected_url)
    raise MediaError("GitHub no publicó el ZIP de Windows x64 con una huella SHA-256 verificable.")


def _extract(archive, target, cancel, progress):
    with ZipFile(archive) as package:
        entries = package.infolist()
        total = sum(member.file_size for member in entries)
        if total > shutil.disk_usage(target.parent).free:
            raise MediaError("Falta espacio para extraer Ollama.")
        finished = 0
        for entry in entries:
            _cancel(cancel)
            path = PurePosixPath(entry.filename)
            if (path.is_absolute() or not path.parts or ".." in path.parts or "\\" in entry.filename
                    or ":" in entry.filename or S_ISLNK(entry.external_attr >> 16)):
                raise MediaError("El ZIP de Ollama contiene una ruta no permitida.")
            output = target.joinpath(*path.parts)
            if entry.is_dir():
                output.mkdir(parents=True, exist_ok=True)
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, output.open("xb") as destination:
                while chunk := source.read(1024 * 1024):
                    _cancel(cancel)
                    destination.write(chunk)
                    finished += len(chunk)
                    progress(80 + min(18, round(finished * 18 / max(total, 1))))


def install_release(release, cancel, progress, status):
    root = managed_root()
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < release.size * 2:
        raise MediaError("Libera espacio para conservar el ZIP y extraer el motor de Ollama.")
    with component_lock(root / "engine.lock", "Ollama"), TemporaryDirectory(prefix="provision-", dir=root) as temp:
        staged = Path(temp)
        active = root / "engine"
        previous = root / "previous-engine"
        if previous.exists() and not active.exists():
            previous.replace(active)
        archive = staged / "ollama.zip"
        digest = hashlib.sha256()
        received = 0
        status("Descargando el ZIP oficial de Ollama…")
        with urlopen(release.url, timeout=30) as source, archive.open("xb") as destination:
            while chunk := source.read(1024 * 1024):
                _cancel(cancel)
                received += len(chunk)
                if received > release.size:
                    raise MediaError("El ZIP excedió el tamaño publicado.")
                digest.update(chunk)
                destination.write(chunk)
                progress(round(received * 80 / release.size))
        if received != release.size or digest.hexdigest() != release.digest:
            raise MediaError("El ZIP no coincide con la huella SHA-256 de la publicación oficial.")
        status("Extrayendo y verificando Ollama…")
        extracted = staged / "package"
        _extract(archive, extracted, cancel, progress)
        binaries = list(extracted.rglob("ollama.exe"))
        if len(binaries) != 1:
            raise MediaError("No se encontró un único ejecutable de Ollama en el paquete.")
        binary = binaries[0]
        capture([binary, "--version"], cancel, cwd=binary.parent, timeout=20)
        _cancel(cancel)
        (binary.parent / "mvs-version.txt").write_text(release.version, encoding="ascii")
        if previous.exists():
            previous.replace(staged / "earlier-engine")
        if active.exists():
            active.replace(previous)
        try:
            binary.parent.replace(active)
        except OSError:
            if previous.exists():
                previous.replace(active)
            raise
        if previous.exists():
            previous.replace(staged / "retired-engine")
    progress(100)
    return release.version
