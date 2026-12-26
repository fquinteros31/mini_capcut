import os
from argparse import ArgumentParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

EXCLUDED_ROOT_DIRECTORIES = frozenset({
    ".git", ".cache", ".components", ".library", ".derived", "datos", "logs", "media",
    "models", "projects", "exports", "build", "dist",
})
EXCLUDED_ANYWHERE = frozenset({"__pycache__"})
EXCLUDED_NAMES = frozenset({
    "settings.ini", "carpeta-de-modelos.txt", ".mvs-session.json", ".env", ".netrc", "portable.flag",
})
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".log", ".mvs", ".env")
SOURCE_EXCLUDED_SUFFIXES = frozenset({
    ".ini", ".mp4", ".mov", ".mkv", ".webm", ".avi", ".wav", ".mp3", ".m4a", ".ogg",
    ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".ico", ".pdf", ".onnx", ".bin", ".safetensors",
    ".pt", ".pth", ".zip", ".7z", ".exe", ".dll", ".pyd",
})
SOURCE_ROOT_FILES = frozenset({
    ".gitignore", "AGENTS.md", "CHANGELOG.md", "DEVELOPMENT.md", "Iniciar Mi Video Studio.cmd",
    "LICENSES.md", "PLAN_MEJORAS.md", "PROJECT_STATE.md", "README.md", "prompt.md",
    "requirements-ai.txt", "requirements-build.txt", "requirements.txt",
})
SOURCE_DIRECTORIES = ("mi_video_studio", "tests", "docs", "packaging", "scripts")


def _included(relative, *, source=False):
    parts = relative.parts
    if any(part in EXCLUDED_ANYWHERE or part.startswith(".mvs-") for part in parts):
        return False
    name = relative.name.casefold()
    if (name in EXCLUDED_NAMES or name.startswith(".env.")
            or relative.suffix.lower() in EXCLUDED_SUFFIXES):
        return False
    if source and relative.suffix.lower() in SOURCE_EXCLUDED_SUFFIXES:
        return False
    return True


def _walk_files(root, *, exclude_root=(), source=False):
    excluded = frozenset(exclude_root)
    for current, directories, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        kept = []
        for name in sorted(directories):
            candidate = current_path / name
            if (current_path == root and name in excluded) or name in EXCLUDED_ANYWHERE or name.startswith(".mvs-"):
                continue
            if candidate.is_symlink() or candidate.is_junction():
                raise ValueError(f"El paquete contiene un enlace no permitido: {candidate}")
            kept.append(name)
        directories[:] = kept
        for name in sorted(files):
            candidate = current_path / name
            if candidate.is_symlink() or candidate.is_junction():
                raise ValueError(f"El paquete contiene un enlace no permitido: {candidate}")
            relative = candidate.relative_to(root)
            if current_path == root and relative.parts[0] in excluded:
                continue
            if _included(relative, source=source):
                yield candidate, relative


def make_archive(bundle, destination, portable):
    bundle = Path(bundle).resolve()
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(prefix="mvs-zip-", suffix=".tmp", dir=destination.parent, delete=False)
    stage = Path(temporary.name)
    try:
        with temporary, ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            if portable:
                for path, relative in _walk_files(bundle, exclude_root=EXCLUDED_ROOT_DIRECTORIES):
                    archive.write(path, f"MiVideoStudio/{relative.as_posix()}")
                archive.writestr("MiVideoStudio/portable.flag", "Mi Video Studio\n")
            else:
                tracked = []
                for name in sorted(SOURCE_ROOT_FILES):
                    path = bundle / name
                    if path.is_file() and not path.is_symlink() and not path.is_junction():
                        tracked.append((path, Path(name)))
                for name in SOURCE_DIRECTORIES:
                    root = bundle / name
                    if root.is_dir() and not root.is_symlink() and not root.is_junction():
                        tracked.extend((path, Path(name) / relative)
                                       for path, relative in _walk_files(root, source=True))
                for path, relative in sorted(tracked, key=lambda item: item[1].as_posix()):
                    archive.write(path, f"MiVideoStudio_Source/{relative.as_posix()}")
        stage.replace(destination)
    finally:
        stage.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("mode", choices=("portable", "source"))
    parser.add_argument("bundle", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    make_archive(args.bundle.resolve(), args.destination, args.mode == "portable")
