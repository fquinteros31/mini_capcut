"""Entrada para trabajos del entorno de Python de IA."""

import json
import os
import sys
from pathlib import Path
from time import monotonic, sleep

from .media import MediaError


def main():
    work = Path(sys.argv[1])
    if os.environ.get("MVS_OWNED_WORKER") == "1":
        ready = work / "ready"
        deadline = monotonic() + 10
        while not ready.exists():
            if monotonic() >= deadline:
                print("El editor no pudo preparar el trabajador de IA.", file=sys.stderr)
                return 1
            sleep(0.02)
    request = json.loads((work / "request.json").read_text(encoding="utf-8"))

    class Cancellation:
        def is_set(self):
            return (work / "cancel").exists()

    operation = request["operation"]
    try:
        if operation == "verify":
            import ctranslate2
            import faster_whisper
            import onnxruntime
            from PIL import Image

            if "int8" not in ctranslate2.get_supported_compute_types("cpu") or not Image.new("L", (1, 1)):
                raise MediaError("El entorno no admite el modo INT8 en CPU.")
            result = {"message": f"Faster Whisper {faster_whisper.__version__} · ONNX Runtime {onnxruntime.__version__} · CPU INT8"}
        elif operation == "speech":
            from .speech import process

            result = process(request, Cancellation(), print)
        elif operation == "background":
            from .matte import process

            result = process(request, work, Cancellation(), print)
        else:
            raise MediaError("El trabajo de IA no está disponible.")
    except MediaError as error:
        print(str(error), file=sys.stderr)
        return 1
    (work / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
