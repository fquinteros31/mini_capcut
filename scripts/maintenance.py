"""Check or restore the development components using the editor's installers."""

from argparse import ArgumentParser
from threading import Event

from mi_video_studio.ai_runtime import ai_available, install_ai, verify_ai
from mi_video_studio.components import install_ffmpeg
from mi_video_studio.media import Cancelled, MediaError, Tools, managed_ffmpeg_paths
from mi_video_studio.models import HUMAN, WHISPER, WHISPER_BASE, check_model, install_model


def ffmpeg_check(cancel):
    tools = next((candidate for path in managed_ffmpeg_paths() if (candidate := Tools.detect(path / "bin"))), None)
    if tools is None or not tools.verify(cancel):
        raise MediaError("Falta FFmpeg administrado o el filtro ASS.")
    return str(tools.ffmpeg)


def ffmpeg_repair(cancel, progress):
    destination, _ = managed_ffmpeg_paths()
    tools = Tools.detect(destination / "bin")
    if tools is not None:
        try:
            if tools.verify(cancel):
                return str(tools.ffmpeg)
        except Cancelled:
            raise
        except (MediaError, OSError):
            pass
    return str(install_ffmpeg(cancel, progress, repair=True).ffmpeg)


def ai_repair(cancel, progress):
    if not ai_available():
        return install_ai(cancel, progress)
    return verify_ai(cancel, progress)


def model_check(model, cancel):
    check_model(model, cancel)
    return f"Revisión {model.revision} verificada."


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("comprobar", "reparar"))
    parser.add_argument("component", nargs="?", default="todos",
                        choices=("todos", "ffmpeg", "ia", "whisper", "whisper-base", "segmentacion"))
    args = parser.parse_args()
    cancel = Event()

    def progress(value):
        print(f"{value} %", flush=True)

    checks = {
        "ffmpeg": lambda: ffmpeg_check(cancel),
        "ia": lambda: verify_ai(cancel, progress),
        "whisper": lambda: model_check(WHISPER, cancel),
        "whisper-base": lambda: model_check(WHISPER_BASE, cancel),
        "segmentacion": lambda: model_check(HUMAN, cancel),
    }
    repairs = {
        "ffmpeg": lambda: ffmpeg_repair(cancel, progress),
        "ia": lambda: ai_repair(cancel, progress),
        "whisper": lambda: install_model(WHISPER, cancel, progress),
        "whisper-base": lambda: install_model(WHISPER_BASE, cancel, progress),
        "segmentacion": lambda: install_model(HUMAN, cancel, progress),
    }
    actions = checks if args.action == "comprobar" else repairs
    names = actions.keys() if args.component == "todos" else (args.component,)
    failures = 0
    for name in names:
        print(name, flush=True)
        try:
            print(actions[name]())
        except Cancelled as error:
            print(error)
            return 130
        except (MediaError, OSError) as error:
            print(f"Error en {name}. {error}")
            failures += 1
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
