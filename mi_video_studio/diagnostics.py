"""Diagnóstico local, registro rotativo e informe compartible."""

import ctypes
import importlib.metadata
import json
import logging
import math
import os
import platform
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from .ai_runtime import (DEFAULT_MATTE_SETTINGS, ai_available, preview_background, subtitles_from_audio, verify_ai)
from .component_catalog import MODEL_SPECS, format_bytes
from .media import Cancelled, MediaError, Tools, capture, components_root
from .models import WHISPER, check_model
from .render import Edit, H264Encoder, export_mp4, quick_sync_available

LOGGER = logging.getLogger("mi_video_studio")
LOG_FILE_NAME = "mi-video-studio.log"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3
MAX_DETAIL = 280
STATUS_LABELS = {"ok": "Correcto", "warn": "Aviso", "error": "Error", "untested": "Sin probar"}
_WIN_USER_PATH = re.compile(r"(?i)\b[a-z]:\\(?:[^\\\s\"'<>|?*]+\\)*[^\\\s\"'<>|?*]*")
_WIN_FORWARD_PATH = re.compile(r"(?i)\b[a-z]:/(?:[^\s/\"'<>|?*]+/)*[^\s/\"'<>|?*]*")
_WIN_PROFILE = re.compile(r"(?i)\b[a-z]:\\(?:Users|Documents and Settings)\\[^\\\r\n\"'<>|?*]+")
_UNC_PATH = re.compile(r"\\\\[^\s\"']+")
_POSIX_PATH = re.compile(r"(?<!\S)/(?:[^\s/]+/)*[^\s/]+")
_LOG_HANDLER = None
_LOG_FILE = None
_LOG_ERROR = None


@dataclass(frozen=True)
class DiagnosticCheck:
    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class DiagnosticSamples:
    speech: Path | None = None
    background: Path | None = None
    export: Path | None = None


@dataclass(frozen=True)
class DiagnosticReport:
    generated_at: str
    system: tuple[tuple[str, str], ...]
    log_status: str
    checks: tuple[DiagnosticCheck, ...]
    recent_errors: tuple[str, ...]
    repairs: tuple[str, ...]

    def as_text(self):
        lines = ["INFORME DE DIAGNÓSTICO · Mi Video Studio", f"Generado: {self.generated_at}", "",
                 "SISTEMA"]
        lines.extend(f"- {sanitize_shareable(name)}: {sanitize_shareable(value)}" for name, value in self.system)
        lines.extend(("", "REGISTRO LOCAL", f"- {sanitize_shareable(self.log_status)}", "", "COMPROBACIONES"))
        for check in self.checks:
            lines.append(f"[{STATUS_LABELS[check.status]}] {check.name}: {sanitize_shareable(check.detail)}")
        lines.extend(("", "ERRORES RECIENTES"))
        if self.recent_errors:
            lines.extend(f"- {sanitize_shareable(item)}" for item in self.recent_errors)
        else:
            lines.append("- Sin errores recientes registrados.")
        lines.extend(("", "ACCIONES DE REPARACIÓN"))
        lines.extend(f"- {sanitize_shareable(item)}" for item in self.repairs)
        return "\n".join(lines) + "\n"


def log_directory():
    return components_root().parent / ".cache" / "logs"


def configure_logging(directory=None, *, max_bytes=LOG_MAX_BYTES, backup_count=LOG_BACKUP_COUNT):
    global _LOG_HANDLER, _LOG_FILE, _LOG_ERROR
    close_logging()
    target_dir = Path(directory) if directory is not None else log_directory()
    target = target_dir / LOG_FILE_NAME
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(target, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        LOGGER.addHandler(handler)
        LOGGER.setLevel(logging.INFO)
        LOGGER.propagate = False
        _LOG_HANDLER = handler
        _LOG_FILE = target
        _LOG_ERROR = None
        return target
    except OSError as error:
        _LOG_ERROR = sanitize_shareable(str(error))[:MAX_DETAIL]
        _LOG_FILE = None
        LOGGER.setLevel(logging.INFO)
        LOGGER.propagate = False
        return None


def close_logging():
    global _LOG_HANDLER, _LOG_FILE, _LOG_ERROR
    if _LOG_HANDLER is not None:
        try:
            LOGGER.removeHandler(_LOG_HANDLER)
            _LOG_HANDLER.close()
        except OSError:
            pass
        _LOG_HANDLER = None
    _LOG_FILE = None
    _LOG_ERROR = None


def record_event(phase, duration_s, result, detail=""):
    try:
        seconds = float(duration_s)
        if not math.isfinite(seconds) or seconds < 0:
            seconds = 0.0
    except (TypeError, ValueError):
        seconds = 0.0
    event = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "phase": sanitize_shareable(phase)[:80] or "trabajo",
        "duration_s": round(seconds, 3),
        "result": sanitize_shareable(result)[:30],
        "detail": sanitize_shareable(detail)[:MAX_DETAIL],
    }
    LOGGER.info(json.dumps(event, ensure_ascii=False))


def current_log_file():
    return _LOG_FILE


def log_status():
    if _LOG_FILE is not None:
        return "Registro local activo."
    if _LOG_ERROR is not None:
        return f"Registro local no disponible: {_LOG_ERROR}"
    return "Registro local sin configurar en esta sesión."


def sanitize_shareable(text):
    if text is None:
        return ""
    value = " ".join(str(text).split())
    roots = []
    try:
        roots.append(str(Path.home()))
        components = components_root()
        roots.extend((str(components), str(components.parent)))
    except OSError:
        pass
    for root in sorted({item for item in roots if item and item != os.sep}, key=len, reverse=True):
        value = value.replace(root, "<ruta>")
    value = _WIN_PROFILE.sub("<ruta>", value)
    value = _WIN_USER_PATH.sub("<ruta>", value)
    value = _WIN_FORWARD_PATH.sub("<ruta>", value)
    value = _UNC_PATH.sub("<ruta>", value)
    value = _POSIX_PATH.sub("<ruta>", value)
    return value


def recent_errors(limit=8):
    path = _LOG_FILE
    if path is None:
        return ()
    path = Path(path)
    backups = sorted((candidate for candidate in path.parent.glob(path.name + ".*")
                      if candidate.name[len(path.name) + 1:].isdigit()),
                     key=lambda candidate: int(candidate.name.rsplit(".", 1)[1]), reverse=True)
    events = []
    for candidate in (*backups, path):
        if not candidate.is_file():
            continue
        try:
            with candidate.open("rb") as source:
                source.seek(0, os.SEEK_END)
                size = source.tell()
                source.seek(max(0, size - 65536))
                lines = source.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        file_events = []
        for line in lines:
            try:
                event = json.loads(line)
            except (TypeError, ValueError):
                continue
            if not isinstance(event, dict) or event.get("result") not in ("error", "cancelado"):
                continue
            detail = sanitize_shareable(event.get("detail", ""))[:MAX_DETAIL]
            text = (f"{sanitize_shareable(event.get('time', ''))} · "
                    f"{sanitize_shareable(event.get('phase', 'trabajo'))} · {event.get('result')}")
            if detail:
                text += f" · {detail}"
            file_events.append(text)
        events.extend(file_events[-max(1, limit):])
    return tuple(reversed(events[-limit:]))


def backup_preferences(settings_path, backup_root=None):
    source = Path(settings_path)
    if not source.is_file():
        return None
    folder = Path(backup_root) if backup_root is not None else source.parent.parent / ".cache" / "preferences-backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"{source.stem}-{stamp}{source.suffix or '.ini'}"
    number = 2
    while target.exists():
        target = folder / f"{source.stem}-{stamp}-{number}{source.suffix or '.ini'}"
        number += 1
    try:
        shutil.copy2(source, target)
        if target.read_bytes() != source.read_bytes():
            raise OSError("La copia de seguridad de preferencias no coincide con el original.")
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return target


def reset_preferences(settings_path, backup_root=None):
    """Crea un respaldo verificado y deja las preferencias sin valores."""
    source = Path(settings_path)
    if not source.is_file():
        raise FileNotFoundError("No hay preferencias guardadas para restablecer.")
    backup = backup_preferences(source, backup_root)
    if backup is None or not backup.is_file() or backup.read_bytes() != source.read_bytes():
        raise OSError("No se pudo verificar la copia de seguridad de las preferencias.")
    staging = source.with_name(f".{source.name}.reinicio-{uuid4().hex}.tmp")
    try:
        staging.write_bytes(b"")
        staging.replace(source)
    finally:
        staging.unlink(missing_ok=True)
    return backup


def _memory_text():
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        try:
            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return (f"{status.ullTotalPhys / 1024 ** 3:.1f} GiB totales, "
                        f"{status.ullAvailPhys / 1024 ** 3:.1f} GiB disponibles")
        except (OSError, AttributeError):
            pass
    else:
        try:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
            available = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
            return f"{total / 1024 ** 3:.1f} GiB totales, {available / 1024 ** 3:.1f} GiB disponibles"
        except (AttributeError, OSError, ValueError):
            pass
    return "No disponible"


def _system_info():
    try:
        base = components_root().parent
        usage = shutil.disk_usage(base)
        disk = f"{format_bytes(usage.free)} libres de {format_bytes(usage.total)} en el volumen local"
    except OSError:
        disk = "No disponible"
    try:
        qt_version = importlib.metadata.version("PySide6")
    except importlib.metadata.PackageNotFoundError:
        qt_version = "No disponible"
    return (
        ("Sistema operativo", f"{platform.system()} {platform.release()} ({platform.machine()})"),
        ("Versión del sistema", platform.version() or "No disponible"),
        ("Python", platform.python_version()),
        ("PySide6", qt_version),
        ("Procesador", platform.processor() or "No disponible"),
        ("Memoria", _memory_text()),
        ("Espacio en disco", disk),
    )


def _ffmpeg_version(tools, cancel):
    try:
        lines = capture([tools.ffmpeg, "-version"], cancel).splitlines()
    except Cancelled:
        raise
    except (MediaError, OSError):
        return "Versión no disponible"
    return lines[0].split(" Copyright")[0].strip() if lines else "Versión no disponible"


def _ffmpeg_check(tools, cancel):
    if tools is None:
        return DiagnosticCheck("FFmpeg y FFprobe", "error",
                               "No detectados. Usa Componentes y dependencias para instalarlos o seleccionarlos.")
    try:
        has_ass = tools.verify(cancel)
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck("FFmpeg y FFprobe", "error", sanitize_shareable(str(error)))
    version = _ffmpeg_version(tools, cancel)
    if has_ass:
        return DiagnosticCheck("FFmpeg y FFprobe", "ok",
                               f"{version} · Codificación, decodificación y filtro ASS comprobados.")
    return DiagnosticCheck("FFmpeg y FFprobe", "warn",
                           f"{version} · Codificación y decodificación correctas; falta el filtro ASS para subtítulos.")


def _cpu_encode_check(tools, cancel, progress):
    if tools is None:
        return DiagnosticCheck("Codificación CPU", "untested", "Sin probar: FFmpeg no disponible.")
    try:
        with TemporaryDirectory(prefix="mvs-diagnostico-cpu-") as directory:
            target = Path(directory) / "cpu.mp4"
            capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y",
                     "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=24:d=0.25",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.25",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "128k", "-shortest", str(target)], cancel, timeout=30)
            info = tools.probe(target, cancel, timeout=30)
            if not info.has_video or not info.has_audio:
                raise MediaError("La prueba de CPU no produjo imagen y audio.")
            capture([tools.ffmpeg, "-v", "error", "-i", str(target), "-f", "null", "-"], cancel, timeout=30)
        progress(100)
        return DiagnosticCheck("Codificación CPU", "ok",
                               "H.264/AAC de CPU codificado, inspeccionado y decodificado.")
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck("Codificación CPU", "error", sanitize_shareable(str(error)))


def _quick_sync_check(tools, cancel):
    if tools is None:
        return DiagnosticCheck("Intel Quick Sync", "untested", "Sin probar: FFmpeg no disponible.")
    try:
        available = quick_sync_available(tools, (160, 90), 24, cancel)
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck("Intel Quick Sync", "warn", sanitize_shareable(str(error)))
    if available:
        return DiagnosticCheck("Intel Quick Sync", "ok", "Codificador Quick Sync probado y disponible.")
    return DiagnosticCheck("Intel Quick Sync", "warn",
                           "No disponible en este equipo; la exportación usará CPU como respaldo.")


def _ai_check(cancel, progress):
    if not ai_available():
        return DiagnosticCheck("Motor de IA local", "error",
                               "Entorno local de IA no disponible. Instálalo desde Componentes y dependencias.")
    try:
        message = verify_ai(cancel, progress)
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck("Motor de IA local", "error", sanitize_shareable(str(error)))
    return DiagnosticCheck("Motor de IA local", "ok", sanitize_shareable(message))


def _model_check(spec, cancel):
    try:
        check_model(spec.model, cancel)
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck(spec.name, "error", sanitize_shareable(str(error)))
    return DiagnosticCheck(spec.name, "ok", f"Huellas verificadas · revisión {spec.version[:12]}.")


def _probe_sample(path, tools, cancel):
    media = tools.probe(path, cancel)
    if not media.has_video:
        raise MediaError("La muestra no contiene imagen.")
    return media


def _sample_edit(media, seconds=1.0):
    duration = media.duration if media.duration > 0 else seconds
    end = min(duration, seconds)
    if end <= 0:
        raise MediaError("La muestra no tiene duración utilizable.")
    return Edit(media, 0, end, edge=0)


def _voice_edit(speech, tools, cancel, directory):
    media = tools.probe(speech, cancel)
    if media.has_video:
        if not media.has_audio:
            raise MediaError("La muestra de voz no contiene audio.")
        return _sample_edit(media, 5.0)
    if not media.has_audio:
        raise MediaError("La muestra de voz no contiene imagen ni audio.")
    target = Path(directory) / "muestra-voz.mp4"
    capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y",
             "-f", "lavfi", "-i", "color=c=black:s=320x180:r=24",
             "-i", str(speech), "-shortest", "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", target], cancel, timeout=30)
    return _sample_edit(tools.probe(target, cancel), 5.0)


def _voice_alignment_checks(samples, tools, cancel, progress):
    speech = samples.speech if samples is not None else None
    if speech is None or not Path(speech).is_file():
        reason = "Sin probar: no hay muestra de voz autorizada."
        return (DiagnosticCheck("Prueba de voz", "untested", reason),
                DiagnosticCheck("Alineación", "untested", reason))
    if tools is None:
        reason = "Sin probar: FFmpeg no disponible."
        return (DiagnosticCheck("Prueba de voz", "untested", reason),
                DiagnosticCheck("Alineación", "untested", reason))
    try:
        with TemporaryDirectory(prefix="mvs-diagnostico-voz-") as directory:
            edit = _voice_edit(speech, tools, cancel, directory)
            cues, _warning = subtitles_from_audio(tools, edit, "es", cancel, progress, model=WHISPER)
            if not cues:
                raise MediaError("La prueba de voz no devolvió segmentos.")
            voice = DiagnosticCheck("Prueba de voz", "ok", f"{len(cues)} segmentos reconocidos.")
            text = " ".join(cue.text for cue in cues)
            aligned, _warning = subtitles_from_audio(tools, edit, "es", cancel, progress, model=WHISPER,
                                                     transcript=text)
            if not aligned:
                raise MediaError("La alineación no devolvió segmentos.")
            alignment = DiagnosticCheck("Alineación", "ok", f"{len(aligned)} segmentos alineados.")
            return voice, alignment
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        detail = sanitize_shareable(str(error))
        return (DiagnosticCheck("Prueba de voz", "error", detail),
                DiagnosticCheck("Alineación", "untested", "Sin probar: la prueba de voz no produjo texto."))


def _background_check(samples, tools, cancel, progress):
    sample = samples.background if samples is not None else None
    if sample is None or not Path(sample).is_file():
        return DiagnosticCheck("Prueba de fondo", "untested", "Sin probar: no hay muestra de fondo autorizada.")
    if tools is None:
        return DiagnosticCheck("Prueba de fondo", "untested", "Sin probar: FFmpeg no disponible.")
    try:
        media = _probe_sample(sample, tools, cancel)
        if media.still:
            raise MediaError("La muestra de fondo debe ser un video.")
        with TemporaryDirectory(prefix="mvs-diagnostico-fondo-") as directory:
            target = Path(directory) / "fondo.webm"
            matte = preview_background(tools, media, "Rápido", DEFAULT_MATTE_SETTINGS, 0, target, cancel, progress)
            if not matte.alpha or not matte.has_video:
                raise MediaError("La prueba de fondo no produjo transparencia.")
        return DiagnosticCheck("Prueba de fondo", "ok", "Fondo transparente generado y verificado.")
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck("Prueba de fondo", "error", sanitize_shareable(str(error)))


def _export_check(samples, tools, cancel, progress):
    sample = samples.export if samples is not None and samples.export is not None else None
    if sample is None and samples is not None:
        sample = samples.speech or samples.background
    if sample is None or not Path(sample).is_file():
        return DiagnosticCheck("Prueba de exportación", "untested",
                               "Sin probar: no hay muestra autorizada para exportar.")
    if tools is None:
        return DiagnosticCheck("Prueba de exportación", "untested", "Sin probar: FFmpeg no disponible.")
    try:
        media = _probe_sample(sample, tools, cancel)
        edit = _sample_edit(media, 1.0)
        with TemporaryDirectory(prefix="mvs-diagnostico-export-") as directory:
            target = Path(directory) / "diagnostico.mp4"
            export_mp4(tools, edit, target, cancel, progress, encoder=H264Encoder.CPU)
            info = tools.probe(target, cancel)
            if not info.has_video or not info.width or not info.height:
                raise MediaError("La exportación de prueba no produjo un video válido.")
            capture([tools.ffmpeg, "-v", "error", "-i", str(target), "-f", "null", "-"], cancel, timeout=30)
        return DiagnosticCheck("Prueba de exportación", "ok",
                               f"MP4 exportado y decodificado ({info.width}×{info.height}, "
                               f"{info.duration:.1f} s).")
    except Cancelled:
        raise
    except (MediaError, OSError) as error:
        return DiagnosticCheck("Prueba de exportación", "error", sanitize_shareable(str(error)))


def _repair_actions(checks):
    actions = []
    status = {check.name: check.status for check in checks}
    if status.get("FFmpeg y FFprobe") in ("warn", "error"):
        actions.append("Abre Componentes y dependencias para instalar, reparar o verificar FFmpeg y FFprobe "
                       "(incluido el filtro ASS).")
    if status.get("Codificación CPU") == "error":
        actions.append("La codificación de CPU falló. Repara FFmpeg y FFprobe en Componentes y dependencias.")
    if status.get("Motor de IA local") in ("warn", "error"):
        actions.append("Instala o verifica el entorno local de IA en Componentes y dependencias.")
    missing = [check.name for check in checks if check.status == "error" and check.name not in
               ("FFmpeg y FFprobe", "Codificación CPU", "Motor de IA local", "Prueba de voz",
                "Prueba de fondo", "Prueba de exportación")]
    if missing:
        actions.append("Descarga o repara estos modelos en Componentes y dependencias: " + ", ".join(missing) + ".")
    if status.get("Intel Quick Sync") == "warn":
        actions.append("Revisa controladores Intel o usa el codificador CPU.")
    if status.get("Prueba de voz") == "error" or status.get("Prueba de fondo") == "error" or \
            status.get("Prueba de exportación") == "error":
        actions.append("Revisa las muestras autorizadas y vuelve a ejecutar el diagnóstico.")
    if _LOG_ERROR is not None:
        actions.append("Comprueba los permisos de escritura de la carpeta local de datos.")
    if not actions:
        actions.append("No hay reparaciones urgentes. Puedes volver a ejecutar el diagnóstico cuando cambie el equipo.")
    return tuple(actions)


def run_diagnostics(tools=None, *, cancel=None, progress=None, samples=None):
    cancel = cancel if cancel is not None else Event()
    if cancel.is_set():
        raise Cancelled("Diagnóstico cancelado.")
    checks = []
    total = 13
    current = 0

    def report(check):
        nonlocal current
        if cancel.is_set():
            raise Cancelled("Diagnóstico cancelado.")
        checks.append(check)
        current += 1
        if progress is not None:
            progress(round(current * 100 / total))

    def local_progress(value):
        if progress is not None:
            progress(min(99, round((current + max(0, min(100, value)) / 100) * 100 / total)))

    report(_ffmpeg_check(tools, cancel))
    report(_cpu_encode_check(tools, cancel, local_progress))
    if cancel.is_set():
        raise Cancelled("Diagnóstico cancelado.")
    report(_quick_sync_check(tools, cancel))
    report(_ai_check(cancel, local_progress))
    for spec in MODEL_SPECS:
        if cancel.is_set():
            raise Cancelled("Diagnóstico cancelado.")
        report(_model_check(spec, cancel))
    voice, alignment = _voice_alignment_checks(samples, tools, cancel, local_progress)
    report(voice)
    report(alignment)
    report(_background_check(samples, tools, cancel, local_progress))
    report(_export_check(samples, tools, cancel, local_progress))
    if cancel.is_set():
        raise Cancelled("Diagnóstico cancelado.")
    if progress is not None:
        progress(100)
    return DiagnosticReport(
        generated_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        system=tuple((name, sanitize_shareable(value)) for name, value in _system_info()),
        log_status=sanitize_shareable(log_status()),
        checks=tuple(checks),
        recent_errors=recent_errors(),
        repairs=_repair_actions(checks),
    )
