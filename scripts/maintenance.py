"""Check or restore the development components using the common catalog."""

import logging
from argparse import ArgumentParser
from threading import Event

from mi_video_studio.ai_runtime import ai_available, install_ai, verify_ai
from mi_video_studio.component_catalog import (CATALOG, COMPONENT_ALIASES, STATUS_LABELS, ComponentStatus,
                                                component_for_model, format_bytes, get_component, inventory,
                                                record_result)
from mi_video_studio.components import install_ffmpeg, verify_ffmpeg
from mi_video_studio.media import Cancelled, MediaError, Tools, managed_ffmpeg_paths
from mi_video_studio.models import check_model, install_model

LOG = logging.getLogger(__name__)


def current_tools():
    return next((candidate for path in managed_ffmpeg_paths()
                 if (candidate := Tools.detect(path / "bin"))), None) or Tools.detect()


def ffmpeg_check(cancel):
    tools = current_tools()
    if tools is None:
        raise MediaError("Falta FFmpeg administrado o el filtro ASS.")
    verify_ffmpeg(tools, cancel)
    return str(tools.ffmpeg)


def ffmpeg_repair(cancel, progress):
    destination, _ = managed_ffmpeg_paths()
    tools = Tools.detect(destination / "bin")
    if tools is not None:
        try:
            verify_ffmpeg(tools, cancel)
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
    spec = component_for_model(model)
    try:
        directory = check_model(model, cancel)
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        try:
            record_result(spec.key, ComponentStatus.DAMAGED, str(error))
        except OSError:
            LOG.warning("No se pudo guardar la última prueba de %s", model.label, exc_info=True)
        raise
    message = f"Revisión {model.revision} verificada."
    try:
        record_result(spec.key, ComponentStatus.VERIFIED, message, location=directory)
    except OSError:
        LOG.warning("No se pudo guardar la última prueba de %s", model.label, exc_info=True)
    return message


def show_inventory(keys=None):
    items = inventory(current_tools(), keys)
    for item in items:
        spec = item.spec
        location = str(item.location) if item.location is not None else "sin ubicación"
        last = "sin registrar"
        if item.last_test_at:
            last = f"{item.last_test_at} · {STATUS_LABELS.get(item.last_status, 'Prueba')}"
        print(f"{spec.name}: {item.label} · {location} · {spec.category} · versión {spec.version} · "
              f"licencia {spec.license} · espacio requerido {format_bytes(spec.required_bytes)} · "
              f"capacidades {', '.join(spec.capabilities)} · acciones {', '.join(spec.actions)} · "
              f"última prueba {last}", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("comprobar", "reparar", "inventario"))
    parser.add_argument("component", nargs="?", default="todos",
                        choices=("todos", *CATALOG.keys(), *COMPONENT_ALIASES.keys()))
    args = parser.parse_args()
    cancel = Event()
    if args.action == "inventario":
        keys = None if args.component == "todos" else (get_component(args.component).key,)
        show_inventory(keys)
        return 0

    def progress(value):
        print(f"{value} %", flush=True)

    def check(name):
        if name == "ffmpeg":
            return ffmpeg_check(cancel)
        if name == "ia":
            return verify_ai(cancel, progress)
        return model_check(get_component(name).model, cancel)

    def repair(name):
        if name == "ffmpeg":
            return ffmpeg_repair(cancel, progress)
        if name == "ia":
            return ai_repair(cancel, progress)
        return install_model(get_component(name).model, cancel, progress)

    names = tuple(CATALOG) if args.component == "todos" else (get_component(args.component).key,)
    failures = 0
    for name in names:
        print(name, flush=True)
        try:
            print(check(name) if args.action == "comprobar" else repair(name))
        except Cancelled as error:
            print(error)
            return 130
        except (MediaError, OSError) as error:
            print(f"Error en {name}. {error}")
            failures += 1
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
