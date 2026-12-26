"""Contrato de motores locales y adaptador HTTP de Ollama."""

import http.client
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from typing import Protocol

from .media import Cancelled, MediaError, components_root, owned_process


@dataclass(frozen=True)
class LanguageModel:
    name: str
    label: str
    gigabytes: float
    ram_gib: int


MODELS = (LanguageModel("qwen3:4b", "Qwen3 4B · recomendado", 2.5, 8),
          LanguageModel("qwen3:8b", "Qwen3 8B", 5.2, 12))


class LocalEngine(Protocol):
    name: str
    models: tuple[LanguageModel, ...]

    def status(self, cancel, *, start=True) -> tuple[str, dict]: ...
    def generate(self, model, system, prompt, schema, cancel) -> str: ...
    def pull(self, model, cancel, progress, status) -> None: ...
    def repair(self, model, cancel, progress, status) -> None: ...
    def stop(self) -> None: ...


def managed_root():
    return components_root() / "ollama"


def model_store():
    existing = [os.environ.get("OLLAMA_MODELS"), str(Path.home() / ".ollama" / "models")]
    return next((Path(path) for path in existing if path and not path.startswith(("\\\\", "//"))
                 and Path(path).is_dir()), components_root() / "ollama-models")


def find_executable(selected=None):
    local = os.getenv("LOCALAPPDATA")
    candidates = (selected, shutil.which("ollama"),
                  Path(local) / "Programs" / "Ollama" / "ollama.exe" if local else None,
                  managed_root() / "engine" / "ollama.exe", managed_root() / "previous-engine" / "ollama.exe")
    return next((Path(candidate).resolve() for candidate in candidates
                 if candidate and Path(candidate).is_file()), None)


class Ollama:
    name = "Ollama"
    models = MODELS

    def __init__(self, selected=None):
        self.selected = selected
        self.port = None
        self.process = None
        self.process_session = None
        self.store = None

    @staticmethod
    def _cancelled(cancel):
        if cancel.is_set():
            raise Cancelled("Operación del asistente cancelada.")

    def _messages(self, route, cancel, *, payload=None, port=None, timeout=180, stream=False):
        self._cancelled(cancel)
        connection = http.client.HTTPConnection("127.0.0.1", port or self.port or 11434, timeout=timeout)
        finished = Event()

        def interrupt():
            while not finished.wait(0.2):
                connected = connection.sock
                if cancel.is_set() and connected is not None:
                    try:
                        connected.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

        Thread(target=interrupt, daemon=True).start()
        try:
            connection.request("GET" if payload is None else "POST", route,
                               body=None if payload is None else json.dumps(payload).encode("utf-8"),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise MediaError(f"Ollama respondió con HTTP {response.status}.")
            while True:
                self._cancelled(cancel)
                raw = response.readline(2_000_001) if stream else response.read(8_000_001)
                self._cancelled(cancel)
                if not raw:
                    break
                if len(raw) > (2_000_000 if stream else 8_000_000):
                    raise MediaError("La respuesta de Ollama excedió el tamaño permitido.")
                item = json.loads(raw)
                if not isinstance(item, dict):
                    raise MediaError("Ollama devolvió una respuesta inesperada.")
                if item.get("error"):
                    raise MediaError(str(item["error"])[:700])
                yield item
                if not stream:
                    return
        except (OSError, ValueError, http.client.HTTPException) as error:
            self._cancelled(cancel)
            raise MediaError("No se pudo comunicar con Ollama en este equipo.") from error
        finally:
            finished.set()
            connection.close()

    def _get(self, route, cancel, **options):
        return next(self._messages(route, cancel, **options), {})

    def _version(self, port, cancel):
        version = self._get("/api/version", cancel, port=port, timeout=2).get("version")
        if not isinstance(version, str) or not version:
            raise MediaError("Ese servicio local no informó una versión de Ollama.")
        return version

    def detect(self, cancel):
        """Consulta el servicio existente. No inicia procesos ni instala archivos."""
        for port in dict.fromkeys((self.port, None if self.selected else 11434)):
            if port is None:
                continue
            try:
                version = self._version(port, cancel)
            except MediaError as error:
                if isinstance(error, Cancelled):
                    raise
                continue
            self.port = port
            return version
        return None

    def _connect(self, cancel):
        if version := self.detect(cancel):
            return version
        executable = find_executable(self.selected)
        if executable is None:
            raise MediaError("Ollama aún no está disponible. Puedes localizarlo o instalar la copia portable.")
        self.stop()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.store = model_store()
        env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_NO_CLOUD="1",
                   OLLAMA_MODELS=str(self.store), OLLAMA_CONTEXT_LENGTH="4096", OLLAMA_NUM_PARALLEL="1")
        session = owned_process([executable, "serve"], cwd=executable.parent, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.process = session.__enter__()
        self.process_session = session
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                self._cancelled(cancel)
                if self.process.poll() is not None:
                    break
                try:
                    version = self._version(port, cancel)
                except MediaError as error:
                    if isinstance(error, Cancelled):
                        raise
                    cancel.wait(0.35)
                else:
                    self.port = port
                    return version
            raise MediaError("Se encontró Ollama, pero el servicio no pudo iniciarse.")
        except (Cancelled, MediaError):
            self.stop()
            raise

    def status(self, cancel, *, start=True):
        version = self._connect(cancel) if start else self.detect(cancel)
        if not version:
            return "", {}
        data = self._get("/api/tags", cancel, timeout=5)
        models = {entry["name"]: entry for entry in data.get("models", [])
                  if isinstance(entry, dict) and isinstance(entry.get("name"), str)}
        return version, models

    def _known(self, model):
        if model not in {candidate.name for candidate in self.models}:
            raise MediaError("Selecciona un modelo local compatible.")

    def _show_local(self, model, cancel):
        metadata = self._get("/api/show", cancel, payload={"model": model}, timeout=10)
        if (metadata.get("remote_model") or metadata.get("remote_host") or
                not metadata.get("model_info") or metadata.get("details", {}).get("format") != "gguf"):
            raise MediaError("Selecciona una copia local GGUF del modelo. Se encontró otra variante.")

    def generate(self, model, system, prompt, schema, cancel):
        self._known(model)
        _, installed = self.status(cancel)
        if model not in installed:
            raise MediaError("El modelo seleccionado aún no está descargado.")
        self._show_local(model, cancel)
        data = {"model": model, "system": system, "prompt": prompt, "format": schema, "think": False,
                "stream": True, "keep_alive": "2m",
                "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 600}}
        pieces, size = [], 0
        for item in self._messages("/api/generate", cancel, payload=data, stream=True):
            piece = item.get("response", "")
            if not isinstance(piece, str):
                break
            size += len(piece)
            if size > 24000:
                raise MediaError("El plan generado excedió el tamaño permitido.")
            pieces.append(piece)
            if item.get("done"):
                return "".join(pieces)
        raise MediaError("Ollama no terminó de generar el plan.")

    def pull(self, model, cancel, progress, status):
        self._known(model)
        self._connect(cancel)
        totals, counts = {}, {}
        for item in self._messages("/api/pull", cancel, payload={"model": model, "stream": True}, stream=True):
            message = str(item.get("status", ""))[:200]
            digest = item.get("digest")
            if digest and isinstance(item.get("total"), int) and isinstance(item.get("completed"), int):
                totals[digest] = item["total"]
                counts[digest] = item["completed"]
                total = sum(totals.values())
                if total > 0:
                    received = sum(counts.values())
                    progress(min(99, round(100 * received / total)))
                    message = f"{received / 1e6:.0f} de {total / 1e6:.0f} MB en las capas anunciadas"
            if message:
                status(message)
            if item.get("status") == "success":
                self._show_local(model, cancel)
                progress(100)
                return
        raise MediaError("La descarga se interrumpió. Ollama puede reutilizar las capas ya recibidas.")

    def repair(self, model, cancel, progress, status):
        self._known(model)
        self._connect(cancel)
        if self.process is not None and self.process.poll() is None and self.store == components_root() / "ollama-models":
            family, tag = model.split(":")
            manifest = self.store / "manifests" / "registry.ollama.ai" / "library" / family / tag
            if manifest.is_file():
                status("Verificando las capas locales del modelo…")
                try:
                    with manifest.open("rb") as source:
                        recorded = json.loads(source.read(2_000_000))
                except (ValueError, OSError):
                    recorded = {}
                layers = recorded.get("layers", ()) if isinstance(recorded, dict) else ()
                entries = (recorded.get("config", {}), *layers) if isinstance(layers, list) else ()
                for entry in entries:
                    self._cancelled(cancel)
                    digest = entry.get("digest", "") if isinstance(entry, dict) else ""
                    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                        continue
                    blob = self.store / "blobs" / digest.replace(":", "-")
                    if not blob.is_file() or blob.is_symlink():
                        continue
                    computed = hashlib.sha256()
                    with blob.open("rb") as source:
                        while chunk := source.read(1024 * 1024):
                            self._cancelled(cancel)
                            computed.update(chunk)
                    if computed.hexdigest() != digest[7:]:
                        blob.unlink()
        self.pull(model, cancel, lambda value: progress(round(value * 0.9)), status)
        status("Comprobando la inferencia reparada…")
        schema = {"type": "object", "properties": {"ok": {"const": True}}, "required": ["ok"]}
        if json.loads(self.generate(model, "Responde en JSON.", 'Devuelve {"ok":true}.', schema, cancel)) != {"ok": True}:
            raise MediaError("La inferencia todavía no produjo la respuesta esperada.")
        progress(100)

    def stop(self):
        session, self.process_session = self.process_session, None
        self.process = None
        self.port = None
        self.store = None
        if session is not None:
            session.__exit__(None, None, None)


ENGINES = {Ollama.name: Ollama}
