"""Check or restore the development components using the common catalog."""

import logging
from argparse import ArgumentParser
from pathlib import Path
from threading import Event

from mi_video_studio.ai_runtime import ai_available, install_ai, verify_ai
from mi_video_studio.component_catalog import (CATALOG, COMPONENT_ALIASES, STATUS_LABELS, ComponentStatus,
                                                component_for_model, format_bytes, get_component, inventory,
                                                record_result)
from mi_video_studio.components import install_ffmpeg, verify_ffmpeg
from mi_video_studio.local_updates import activate_local_update, plan_local_update
from mi_video_studio.media import Cancelled, MediaError, Tools, components_root, managed_ffmpeg_paths
from mi_video_studio.models import (check_model, export_models, import_models, install_model,
                                   plan_model_import)
from mi_video_studio.preferences_transfer import (export_preferences, import_preferences,
                                                   plan_preferences_import)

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


def _parser():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("comprobar", "reparar", "inventario"):
        command = commands.add_parser(name)
        command.add_argument("component", nargs="?", default="todos")
    export_models_command = commands.add_parser("exportar-modelos")
    export_models_command.add_argument("destination", type=Path)
    export_models_command.add_argument("models", nargs="*", metavar="modelo")
    import_models_command = commands.add_parser("importar-modelos")
    import_models_command.add_argument("bundle", type=Path)
    import_models_command.add_argument("--confirmar", action="store_true")
    export_preferences_command = commands.add_parser("exportar-preferencias")
    export_preferences_command.add_argument("destination", type=Path)
    export_preferences_command.add_argument("--configuracion", type=Path)
    import_preferences_command = commands.add_parser("importar-preferencias")
    import_preferences_command.add_argument("bundle", type=Path)
    import_preferences_command.add_argument("--configuracion", type=Path)
    import_preferences_command.add_argument("--confirmar", action="store_true")
    for name in ("planificar-actualizacion", "aplicar-actualizacion"):
        command = commands.add_parser(name)
        command.add_argument("package", type=Path)
        command.add_argument("target", type=Path)
        command.add_argument("--datos", type=Path)
        if name == "aplicar-actualizacion":
            command.add_argument("--confirmar", action="store_true")
    return parser


def _print_update_plan(plan):
    print(f"Tipo: {plan.kind} · modo destino: {plan.target_mode} · modo paquete: {plan.mode}")
    print(f"Versión anterior: {plan.previous_version} · versión nueva: {plan.new_version}")
    print("Cambios:")
    for change in plan.changes:
        print(f"- {change}")
    print(f"Archivos nuevos: {len(plan.files)} · espacio requerido: {format_bytes(plan.required_bytes)} · "
          f"espacio libre: {format_bytes(plan.free_bytes)}")
    print("Plan de recuperación:")
    for step in plan.recovery:
        print(f"- {step}")


def _keys_for(component):
    if component == "todos":
        return None
    return (get_component(component).key,)


def main():
    args = _parser().parse_args()
    cancel = Event()

    def progress(value):
        print(f"{value} %", flush=True)

    if args.action == "inventario":
        show_inventory(_keys_for(args.component))
        return 0
    if args.action in ("comprobar", "reparar"):
        try:
            names = tuple(CATALOG) if args.component == "todos" else _keys_for(args.component)
        except KeyError as error:
            print(error)
            return 1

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

    try:
        if args.action == "exportar-modelos":
            selected = [get_component(name).model for name in args.models] if args.models else None
            bundle = export_models(args.destination, selected, cancel, progress)
            print(f"Modelos exportados en {bundle}")
        elif args.action == "importar-modelos":
            plan = plan_model_import(args.bundle, cancel, progress)
            print(f"Modelos en el paquete: {len(plan.packages)} · para importar: {len(plan.install)} · "
                  f"ya verificados: {len(plan.skipped)} · tamaño: {format_bytes(plan.total_bytes)}")
            for model in plan.install:
                print(f"- Importar: {model.label} ({model.revision})")
            for model in plan.skipped:
                print(f"- Conservar: {model.label} ({model.revision})")
            if not args.confirmar:
                print("Repite el comando con --confirmar para importar los modelos.")
                return 0
            result = import_models(plan, cancel, progress)
            print(f"Instalados: {', '.join(result.installed) or 'ninguno'} · "
                  f"conservados: {', '.join(result.skipped) or 'ninguno'}")
        elif args.action == "exportar-preferencias":
            configured = args.configuracion or (components_root() / "settings.ini")
            target = export_preferences(configured, args.destination, cancel, progress)
            print(f"Preferencias portables exportadas en {target}")
        elif args.action == "importar-preferencias":
            plan = plan_preferences_import(args.bundle, cancel, progress)
            print(f"Preferencias portables: {len(plan.values)} · tamaño: {format_bytes(plan.total_bytes)}")
            for key, _value in plan.values:
                print(f"- {key}")
            if not args.confirmar:
                print("Repite el comando con --confirmar para importar las preferencias.")
                return 0
            configured = args.configuracion or (components_root() / "settings.ini")
            result = import_preferences(plan, configured, cancel=cancel, progress=progress)
            backup = str(result.backup) if result.backup is not None else "sin archivo previo"
            print(f"Aplicadas: {', '.join(result.applied)} · respaldo: {backup}")
        elif args.action == "planificar-actualizacion":
            plan = plan_local_update(args.package, args.target, data_root=args.datos, cancel=cancel,
                                     progress=progress)
            _print_update_plan(plan)
        elif args.action == "aplicar-actualizacion":
            plan = plan_local_update(args.package, args.target, data_root=args.datos, cancel=cancel,
                                     progress=progress)
            _print_update_plan(plan)
            if not args.confirmar:
                print("Repite el comando con --confirmar para aplicar la actualización.")
                return 0
            result = activate_local_update(plan, cancel=cancel, progress=progress)
            print(f"Actualizado de {result.previous_version} a {result.new_version}. "
                  f"Respaldo recuperable: {result.backup_directory}")
    except Cancelled as error:
        print(error)
        return 130
    except (KeyError, MediaError, OSError, ValueError) as error:
        print(f"Error. {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
