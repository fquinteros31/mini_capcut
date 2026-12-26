"""Descarga el compilador oficial de NSIS y comprueba el archivo antes de extraerlo."""

import hashlib
import html
import io
import re
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile

VERSION = "3.12"
ARCHIVE = f"nsis-{VERSION}.zip"
PATH = f"NSIS%203/{VERSION}/{ARCHIVE}"
DOWNLOAD = f"https://downloads.sourceforge.net/project/nsis/{PATH}"
LANDING = f"https://sourceforge.net/projects/nsis/files/{PATH}/download"
SHA256 = "56581f90db321581c5381193d796fffcf2d24b2f8fed2160a6c6a3baa67f2c4f"


def _read(url, limit):
    request = Request(url, headers={"User-Agent": "MiVideoStudio-build/0.5", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=18) as response:
        return response.read(limit)


def provision(destination):
    targets = [DOWNLOAD + "?viasf=1"]
    for mirror in ("sitsa", "phoenixnap", "cfhcable", "netcologne", "pilotfiber"):
        targets.append(f"https://{mirror}.dl.sourceforge.net/project/nsis/{PATH}?viasf=1")
    try:
        landing = _read(LANDING, 500_000).decode("utf-8", errors="replace")
        candidates = re.findall(re.escape(DOWNLOAD) + r"\?[^\"<> ]+", landing)
        targets[:0] = list(dict.fromkeys(map(html.unescape, candidates)))
    except (URLError, TimeoutError):
        pass
    for url in targets:
        try:
            archive = _read(url, 4_000_000)
        except (URLError, TimeoutError):
            continue
        if hashlib.sha256(archive).hexdigest() != SHA256:
            continue
        destination.mkdir(parents=True, exist_ok=True)
        with ZipFile(io.BytesIO(archive)) as bundle:
            bundle.extractall(destination)
        return
    raise SystemExit("Los espejos de NSIS no entregaron el archivo ZIP con el SHA-256 publicado.")


if __name__ == "__main__":
    provision(Path(sys.argv[1]).resolve())
