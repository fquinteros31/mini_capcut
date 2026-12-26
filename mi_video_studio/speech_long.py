"""Alinea una transcripción extensa con audio leído por ventanas PCM."""

import re
from dataclasses import replace
from difflib import SequenceMatcher

from .media import Cancelled, MediaError
from .speech import MAX_ALIGNMENT, _align, _normalized_words, _recognize
from .subtitles import Cue

SAMPLE_RATE = 16000
CORE_SECONDS = 22
CONTEXT_SECONDS = 2
BOUNDARY_TOLERANCE = 0.35
ANCHOR_WORDS = 3
MAX_UNANCHORED_TOKENS = 160


class AlignmentReview(MediaError):
    def __init__(self, message, interval=None):
        super().__init__(message)
        self.interval = interval


def _check(cancel):
    if cancel.is_set():
        raise Cancelled("Alineación cancelada.")


def _samples(source, start, end):
    import numpy as np

    source.setpos(start)
    return np.frombuffer(source.readframes(end - start), dtype="<i2").astype(np.float32) / 32768


def _pause(words, nominal):
    gaps = ((left.end + right.start) / 2 for left, right in zip(words, words[1:]) if right.start - left.end >= 0.32)
    nearby = (point for point in gaps if abs(point - nominal) <= 1.4)
    return min(nearby, key=lambda point: abs(point - nominal), default=nominal)


def _reference(model, source, language, cancel, progress):
    total = source.getnframes()
    first = 0
    words = []
    while first < total:
        _check(cancel)
        nominal = min(total, first + CORE_SECONDS * SAMPLE_RATE)
        read_start = max(0, first - CONTEXT_SECONDS * SAMPLE_RATE)
        read_end = min(total, nominal + CONTEXT_SECONDS * SAMPLE_RATE)
        audio = _samples(source, read_start, read_end)
        cues, detected = _recognize(model, audio, language, cancel, lambda _: None, 0, 0)
        _check(cancel)
        if cues and language is None:
            language = detected
        offset = read_start / SAMPLE_RATE
        window = tuple(replace(word, start=word.start + offset, end=word.end + offset)
                       for cue in cues for word in cue.words)
        last = nominal if nominal == total else round(_pause(window, nominal / SAMPLE_RATE) * SAMPLE_RATE)
        for word in window:
            middle = (word.start + word.end) / 2
            if not first / SAMPLE_RATE - BOUNDARY_TOLERANCE <= middle < last / SAMPLE_RATE + BOUNDARY_TOLERANCE:
                continue
            keys = _normalized_words(word.text)
            if not keys:
                continue
            # Un mismo evento puede caer a lados opuestos del corte por pequeñas diferencias de Whisper.
            if any(min(word.end, old.end) - max(word.start, old.start) >= 0.4 * min(word.end - word.start,
                                                                                 old.end - old.start)
                   and keys == _normalized_words(old.text) for old in words[-4:]):
                continue
            words.append(word)
        first = last
        progress(22 + 43 * first // total)
    return sorted(words, key=lambda word: (word.start, word.end)), language


def _unique_anchors(tokens):
    positions = {}
    for index in range(len(tokens) - ANCHOR_WORDS + 1):
        key = tuple(tokens[index:index + ANCHOR_WORDS])
        positions[key] = -1 if key in positions else index
    return {key: index for key, index in positions.items() if index >= 0}


def _ordered_anchors(expected, heard):
    right = _unique_anchors(heard)
    pairs = [(left, right[key]) for key, left in _unique_anchors(expected).items() if key in right]
    # Un ancla que invierte el orden con otra se evalúa dentro del hueco, no como corte seguro.
    suffix_min = [len(heard)] * (len(pairs) + 1)
    for index in range(len(pairs) - 1, -1, -1):
        suffix_min[index] = min(suffix_min[index + 1], pairs[index][1])
    highest = -1
    consumed, other_consumed = 0, 0
    for index, (left, other) in enumerate(pairs):
        if highest < other < suffix_min[index + 1] and left >= consumed and other >= other_consumed:
            yield left, other
            consumed = left + ANCHOR_WORDS
            other_consumed = other + ANCHOR_WORDS
        highest = max(highest, other)


def _matches(left_tokens, right_tokens):
    def pairs(left, right):
        blocks = SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks()
        return {(i + step, j + step) for i, j, size in blocks for step in range(size)}

    forward = pairs(left_tokens, right_tokens)
    backward = {(len(left_tokens) - 1 - i, len(right_tokens) - 1 - j)
                for i, j in pairs(left_tokens[::-1], right_tokens[::-1])}
    return forward & backward, len(forward - backward)


def _map_words(expected, heard, timings, cancel):
    if expected == heard:
        return dict(enumerate(range(len(expected))))
    mapping = {}
    first, other_first = 0, 0
    anchors = [*_ordered_anchors(expected, heard), (len(expected), len(heard))]
    for left, other in anchors:
        _check(cancel)
        e, h = expected[first:left], heard[other_first:other]
        interval = timings[min(other_first, len(timings) - 1)].start, timings[min(other, len(timings) - 1)].end
        if e == h:
            pairs = ((i, i) for i in range(len(e)))
        elif not e or not h:
            pairs = ()
        elif max(len(e), len(h)) > MAX_UNANCHORED_TOKENS:
            raise AlignmentReview("Hay un tramo largo sin coincidencias fiables con el texto.", interval)
        else:
            pairs, ambiguous = _matches(e, h)
            if ambiguous >= ANCHOR_WORDS:
                raise AlignmentReview("Hay varias ubicaciones posibles para una frase repetida o ambigua.", interval)
        mapping.update((first + i, other_first + j) for i, j in pairs)
        if left < len(expected):
            first, other_first = left + ANCHOR_WORDS, other + ANCHOR_WORDS
            mapping.update(zip(range(left, first), range(other, other_first)))
    return mapping


def _groups(unit_times, size, duration):
    # Cada corte pertenece al texto original y a un punto libre entre palabras del audio.
    matched = sorted(unit_times.items())
    first_index, first_time = matched[0]
    first_unit = 0
    lower = 0.0
    if first_index > 8 or size - 1 - matched[-1][0] > 8:
        raise AlignmentReview("El inicio o el fin de la transcripción no tiene una referencia clara en el audio.")
    for (index, left), (next_index, right) in zip(matched, matched[1:]):
        if next_index - index > 9:
            raise AlignmentReview("Hay varias palabras seguidas sin correspondencia en el audio.", (left.end, right.end))
        gap = right.start - left.end
        if next_index != index + 1 or gap < 0:
            continue
        if gap >= 0.58 or left.end - first_time.start >= 11 or next_index - first_unit >= 22:
            boundary = (left.end + right.start) / 2
            yield first_unit, next_index, max(lower, first_time.start - 0.22), min(boundary, left.end + 0.22)
            first_unit, first_time, lower = next_index, right, boundary
    last_time = matched[-1][1]
    yield first_unit, size, max(lower, first_time.start - 0.22), min(duration, last_time.end + 0.22)


def align_long(model, source, transcript, language, cancel, progress):
    total = source.getnframes()
    if (source.getframerate(), source.getnchannels(), source.getsampwidth()) != (SAMPLE_RATE, 1, 2):
        raise MediaError("La alineación necesita un WAV PCM mono a 16 kHz.")
    if not transcript or not _normalized_words(transcript):
        raise MediaError("La transcripción debe contener palabras para alinearlas.")
    units = list(re.finditer(r"\S+", transcript))
    expected, unit_indexes = [], []
    for index, unit in enumerate(units):
        for key in _normalized_words(unit[0]):
            expected.append(key)
            unit_indexes.append(index)
    recognized, language = _reference(model, source, language, cancel, progress)
    heard, timings = [], []
    for word in recognized:
        for key in _normalized_words(word.text):
            heard.append(key)
            timings.append(word)
    if not heard:
        raise AlignmentReview("No se encontró voz en el tramo. Revisa la fuente y los límites elegidos.")
    mapping = _map_words(expected, heard, timings, cancel)
    if len(mapping) < 0.65 * max(len(expected), len(heard)):
        raise AlignmentReview("La transcripción y la voz coinciden poco. Revisa el texto o los tiempos del tramo.")
    unit_times = {}
    for text_index, voice_index in sorted(mapping.items()):
        unit = unit_indexes[text_index]
        word = timings[voice_index]
        prior = unit_times.get(unit)
        unit_times[unit] = replace(word, start=prior.start) if prior else word
    duration = total / SAMPLE_RATE
    result, warnings = [], 0
    for first, last, start, end in _groups(unit_times, len(units), duration):
        _check(cancel)
        a, b = round(start * SAMPLE_RATE), round(end * SAMPLE_RATE)
        if not SAMPLE_RATE // 10 <= b - a <= round(MAX_ALIGNMENT * SAMPLE_RATE):
            raise AlignmentReview("No se encontró un corte fiable dentro del límite de la ventana.", (start, end))
        text_start = units[first].start() if first else 0
        text_end = units[last].start() if last < len(units) else len(transcript)
        literal = transcript[text_start:text_end]
        origin, limit = a / SAMPLE_RATE, b / SAMPLE_RATE
        local_words = [unit_times[index] for index in range(first, last) if index in unit_times]
        # La referencia acota la inferencia al audio de este grupo; el texto sigue siendo el original.
        reference = Cue(max(0.0, local_words[0].start - origin), min(limit, local_words[-1].end) - origin,
                        " ".join(word.text for word in local_words))
        try:
            (cue,), warning = _align(model, _samples(source, a, b), literal, (reference,), language, cancel)
        except Cancelled:
            raise
        except MediaError as error:
            raise AlignmentReview(str(error), (start, end)) from error
        _check(cancel)
        # Escribe las palabras tal como se pegaron si la correspondencia con el modelo es unívoca.
        original_words = [unit[0] for unit in units[first:last] if _normalized_words(unit[0])]
        exact = list(map(_normalized_words, original_words)) == [_normalized_words(word.text) for word in cue.words]
        words = tuple(replace(word, text=text, start=origin + word.start, end=min(limit, origin + word.end))
                      for word, text in zip(cue.words, original_words) if origin + word.start < limit) if exact else ()
        warnings += bool(warning or not exact)
        cue_end = min(limit, origin + cue.end)
        if origin + cue.start >= cue_end:
            raise AlignmentReview("La ventana no produjo un intervalo de palabras válido.", (start, end))
        result.append(replace(cue, start=origin + cue.start, end=cue_end, words=words))
        progress(65 + 32 * b // total)
    _check(cancel)
    progress(98)
    message = f"Revisa {warnings} segmentos con coincidencia parcial o sin tiempos por palabra." if warnings else ""
    return tuple(result), message
