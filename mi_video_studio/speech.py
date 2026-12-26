"""Transcripción y alineación forzada en el proceso de IA."""

import re
import unicodedata
import wave
from dataclasses import asdict
from difflib import SequenceMatcher

from .media import Cancelled, MediaError
from .subtitles import Cue, Word

MAX_ALIGNMENT = 29.5
MIN_ALIGNMENT = 0.1


def _normalized_words(text):
    plain = unicodedata.normalize("NFKD", text.casefold())
    clean = "".join(char for char in plain if not unicodedata.combining(char))
    return re.findall(r"\w+", clean)


def _words(items, limit, offset=0):
    words = []
    previous = 0.0
    for start, end, text in items:
        start = round(min(limit, max(previous, float(start) + offset)), 3)
        end = round(min(limit, float(end) + offset), 3)
        text = text.strip()
        if text and end > start:
            words.append(Word(start, end, text))
            previous = end
    return tuple(words)


def _recognize(model, audio, language, cancel, progress, low, high):
    segments, info = model.transcribe(audio, language=language, beam_size=3, word_timestamps=True,
                                      vad_filter=True, condition_on_previous_text=False)
    duration = info.duration
    cues = []
    for segment in segments:
        if cancel.is_set():
            raise Cancelled("Transcripción cancelada.")
        words = _words(((item.start, item.end, item.word) for item in segment.words or ()), duration)
        start = max(0, round(float(segment.start), 3))
        end = min(round(duration, 3), round(float(segment.end), 3))
        start = min(start, words[0].start) if words else start
        end = max(end, words[-1].end) if words else end
        text = segment.text.strip()
        if text and end > start:
            cues.append(Cue(start, end, text, words))
        progress(min(high, low + int((high - low) * end / duration)))
    return tuple(cues), info.language


def _align(model, audio, transcript, recognition, language, cancel):
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.transcribe import merge_punctuations

    reference = _normalized_words(" ".join(cue.text for cue in recognition))
    entered = _normalized_words(transcript)
    if not entered:
        raise MediaError("La transcripción debe contener palabras para alinearlas.")
    score = SequenceMatcher(None, entered, reference, autojunk=False).ratio()
    if not reference:
        raise MediaError("No se encontró voz en el recorte. Revisa el audio y los límites del recorte.")
    tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language=language)
    tokens = tokenizer.encode(" " + " ".join(transcript.split()))
    if len(tokens) + len(tokenizer.sot_sequence) >= model.max_length:
        raise MediaError("La transcripción es demasiado larga para un solo fragmento. Divide el recorte y el texto.")
    extractor = model.feature_extractor
    sample_rate = extractor.sampling_rate
    limit = len(audio) / sample_rate
    start = max(0, round((recognition[0].start - 0.24) * sample_rate)) if score >= 0.67 else 0
    end = min(len(audio), round((recognition[-1].end + 0.24) * sample_rate)) if score >= 0.67 else len(audio)
    snippet = audio[start:end]
    frames = max(1, len(snippet) // extractor.hop_length)
    features = pad_or_trim(extractor(snippet), extractor.nb_max_frames)
    if cancel.is_set():
        raise Cancelled("Alineación cancelada.")
    encoded = model.encode(features)
    aligned = model.find_alignment(tokenizer, [tokens], encoded, frames)[0]
    merge_punctuations(aligned, "\"'“¿([{-", "\"'.。,，!！?？:：”)]}、")
    words = _words(((entry["start"], entry["end"], entry["word"]) for entry in aligned), limit, start / sample_rate)
    if not words:
        raise MediaError("No fue posible asignar tiempos al texto. Prueba con un fragmento más corto.")
    warning = "" if score >= 0.67 else (
        f"El texto coincide poco con lo que se reconoce en el audio ({score:.0%}). Revisa los tiempos antes de usarlo."
    )
    if len(words) < len(transcript.split()) and not warning:
        warning = "Algunas palabras quedaron sin un intervalo propio. Revisa los tiempos sugeridos."
    return (Cue(words[0].start, words[-1].end, transcript, words),), warning


def process(request, cancel, progress):
    import numpy as np
    from faster_whisper import WhisperModel

    text = request.get("transcript")
    with wave.open(request["audio"], "rb") as source:
        if source.getnframes() < 1600:
            raise MediaError("El recorte contiene menos de una décima de segundo de audio.")
        if cancel.is_set():
            raise Cancelled("Procesamiento de voz cancelado.")
        model = WhisperModel(request["model"], device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)
        progress(22)
        if request.get("long_alignment"):
            from .speech_long import AlignmentReview, align_long

            try:
                cues, message = align_long(model, source, text, request["language"], cancel, progress)
            except AlignmentReview as review:
                return {"cues": [], "message": str(review), "review_interval": review.interval}
            return {"cues": [asdict(cue) for cue in cues], "message": message}
        audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(np.float32) / 32768
    cues, language = _recognize(model, audio, request["language"], cancel, progress, 22, 75 if text is not None else 95)
    message = ""
    if text is not None:
        cues, message = _align(model, audio, text, cues, language, cancel)
    if not cues:
        raise MediaError("No se encontró voz para subtitular en el recorte.")
    progress(98)
    return {"cues": [asdict(cue) for cue in cues], "message": message}
