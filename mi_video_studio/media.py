"""Detección, inspección y ejecución de herramientas multimedia locales."""

import json
import math
import os
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager
from time import monotonic, sleep
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path, PureWindowsPath


class MediaError(Exception):
    pass


class Cancelled(MediaError):
    pass


@dataclass(frozen=True)
class Media:
    path: Path
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    still: bool = False
    video_index: int = 0
    codec: str = ""
    alpha: bool = False
    audio_index: int = 0
    audio_streams: int = 0

    @property
    def has_video(self):
        return self.width > 0 and self.height > 0

    def alpha_decoder(self):
        if self.alpha and self.codec in {"vp8", "vp9"}:
            return ["-c:v", "libvpx-vp9" if self.codec == "vp9" else "libvpx"]
        return []


@dataclass(frozen=True)
class Tools:
    ffmpeg: Path
    ffprobe: Path

    @classmethod
    def detect(cls, folder=None):
        suffix = ".exe" if os.name == "nt" else ""
        managed = [directory / "bin" for directory in managed_ffmpeg_paths()]
        if getattr(sys, "frozen", False):
            managed.append(Path(sys.executable).parent / "components" / "ffmpeg" / "bin")
        for candidate in ([Path(folder)] if folder else managed):
            files = [candidate / f"{name}{suffix}" for name in ("ffmpeg", "ffprobe")]
            try:
                if all(file.is_file() for file in files):
                    return cls(*(file.resolve() for file in files))
            except OSError:
                continue
        if not folder:
            paths = [shutil.which(name) for name in ("ffmpeg", "ffprobe")]
            if all(paths):
                return cls(*(Path(path).resolve() for path in paths))
        return None

    def probe(self, source, cancel=None, *, timeout=20, formats=None, audio_index=0):
        if type(audio_index) is not int or audio_index < 0:
            raise MediaError("El índice del flujo de audio no es válido.")
        path = Path(source).resolve(strict=True)
        demuxers = ["-format_whitelist", formats] if formats is not None else []
        output = capture([self.ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe",
                          *demuxers, "-show_format", "-show_streams", "-of", "json", path], cancel, timeout=timeout)
        data = json.loads(output)
        streams = data.get("streams", [])
        audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
        if audio_index and audio_index >= len(audio_streams):
            raise MediaError("El archivo no contiene ese flujo de audio.")
        video = next((s for s in streams if s.get("codec_type") == "video"
                      and not s.get("disposition", {}).get("attached_pic")), None) or {}
        info = data.get("format", {})
        audio = bool(audio_streams)
        duration = positive(info.get("duration")) or positive(video.get("duration"))
        still = bool(video) and not duration and not audio and path.suffix.lower() in {
            ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"
        }
        if not still and not duration:
            raise MediaError("No se pudo determinar la duración del archivo.")
        width, height = video.get("width", 0), video.get("height", 0)
        rotation = next((item.get("rotation", 0) for item in video.get("side_data_list", [])
                         if "rotation" in item), 0)
        if rotation % 180 == 90:
            width, height = height, width
        try:
            fps = float(Fraction(video.get("avg_frame_rate", "0")))
        except (ValueError, ZeroDivisionError):
            fps = 0
        pixel_format = video.get("pix_fmt") or ""
        alpha = video.get("tags", {}).get("alpha_mode") == "1" or pixel_format.startswith(
            ("yuva", "gbrap", "rgba", "bgra", "argb", "abgr", "ya"))
        return Media(path, duration, width, height, fps, audio, still, video.get("index", 0),
                     video.get("codec_name", ""), alpha, audio_index if audio else 0, len(audio_streams))

    def verify(self, cancel=None, *, timeout=30):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory(prefix="mvs-test-") as temporary:
            target = Path(temporary) / "prueba.mp4"
            capture([self.ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                     "color=s=64x64:r=15:d=0.2", "-f", "lavfi", "-i", "sine=d=0.2",
                     "-c:v", "libx264", "-c:a", "aac", target], cancel, timeout=timeout)
            metadata = self.probe(target, cancel, timeout=timeout)
            if (metadata.width, metadata.height) != (64, 64) or not metadata.has_audio:
                raise MediaError("FFprobe no devolvió las pistas esperadas en la prueba.")
            capture([self.ffmpeg, "-v", "error", "-i", target, "-f", "null", "-"], cancel, timeout=timeout)
            filters = capture([self.ffmpeg, "-hide_banner", "-filters"], cancel, timeout=timeout)
            has_ass = any(len(parts) > 1 and parts[1] == "ass" for parts in map(str.split, filters.splitlines()))
            if has_ass:
                from .subtitles import Cue, write_ass

                write_ass(Path(temporary) / "test.ass", (Cue(0, 0.2, "Prueba"),), 64, 64, "Clásico")
                capture([self.ffmpeg, "-v", "error", "-i", target, "-vf", "ass=test.ass",
                         "-f", "null", "-"], cancel, cwd=temporary, timeout=timeout)
        return has_ass


def components_root():
    if getattr(sys, "frozen", False):
        bundle = Path(sys.executable).resolve().parent
        if (bundle / "portable.flag").is_file():
            return bundle / "datos" / "components"
        return Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "MiVideoStudio" / "components"
    return Path(__file__).resolve().parents[1] / ".components"


def managed_ffmpeg_paths():
    root = components_root()
    return root / "ffmpeg", root / "ffmpeg-respaldo"


def positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def validate_mp4_name(path):
    name = Path(path).name
    if Path(name).suffix.lower() != ".mp4":
        raise MediaError("El archivo de destino debe tener extensión MP4.")
    if PureWindowsPath(name).is_reserved() or not name.isprintable() or any(c in name for c in '<>:"/\\|?*'):
        raise MediaError("El nombre del MP4 está reservado o contiene caracteres inválidos. Elige otro nombre.")


def protect_sources(destination, sources):
    target = Path(destination).resolve()
    for source in sources:
        original = Path(source).resolve()
        if target == original or (target.exists() and original.exists() and target.samefile(original)):
            raise MediaError("Selecciona un nombre distinto de los archivos originales.")


def publish_output(output, target, overwrite):
    if overwrite:
        output.replace(target)
    elif os.name == "nt":
        output.rename(target)
    else:
        os.link(output, target)


def popen(args, **options):
    options.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.Popen([os.fspath(arg) for arg in args],
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)


def windows_command_units(args):
    command = subprocess.list2cmdline(os.fspath(arg) for arg in args)
    return len(command.encode("utf-16-le", errors="surrogatepass")) // 2 + 1


def kill_process(process):
    if process.poll() is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass


@contextmanager
def owned_process(args, **options):
    """Ejecuta un trabajador local y limita la limpieza a sus propios procesos."""
    if os.name == "nt":
        from .windows_jobs import windows_job

        with windows_job() as attach, popen(args, **options) as process:
            try:
                attach(process)
                yield process
            finally:
                kill_process(process)
    else:
        with popen(args, start_new_session=True, **options) as process:
            try:
                yield process
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def capture(args, cancel=None, *, cwd=None, env=None, timeout=None, binary=False):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Operación cancelada.")
    deadline = None if timeout is None else monotonic() + timeout
    with popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        while True:
            if cancel is not None and cancel.is_set():
                process.kill()
                process.communicate()
                raise Cancelled("Operación cancelada.")
            if deadline is not None and monotonic() >= deadline:
                process.kill()
                process.communicate()
                raise MediaError("Se agotó el tiempo de espera de FFmpeg.")
            try:
                stdout, stderr = process.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode:
            raise MediaError(error_message(stderr))
        return stdout if binary else stdout.decode("utf-8", errors="replace")


def error_message(data):
    return data[-3500:].decode("utf-8", errors="replace").strip() or "El proceso multimedia falló."


def log_tail(path, size=3500):
    with path.open("rb") as log:
        end = log.seek(0, os.SEEK_END)
        log.seek(max(0, end - size))
        return log.read(size)


def progress_updates(stream, size=65536):
    chunk = stream.read(size)
    complete, separator, remainder = chunk.rpartition(b"\n")
    if separator or len(chunk) < size:
        stream.seek(-len(remainder), os.SEEK_CUR)
    return complete.splitlines()
