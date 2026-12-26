from argparse import ArgumentParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


def make_archive(bundle, destination, portable):
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(prefix="mvs-zip-", suffix=".tmp", dir=destination.parent, delete=False)
    stage = Path(temporary.name)
    try:
        with temporary, ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            if portable:
                for path in sorted(bundle.rglob("*")):
                    if path.is_file():
                        archive.write(path, f"MiVideoStudio/{path.relative_to(bundle).as_posix()}")
                archive.writestr("MiVideoStudio/portable.flag", "Mi Video Studio\n")
            else:
                tracked = [path for path in bundle.iterdir() if path.is_file() and
                           (path.suffix.lower() in (".md", ".txt", ".cmd") or path.name == ".gitignore")]
                tracked.extend(path for name in ("mi_video_studio", "tests", "docs", "packaging", "scripts")
                               for path in (bundle / name).rglob("*")
                               if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc")
                for path in sorted(tracked):
                    archive.write(path, f"MiVideoStudio_Source/{path.relative_to(bundle).as_posix()}")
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
