"""Reúne avisos de las bibliotecas utilizadas y sus textos de licencia."""

import shutil
import sys
from pathlib import Path
from urllib.request import urlopen

PROJECT = Path(__file__).resolve().parents[1]
CACHE = PROJECT / ".components" / "build-tools" / "notices"
NOTICE_URLS = {
    "Qt-LGPL-3.0.txt": "https://raw.githubusercontent.com/pyside/pyside-setup/v6.8.3/LICENSES/LGPL-3.0-only.txt",
    "Qt-GPL-3.0.txt": "https://raw.githubusercontent.com/pyside/pyside-setup/v6.8.3/LICENSES/GPL-3.0-only.txt",
    "CTranslate2-LICENSE.txt": "https://raw.githubusercontent.com/OpenNMT/CTranslate2/v4.6.0/LICENSE",
    "FasterWhisper-LICENSE.txt": "https://raw.githubusercontent.com/SYSTRAN/faster-whisper/v1.2.1/LICENSE",
    "ONNXRuntime-LICENSE.txt": "https://raw.githubusercontent.com/microsoft/onnxruntime/v1.23.2/LICENSE",
}


def collect(bundle):
    notices = bundle / "avisos"
    notices.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", notices / "Python-LICENSE.txt")
    for name, url in NOTICE_URLS.items():
        cached = CACHE / name
        if not cached.exists():
            with urlopen(url, timeout=25) as response:
                cached.write_bytes(response.read())
        shutil.copyfile(cached, notices / name)
    environments = (PROJECT / ".venv", PROJECT / ".components" / "ai")
    for root in environments:
        libraries = root / "Lib" / "site-packages"
        for distribution in libraries.glob("*.dist-info"):
            for file in distribution.rglob("*"):
                if file.is_file() and file.name.upper().startswith(("LICENSE", "COPYING", "NOTICE", "THIRDPARTY")):
                    target = notices / distribution.name / file.relative_to(distribution)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file, target)
    nsis = PROJECT / ".components" / "build-tools" / "nsis-3.12" / "COPYING"
    if nsis.is_file():
        shutil.copyfile(nsis, notices / "NSIS-COPYING.txt")


if __name__ == "__main__":
    collect(Path(sys.argv[1]).resolve())
