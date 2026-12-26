"""Segmentación de personas por fotograma y codificación VP9 con alfa."""

import math
import subprocess
from contextlib import ExitStack
from threading import Event, Thread

from .matte_settings import MatteSettings
from .media import Cancelled, MediaError, error_message, kill_process, log_tail, popen


def process(request, work, cancel, progress):
    import numpy as np
    import onnxruntime as ort
    from PIL import Image

    if cancel.is_set():
        raise Cancelled("Procesamiento de fondo cancelado.")
    settings = MatteSettings(**request.get("mask", {}))
    smoothing = None
    if settings.edge_smoothing:
        from PIL import ImageFilter

        smoothing = ImageFilter.GaussianBlur(settings.edge_smoothing / 50)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(request["model"], sess_options=options, providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    width, height, fps = (request[key] for key in ("width", "height", "fps"))
    frames = max(1, math.ceil(fps * request["duration"]))
    sample = "sample_start" in request
    start = request.get("sample_start", 0)
    # Conserva un segundo de contexto para estabilizar la máscara de la prueba.
    warmup = min(math.floor(start * fps + 1e-7), math.ceil(fps)) if settings.stabilization else 0
    decoder_start = max(0, start - warmup / fps)
    seek_video = ["-ss", f"{decoder_start:.9f}"] if decoder_start else []
    seek_audio = ["-ss", f"{start:.9f}"] if start else []
    limit = ["-frames:v", str(frames + warmup)] if sample else []
    audio_padding = ["-af", "apad"] if sample and request.get("has_audio") else []
    ffmpeg = [request["ffmpeg"], "-hide_banner", "-loglevel", "error"]
    decode = [*ffmpeg, "-nostdin", "-protocol_whitelist", "file,pipe", *seek_video, "-i", request["path"],
              "-map", f"0:{request['video_index']}", "-filter_threads", "1", "-vf",
              f"fps={fps:.8f},scale={width}:{height},setsar=1", *limit, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    encode = [*ffmpeg, "-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{width}x{height}",
              "-framerate", f"{fps:.8f}", "-i", "pipe:0", "-protocol_whitelist", "file,pipe", *seek_audio,
              "-i", request["path"],
              "-map", "0:v:0", "-map", f"1:a:{request.get('audio_index', 0)}?", "-c:v", "libvpx-vp9", "-b:v", "0",
              "-crf", str(request["quality"]),
              "-deadline", "good", "-cpu-used", "5", "-row-mt", "1", "-threads", "3", "-filter_threads", "1",
              "-pix_fmt", "yuva420p", *audio_padding, "-c:a", "libopus", "-b:a", "128k", "-t", str(request["duration"]),
              "-map_metadata", "-1", request["output"]]
    decoded_log, encoded_log = work / "decode.log", work / "encode.log"
    with ExitStack() as stack:
        decode_error = stack.enter_context(decoded_log.open("wb"))
        encode_error = stack.enter_context(encoded_log.open("wb"))
        decoder = stack.enter_context(popen(decode, stdout=subprocess.PIPE, stderr=decode_error))
        stack.callback(kill_process, decoder)
        encoder = stack.enter_context(popen(encode, stdin=subprocess.PIPE, stderr=encode_error))
        stack.callback(kill_process, encoder)
        done = Event()

        def watch_cancellation():
            while not done.wait(0.05):
                if cancel.is_set():
                    kill_process(encoder)
                    kill_process(decoder)
                    return

        watcher = Thread(target=watch_cancellation, daemon=True)
        watcher.start()
        previous = None
        history = settings.stabilization / 100
        count = 0
        frame_size = width * height * 3
        try:
            while data := decoder.stdout.read(frame_size):
                if cancel.is_set():
                    raise Cancelled("Procesamiento de fondo cancelado.")
                if len(data) != frame_size:
                    raise MediaError("El decodificador entregó un fotograma incompleto.")
                image = Image.frombytes("RGB", (width, height), data)
                small = np.asarray(image.resize((192, 192), Image.Resampling.BILINEAR), np.float32)
                model_input = ((small / 127.5) - 1).transpose(2, 0, 1)[None].copy()
                scores = session.run(None, {input_name: model_input})[0][0]
                margin = scores[1] - scores[0]
                mask = np.clip((margin + 0.25) * 2, 0, 1)
                if previous is not None and history:
                    mask = (1 - history) * mask + history * previous
                previous = mask
                if warmup:
                    warmup -= 1
                    continue
                alpha = Image.fromarray((255 * mask).astype(np.uint8))
                if smoothing is not None:
                    alpha = alpha.filter(smoothing)
                image.putalpha(alpha.resize((width, height), Image.Resampling.BILINEAR))
                encoder.stdin.write(image.tobytes())
                count += 1
                if count == 1 or count % 6 == 0:
                    progress(min(95, round(count * 95 / frames)))
            encoder.stdin.close()
            failed = encoder.wait() or decoder.wait() or not count
            if cancel.is_set():
                raise Cancelled("Procesamiento de fondo cancelado.")
            if failed:
                raise MediaError("FFmpeg no pudo generar el video transparente.")
        except (OSError, MediaError) as error:
            if isinstance(error, Cancelled):
                raise
            if cancel.is_set():
                raise Cancelled("Procesamiento de fondo cancelado.") from error
            detail = "\n".join(error_message(data) for path in (decoded_log, encoded_log) if (data := log_tail(path)))
            raise MediaError(f"{error}\n{detail}") from error
        finally:
            done.set()
            watcher.join()
    progress(99)
    return {"frames": count}
