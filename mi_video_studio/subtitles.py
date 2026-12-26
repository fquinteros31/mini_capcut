"""Subtítulos editables e intercambio de formatos locales."""

import html
import math
import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .media import MediaError, protect_sources, publish_output

MAX_CAPTION_HEIGHT = 85
READABLE_CHARACTERS_PER_SECOND = 17
READABLE_CHARACTERS_PER_LINE = 42
READABLE_LINES = 2
HIGHLIGHT_GROUP_SIZE = 6


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str
    color: str | None = None

    def __post_init__(self):
        if not (math.isfinite(self.start) and math.isfinite(self.end) and 0 <= self.start < self.end):
            raise ValueError("El fin de la palabra debe ser posterior a su inicio.")
        if not self.text.strip():
            raise ValueError("La palabra necesita texto.")
        if self.color is not None and (not isinstance(self.color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", self.color)):
            raise ValueError("El color de la palabra debe usar el formato #RRGGBB.")


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str
    words: tuple[Word, ...] = ()
    group_id: int = 0

    def __post_init__(self):
        if not (math.isfinite(self.start) and math.isfinite(self.end) and 0 <= self.start < self.end):
            raise ValueError("El fin del subtítulo debe ser posterior a su inicio.")
        if not self.text.strip():
            raise ValueError("El subtítulo necesita texto.")
        previous = self.start
        for word in self.words:
            if word.start < previous or word.end > self.end:
                raise ValueError("Los tiempos de las palabras deben estar ordenados y dentro del subtítulo.")
            previous = word.end


def _word_key(text):
    letters = "".join(char for char in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(char))
    return re.sub(r"^\W+|\W+$", "", letters) or letters


def revise_cue(original, start, end, text, *, word_order_confirmed=False):
    """Devuelve el borrador y, si corresponde, el motivo por el que quedaría sin tiempos por palabra."""
    if not text.strip():
        return None, "La frase se quitó." if original and original.words else ""
    if original and (start, end, text) == (original.start, original.end, original.text):
        return original, ""
    draft = Cue(start, end, text, group_id=original.group_id if original else 0)
    if not original or not original.words:
        return draft, ""

    old_tokens = original.text.split()
    new_tokens = text.split()
    words = original.words
    if new_tokens != old_tokens:
        if len(old_tokens) != len(new_tokens):
            return draft, "Cambió la cantidad de palabras."
        old_keys = tuple(map(_word_key, old_tokens))
        new_keys = tuple(map(_word_key, new_tokens))
        if old_keys != tuple(_word_key(word.text.strip()) for word in words):
            return draft, "El texto anterior no coincide con las palabras temporizadas."
        changes = [(old, new) for old, new in zip(old_keys, new_keys) if old != new]
        if not word_order_confirmed and {old for old, _ in changes} & {new for _, new in changes}:
            return draft, "Cambió el orden de las palabras o su correspondencia es ambigua."
        words = tuple(word if word_order_confirmed and old == new else replace(word, text=new)
                      for word, old, new in zip(words, old_tokens, new_tokens))

    offset = start - original.start
    if offset and math.isclose(end - original.end, offset, rel_tol=0, abs_tol=1e-9):
        # Fijar los extremos compartidos evita salir del intervalo por redondeo binario.
        words = tuple(replace(word, start=start if word.start == original.start else word.start + offset,
                              end=end if word.end == original.end else word.end + offset) for word in words)
    if words[0].start < start or words[-1].end > end:
        return draft, "Hay palabras fuera del nuevo intervalo."
    return replace(draft, words=words), ""


def split_cue(cue, after):
    """Divide después de un número de palabras y mantiene el intervalo total."""
    tokens = tuple(re.finditer(r"\S+", cue.text))
    if not 0 < after < len(tokens):
        raise ValueError("Elige un punto entre dos palabras.")
    offset = tokens[after].start()
    aligned = tuple(word.text.casefold() for word in cue.words) == tuple(
        token.group().casefold() for token in tokens)
    if aligned:
        boundary = cue.words[after].start
        left, right = cue.words[:after], cue.words[after:]
    else:
        boundary = round(cue.start + (cue.end - cue.start) * after / len(tokens), 3)
        left = right = ()
    if not round(cue.start, 3) < round(boundary, 3) < round(cue.end, 3):
        raise ValueError("El intervalo es demasiado breve para dividirlo en ese punto.")
    return (Cue(cue.start, boundary, cue.text[:offset].rstrip(), left, cue.group_id),
            Cue(boundary, cue.end, cue.text[offset:], right, cue.group_id))


def join_cues(first, second):
    """Une dos frases en orden cronológico, con tiempos completos cuando son compatibles."""
    first, second = sorted((first, second), key=lambda cue: cue.start)
    words = ()
    if first.words and second.words and first.words[-1].end <= second.words[0].start:
        words = first.words + second.words
    return Cue(first.start, max(first.end, second.end), f"{first.text.rstrip()} {second.text.lstrip()}", words,
               first.group_id if first.group_id == second.group_id else 0)


TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?")


def parse_time(value):
    match = TIME.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"Tiempo inválido ({value}). Usa hh:mm:ss.mmm.")
    hours, minutes, seconds, decimals = match.groups()
    if int(seconds) >= 60 or (hours is not None and int(minutes) >= 60):
        raise ValueError(f"Tiempo inválido ({value}).")
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + float(f"0.{decimals or 0}")


def format_time(seconds, separator=".", precision=3):
    units = 10 ** precision
    whole, fraction = divmod(round(seconds * units), units)
    hours, rest = divmod(whole, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{fraction:0{precision}}"


def read_text(path):
    data = Path(path).read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def import_cues(path):
    path = Path(path)
    content = read_text(path).replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    if path.suffix.lower() == ".ass":
        columns = "layer start end style name marginl marginr marginv effect text".split()
        for line in content.splitlines():
            key, _, value = line.partition(":")
            if key.strip().lower() == "format":
                header = [item.strip().lower() for item in value.split(",")]
                if {"start", "end", "text"} <= set(header):
                    columns = header
            if key.strip().lower() != "dialogue":
                continue
            parts = dict(zip(columns, value.strip().split(",", len(columns) - 1)))
            if not {"text", "start", "end"} <= parts.keys():
                raise ValueError("Hay un diálogo ASS incompleto.")
            text = re.sub(r"\{[^}]*\}", "", parts["text"]).replace(r"\N", "\n")
            text = text.replace(r"\n", "\n").replace(r"\h", " ")
            cues.append(Cue(parse_time(parts["start"]), parse_time(parts["end"]), text))
    else:
        for block in re.split(r"\n[ \t]*\n", content.strip()):
            if block.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
                continue
            lines = block.splitlines()
            index = next((i for i, line in enumerate(lines) if "-->" in line), None)
            if index is None:
                continue
            start, end = lines[index].split("-->", 1)
            end = end.strip().split(maxsplit=1)
            text = html.unescape(re.sub(r"</?[a-zA-Z][^<>]*>", "", "\n".join(lines[index + 1:])))
            cues.append(Cue(parse_time(start), parse_time(end[0] if end else ""), text))
    if not cues:
        raise ValueError("No se encontraron subtítulos con tiempos válidos.")
    return tuple(sorted(cues, key=lambda cue: cue.start))


STYLES = {"Clásico": (0.052, "&H00FFFFFF", 2, 2),
          "Publicidad": (0.067, "&H0070F0FF", 3, 2),
          "Minimalista": (0.043, "&H00FFFFFF", 1, 0),
          "Por palabra": (0.067, "&H0070F0FF", 3, 2),
          "Resaltado": (0.06, "&H00FFFFFF", 3, 2)}


CAPTION_FONTS = ("Arial", "Arial Black", "Calibri", "Georgia", "Impact", "Segoe UI", "Verdana")
CAPTION_ALIGNMENTS = {"left": 1, "center": 2, "right": 3}
CAPTION_LAYOUT_DEFAULTS = {"background_color": "#000000", "background_opacity": 0, "text_opacity": 100,
                           "alignment": "center", "horizontal_position": 0, "character_spacing": 0}
CAPTION_TEXT_DEFAULTS = {"words_per_line": 0, "max_lines": 0, "words_per_group": 0, "letter_case": "original"}
CAPTION_FADE_DEFAULTS = {"fade_in_ms": 0, "fade_out_ms": 0}
CAPTION_ZOOM_DEFAULTS = {"zoom_in_ms": 0, "zoom_start": 80}
CAPTION_BOUNCE_DEFAULTS = {"bounce_in_ms": 0, "bounce_peak": 118}
CAPTION_SLIDE_DEFAULTS = {"slide_in_ms": 0, "slide_offset": 12}
CAPTION_WRITING_DEFAULTS = {"type_on_ms": 0}
MAX_CAPTION_FADE_MS = 5000
MAX_CAPTION_ZOOM_MS = 5000
MAX_CAPTION_BOUNCE_MS = 5000
MAX_CAPTION_BOUNCE_SCALE = 140
MAX_CAPTION_SLIDE_MS = 5000
MAX_CAPTION_SLIDE_OFFSET = 30
MAX_CAPTION_WRITING_MS = 5000
MIN_CAPTION_ZOOM_SCALE = 50
CAPTION_ANIMATION_HOLD_MS = 50


@dataclass(frozen=True)
class CaptionStyle:
    name: str
    base: str
    font: str
    size: float
    color: str
    outline: int
    shadow: int
    highlight: str = "#FFB487"
    border: str = "#1D1913"
    background_color: str = CAPTION_LAYOUT_DEFAULTS["background_color"]
    background_opacity: int = CAPTION_LAYOUT_DEFAULTS["background_opacity"]
    text_opacity: int = CAPTION_LAYOUT_DEFAULTS["text_opacity"]
    alignment: str = CAPTION_LAYOUT_DEFAULTS["alignment"]
    horizontal_position: int = CAPTION_LAYOUT_DEFAULTS["horizontal_position"]
    character_spacing: int = CAPTION_LAYOUT_DEFAULTS["character_spacing"]
    words_per_line: int = 0
    max_lines: int = 0
    words_per_group: int = 0
    letter_case: str = "original"
    fade_in_ms: int = 0
    fade_out_ms: int = 0
    progressive_highlight: bool = False
    zoom_in_ms: int = CAPTION_ZOOM_DEFAULTS["zoom_in_ms"]
    zoom_start: int = CAPTION_ZOOM_DEFAULTS["zoom_start"]
    bounce_in_ms: int = CAPTION_BOUNCE_DEFAULTS["bounce_in_ms"]
    bounce_peak: int = CAPTION_BOUNCE_DEFAULTS["bounce_peak"]
    slide_in_ms: int = CAPTION_SLIDE_DEFAULTS["slide_in_ms"]
    slide_offset: int = CAPTION_SLIDE_DEFAULTS["slide_offset"]
    type_on_ms: int = CAPTION_WRITING_DEFAULTS["type_on_ms"]

    def __post_init__(self):
        if (not isinstance(self.name, str) or not self.name.isprintable() or self.name != self.name.strip()
                or not 1 <= len(self.name) <= 32 or self.name.casefold() in {key.casefold() for key in STYLES}
                or not isinstance(self.base, str) or self.base not in STYLES or self.font not in CAPTION_FONTS
                or type(self.size) not in (int, float) or not 2 <= self.size <= 15
                or any(type(n) is not int or not 0 <= n <= 10 for n in (self.outline, self.shadow))
                or any(not isinstance(c, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", c)
                       for c in (self.color, self.highlight, self.border, self.background_color))
                or not isinstance(self.alignment, str) or self.alignment not in CAPTION_ALIGNMENTS
                or any(type(n) is not int or not 0 <= n <= 100
                       for n in (self.background_opacity, self.text_opacity, self.horizontal_position))
                or type(self.character_spacing) is not int or not -10 <= self.character_spacing <= 30
                or any(type(value) is not int or not 0 <= value <= maximum for value, maximum in
                       ((self.words_per_line, 20), (self.max_lines, 6), (self.words_per_group, 60)))
                or self.letter_case not in ("original", "upper", "lower")
                or any(type(value) is not int or not 0 <= value <= MAX_CAPTION_FADE_MS
                       for value in (self.fade_in_ms, self.fade_out_ms))
                or type(self.progressive_highlight) is not bool
                or (self.progressive_highlight and self.base != "Resaltado")
                or type(self.zoom_in_ms) is not int or not 0 <= self.zoom_in_ms <= MAX_CAPTION_ZOOM_MS
                or type(self.zoom_start) is not int or not MIN_CAPTION_ZOOM_SCALE <= self.zoom_start <= 100
                or type(self.bounce_in_ms) is not int or not 0 <= self.bounce_in_ms <= MAX_CAPTION_BOUNCE_MS
                or type(self.bounce_peak) is not int or not 100 <= self.bounce_peak <= MAX_CAPTION_BOUNCE_SCALE
                or type(self.slide_in_ms) is not int or not 0 <= self.slide_in_ms <= MAX_CAPTION_SLIDE_MS
                or type(self.slide_offset) is not int or not (-MAX_CAPTION_SLIDE_OFFSET <= self.slide_offset
                                                              <= MAX_CAPTION_SLIDE_OFFSET)
                or type(self.type_on_ms) is not int or not 0 <= self.type_on_ms <= MAX_CAPTION_WRITING_MS):
            raise ValueError("Revisa el nombre y los ajustes del estilo de subtítulos.")

    def __str__(self):
        return self.name

    @property
    def has_slide(self):
        return self.slide_in_ms > 0 and self.slide_offset != 0

    def to_record(self):
        record = asdict(self)
        for key, default in (CAPTION_LAYOUT_DEFAULTS | CAPTION_TEXT_DEFAULTS | CAPTION_FADE_DEFAULTS
                             | CAPTION_ZOOM_DEFAULTS | CAPTION_BOUNCE_DEFAULTS | CAPTION_SLIDE_DEFAULTS
                             | CAPTION_WRITING_DEFAULTS).items():
            if record[key] == default:
                del record[key]
        if not self.progressive_highlight:
            del record["progressive_highlight"]
        return record

    @classmethod
    def from_base(cls, base):
        size, color, outline, shadow = STYLES[base]
        return cls("Personalizado", base, "Arial", round(size * 100, 1),
                   "#" + color[-2:] + color[-4:-2] + color[-6:-4], outline, shadow)


def _bgr(rgb):
    return rgb[5:7] + rgb[3:5] + rgb[1:3]


def ass_text(text):
    return (text.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")
            .replace("\r", "").replace("\n", r"\N"))


@dataclass(frozen=True)
class _CaptionPassage:
    start: float
    end: float
    parts: tuple[tuple[str, Word | None], ...]
    highlight: bool = False


def _caption_pages(entries, words_per_group, words_per_line, max_lines):
    """Corta el texto visual sin descartar palabras ni modificar el subtítulo guardado."""
    parts = []
    first, lines, count, letters = 0, 1, 0, 0
    for index, (separator, label, word) in enumerate(entries):
        wrap = count and ("\n" in separator or (words_per_line and count >= words_per_line)
                          or (max_lines and letters + 1 + len(label) > READABLE_CHARACTERS_PER_LINE))
        if parts and ((words_per_group and index - first >= words_per_group) or (wrap and lines >= max_lines > 0)):
            yield first, index, tuple(parts)
            parts = []
            first, lines, count, letters = index, 1, 0, 0
            wrap = False
        if parts:
            if wrap:
                lines, count, letters = lines + 1, 0, 0
                parts.append(("\n", None))
            else:
                parts.append((" ", None))
                letters += 1
        parts.append((label, word))
        count += 1
        letters += len(label)
    if parts:
        yield first, len(entries), tuple(parts)


def _caption_passages(cue, style):
    custom = isinstance(style, CaptionStyle)
    base = style.base if custom else style
    case = style.letter_case if custom else "original"
    change_case = str.upper if case == "upper" else str.lower if case == "lower" else str
    group_size = style.words_per_group if custom else 0
    per_line = style.words_per_line if custom else 0
    max_lines = style.max_lines if custom else 0
    if cue.words and base == "Por palabra":
        for word in cue.words:
            yield _CaptionPassage(word.start, word.end, ((change_case(word.text.strip()), word),))
        return
    if cue.words and base == "Resaltado":
        entries = tuple((" ", change_case(word.text.strip()), word) for word in cue.words)
        for first, last, parts in _caption_pages(entries, group_size or HIGHLIGHT_GROUP_SIZE, per_line, max_lines):
            yield _CaptionPassage(cue.words[first].start, cue.words[last - 1].end, parts, highlight=True)
        return

    text = cue.text.strip()
    tokens = tuple(re.finditer(r"\S+", text))
    aligned = (len(tokens) == len(cue.words)
               and all(_word_key(token[0]) == _word_key(word.text.strip()) for token, word in zip(tokens, cue.words)))
    entries, position = [], 0
    for index, token in enumerate(tokens):
        entries.append((text[position:token.start()], change_case(token[0]), cue.words[index] if aligned else None))
        position = token.end()
    if not (group_size or per_line or max_lines):
        parts = tuple(part for sep, label, word in entries for part in ((sep, None), (label, word)) if part[0])
        yield _CaptionPassage(cue.start, cue.end, parts)
        return

    def time(index):
        if index == len(entries):
            return cue.end
        if not index:
            return cue.start
        return (cue.words[index].start if aligned else
                cue.start + (cue.end - cue.start) * index / len(entries))

    for first, last, parts in _caption_pages(entries, group_size, per_line, max_lines):
        yield _CaptionPassage(time(first), time(last), parts)


def caption_readability(cue, style, duration):
    """Devuelve avisos orientativos sobre el texto que muestra el estilo elegido."""
    if cue.start >= duration:
        return ("Empieza fuera del video.",)
    speed = longest = line_count = 0
    for passage in _caption_passages(cue, style):
        visible = min(passage.end, duration) - passage.start
        if visible <= 0:
            continue
        text = "".join(label for label, _ in passage.parts)
        lines = tuple(" ".join(line.split()) for line in text.splitlines())
        speed = max(speed, len(" ".join(text.split())) / visible)
        longest = max(longest, max(map(len, lines), default=0))
        line_count = max(line_count, len(lines))
    issues = []
    if speed > READABLE_CHARACTERS_PER_SECOND + 1e-8:
        measured = f"{speed:.1f}".replace(".", ",")
        issues.append(f"Poco tiempo de lectura ({measured} caracteres por segundo).")
    if longest > READABLE_CHARACTERS_PER_LINE:
        issues.append(f"Línea escrita larga ({longest} caracteres).")
    if line_count > READABLE_LINES:
        issues.append(f"Muchas líneas escritas ({line_count}).")
    if round(cue.end, 3) > round(duration, 3):
        issues.append("Termina fuera del video.")
    return tuple(issues)


@dataclass(frozen=True)
class _CaptionFade:
    start: int
    duration: int
    fade_in: int
    fade_out: int

    def alpha(self, offset):
        if self.fade_in and offset < self.fade_in:
            return round(255 * (self.fade_in - offset) / self.fade_in)
        if self.fade_out and offset > self.duration - self.fade_out:
            return round(255 * (offset - self.duration + self.fade_out) / self.fade_out)
        return 0

    def tag(self, first, last):
        start = round(first * 100) * 10 - self.start
        end = round(last * 100) * 10 - self.start
        span = end - start
        rise_end = max(0, min(span, self.fade_in - start))
        fall_start = max(0, min(span, self.duration - self.fade_out - start))
        initial, middle, final = self.alpha(start), self.alpha(start + rise_end), self.alpha(end)
        # Cada evento ASS conserva la fase del grupo aunque cambie la palabra resaltada.
        if initial or middle or final:
            return rf"{{\fade({initial},{middle},{final},0,{rise_end},{fall_start},{span})}}"
        return ""


def _caption_fade(passage, style):
    if not isinstance(style, CaptionStyle) or not (style.fade_in_ms or style.fade_out_ms):
        return None
    start = round(passage.start * 100) * 10
    duration = round(passage.end * 100) * 10 - start
    fade_in, fade_out = style.fade_in_ms, style.fade_out_ms
    # Reserva un fotograma completo incluso a la frecuencia de salida más baja (24 FPS).
    available = max(0, duration - CAPTION_ANIMATION_HOLD_MS)
    if fade_in + fade_out > available:
        fade_in = round(available * fade_in / (fade_in + fade_out))
        fade_out = available - fade_in
    return _CaptionFade(start, duration, fade_in, fade_out) if fade_in or fade_out else None


@dataclass(frozen=True)
class _CaptionScale:
    start: int
    points: tuple[tuple[int, float], ...]

    def tag(self, first, last):
        offset = round(first * 100) * 10 - self.start
        end = round(last * 100) * 10 - self.start
        tags = []
        # Un cambio de palabra puede partir la curva en dos eventos ASS.
        for (before, scale_before), (after, scale_after) in zip(self.points, self.points[1:]):
            first_step, last_step = max(offset, before), min(end, after)
            if last_step <= first_step:
                continue
            slope = (scale_after - scale_before) / (after - before)
            if not tags:
                initial = scale_before + slope * (first_step - before)
                tags.append(rf"\fscx{initial:.4f}\fscy{initial:.4f}")
            final = scale_before + slope * (last_step - before)
            tags.append(rf"\t({first_step - offset},{last_step - offset},\fscx{final:.4f}\fscy{final:.4f})")
        return "{" + "".join(tags) + "}" if tags else ""


def _caption_scale(passage, style):
    if not isinstance(style, CaptionStyle):
        return None
    zoom = style.zoom_in_ms if style.zoom_start < 100 else 0
    bounce = style.bounce_in_ms if style.bounce_peak > 100 else 0
    if not (zoom or bounce):
        return None
    start = round(passage.start * 100) * 10
    length = round(passage.end * 100) * 10 - start
    available = max(0, length - CAPTION_ANIMATION_HOLD_MS)
    if zoom + bounce > available:
        zoom = round(available * zoom / (zoom + bounce))
        bounce = available - zoom
    points = [(0, style.zoom_start if zoom else 100)]
    if zoom:
        points.append((zoom, 100))
    if bounce >= 3:
        peak = max(1, min(bounce - 2, round(bounce * 0.35)))
        dip = max(peak + 1, min(bounce - 1, round(bounce * 0.70)))
        points.extend(((zoom + peak, style.bounce_peak),
                       (zoom + dip, 100 - (style.bounce_peak - 100) / 4), (zoom + bounce, 100)))
    return _CaptionScale(start, tuple(points)) if len(points) > 1 else None


@dataclass(frozen=True)
class _CaptionSlide:
    start: int
    duration: int

    def tag(self, first, last, x, y, distance):
        offset = round(first * 100) * 10 - self.start
        if offset >= self.duration or not distance:
            return rf"{{\pos({x:g},{y})}}"
        end = min(self.duration, round(last * 100) * 10 - self.start)
        # El evento de la siguiente palabra empieza en la posición ya alcanzada por el grupo.
        initial = y + distance * (1 - offset / self.duration)
        final = y + distance * (1 - end / self.duration)
        return rf"{{\move({x:g},{initial:.4f},{x:g},{final:.4f},0,{end - offset})}}"


def _caption_slide(passage, style):
    if not isinstance(style, CaptionStyle) or not style.has_slide:
        return None
    start = round(passage.start * 100) * 10
    length = round(passage.end * 100) * 10 - start
    duration = min(style.slide_in_ms, max(0, length - CAPTION_ANIMATION_HOLD_MS))
    return _CaptionSlide(start, duration) if duration else None


def _caption_clusters(label):
    # Keep accents and joined emoji in the same step as their base character.
    cluster = ""
    for char in label:
        if cluster and not (unicodedata.category(char).startswith("M") or char == "\u200d"
                            or cluster.endswith("\u200d") or "\U0001f3fb" <= char <= "\U0001f3ff"):
            yield cluster
            cluster = ""
        cluster += char
    if cluster:
        yield cluster


def _caption_alphas(style):
    text = round(255 * (100 - style.text_opacity) / 100)
    back = (round(255 * (100 - style.background_opacity) / 100) if style.background_opacity
            else 255 - round(127 * style.text_opacity / 100))
    return text, back


@dataclass(frozen=True)
class _CaptionWriting:
    parts: tuple[tuple[tuple[int, str], ...], ...]
    restore: str

    def labels(self, first):
        start = round(first * 100) * 10
        for part in self.parts:
            chunks = []
            for onset, literal in part:
                delay = onset - start
                if delay > 0:
                    literal = rf"{{\alpha&HFF&\t({delay - 1},{delay},{self.restore})}}{literal}{{{self.restore}}}"
                chunks.append(literal)
            yield "".join(chunks)


def _caption_writing(passage, style):
    if not isinstance(style, CaptionStyle) or not style.type_on_ms or not style.text_opacity:
        return None
    start = round(passage.start * 100) * 10
    duration = min(style.type_on_ms, round(passage.end * 100) * 10 - start - CAPTION_ANIMATION_HOLD_MS)
    if duration <= 0:
        return None
    clusters = tuple(tuple(_caption_clusters(label)) for label, _ in passage.parts)
    steps = sum(not cluster.isspace() for part in clusters for cluster in part) - 1
    if steps <= 0:
        return None
    index = 0
    parts = []
    for part in clusters:
        timed = []
        for cluster in part:
            onset = start if cluster.isspace() else start + round(index * duration / steps)
            timed.append((onset, ass_text(cluster)))
            index += not cluster.isspace()
        parts.append(tuple(timed))
    text, back = _caption_alphas(style)
    restore = "".join(rf"\{channel}a&H{alpha:02X}&" for channel, alpha in enumerate((text, text, text, back), 1))
    return _CaptionWriting(tuple(parts), restore)


def _progressive_caption(passage, literals, normal, highlight):
    origin = round(passage.start * 100)
    labels = []
    for (_, word), literal in zip(passage.parts, literals):
        if word is not None:
            onset = round(word.start * 100)
            duration = round(word.end * 100) - onset
            fixed = _bgr(word.color) if word.color else None
            timing = rf"\kt{onset - origin}\kf{duration}" if duration else rf"\kt{onset - origin}\k0"
            literal = rf"{{{timing}\1c&H{fixed or highlight}&\2c&H{fixed or normal}&}}" + literal
        labels.append(literal)
    return "".join(labels)


def _caption_labels(passage, literals, normal, highlight, active=None):
    for index, ((_, word), literal) in enumerate(zip(passage.parts, literals)):
        if word is not None and (word.color or index == active):
            color = _bgr(word.color) if word.color else highlight
            literal = rf"{{\c&H{color}&}}{literal}{{\c&H{normal}&}}"
        yield literal


def _events(cue, style):
    normal, highlight = "FFFFFF", "87B4FF"
    wrap = ""
    if isinstance(style, CaptionStyle):
        wrap = r"{\q2}" if style.max_lines else ""
        normal, highlight = _bgr(style.color), _bgr(style.highlight)
        if style.base == "Por palabra" and cue.words:
            wrap = ""
    for passage in _caption_passages(cue, style):
        fade = _caption_fade(passage, style)
        scale = _caption_scale(passage, style)
        slide = _caption_slide(passage, style)
        writing = _caption_writing(passage, style)
        literals = tuple(ass_text(label) for label, _ in passage.parts)

        def labels(first, active=None):
            timed = writing.labels(first) if writing else literals
            return wrap + "".join(_caption_labels(passage, timed, normal, highlight, active))

        if passage.highlight and isinstance(style, CaptionStyle) and style.progressive_highlight:
            timed = writing.labels(passage.start) if writing else literals
            text = wrap + _progressive_caption(passage, timed, normal, highlight)
            yield passage.start, passage.end, text, fade, scale, slide
            continue
        if not passage.highlight:
            yield passage.start, passage.end, labels(passage.start), fade, scale, slide
            continue
        previous = passage.start
        for index, (_, word) in enumerate(passage.parts):
            if word is None:
                continue
            if word.start > previous:
                yield previous, word.start, labels(previous), fade, scale, slide
            yield word.start, word.end, labels(word.start, index), fade, scale, slide
            previous = word.end


def caption_intervals(cues, style, *, visible_only=False):
    for cue in cues:
        for first, last, _, fade, _, _ in _events(cue, style):
            start, end = round(first * 100) / 100, round(last * 100) / 100
            if visible_only and fade is not None and fade.fade_in:
                start = max(start, (fade.start + 1) / 1000)
            if start < end:
                yield start, end


def caption_margin(height, caption_height):
    return height // 12 if caption_height == 0 else round(height * caption_height / 100)


def _caption_margins(width, style):
    margin = width // 16
    if not style.horizontal_position:
        return margin, margin
    anchor = round(width * style.horizontal_position / 100)
    # Reserva ancho para el salto de línea incluso con el anclaje cerca del borde.
    minimum = max(1, width // 10)
    if style.alignment == "left":
        return max(margin, min(width - margin - minimum, anchor)), margin
    if style.alignment == "right":
        return margin, max(margin, min(width - margin - minimum, width - anchor))
    shift = 2 * anchor - width
    shift = max(-width + 2 * margin + minimum, min(width - 2 * margin - minimum, shift))
    return margin + max(0, shift), margin + max(0, -shift)


def _caption_ass_style(style, width, height, margin):
    size = max(12, round(min(width, height) * style.size / 100))
    left, right = _caption_margins(width, style)
    alpha, back_alpha = _caption_alphas(style)
    spacing = size * style.character_spacing / 100
    if style.background_opacity:
        border_style, shadow = 4, max(2, round(size * 0.16))
        back = f"{back_alpha:02X}{_bgr(style.background_color)}"
    else:
        border_style, shadow = 1, style.shadow
        back = f"{back_alpha:02X}13191D"
    return (f"Style: Captions,{style.font},{size},&H{alpha:02X}{_bgr(style.color)},&H{alpha:02X}FFFFFF,"
            f"&H{alpha:02X}{_bgr(style.border)},&H{back},-1,0,0,0,100,100,{spacing:g},0,{border_style},"
            f"{style.outline},{shadow},{CAPTION_ALIGNMENTS[style.alignment]},{left},{right},{margin},1\n")


def write_ass(path, cues, width, height, style, *, titles=(), caption_height=0, full_rgb=False):
    content = _ass_content(cues, width, height, style, titles=titles, caption_height=caption_height, full_rgb=full_rgb)
    Path(path).write_text(content, encoding="utf-8")


def _ass_content(cues, width, height, style, *, titles=(), caption_height=0, full_rgb=False):
    from .titles import DEFAULT_TITLE_DESIGN, TITLE_DESIGNS

    custom = isinstance(style, CaptionStyle)
    size, color, outline, shadow = STYLES[style.base if custom else style]
    font_size = max(12, round(min(width, height) * size))
    margin = caption_margin(height, caption_height)
    if custom and style.has_slide:
        left, right = _caption_margins(width, style)
        x = {"left": left, "center": (left + width - right) / 2, "right": width - right}[style.alignment]
        slide_geometry = x, height - margin, round(height * style.slide_offset / 100)
    title_styles = {DEFAULT_TITLE_DESIGN: "Default"}
    extra_styles = []
    if custom:
        extra_styles.append(_caption_ass_style(style, width, height, margin))
    for name in dict.fromkeys(title.design for title in titles if title.design != DEFAULT_TITLE_DESIGN):
        design = TITLE_DESIGNS[name]
        style_name = f"Title{len(title_styles)}"
        title_styles[name] = style_name
        extra_styles.append(f"Style: {style_name},{design.font},{font_size},&H00FFFFFF,&H00FFFFFF,"
                            f"&H{design.outline},&H{design.outline},-1,{-int(design.italic)},0,0,"
                            f"100,100,0,0,{design.border_style},1,0,5,0,0,0,1\n")
    color_matrix = "YCbCr Matrix: None\n" if full_rgb else ""
    header = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"{color_matrix}"
        f"PlayResX: {width}\nPlayResY: {height}\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Arial,{font_size},{color},&H00FFFFFF,&H0013191D,&H8013191D,"
        f"-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,{width//16},{width//16},{margin},1\n"
        f"{''.join(extra_styles)}\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for cue in cues:
        for first, last, text, fade, scale, slide in _events(cue, style):
            start = format_time(first, precision=2)
            end = format_time(last, precision=2)
            if start != end:
                name = "Captions" if custom else "Default"
                animation = fade.tag(first, last) if fade is not None else ""
                if scale is not None:
                    animation += scale.tag(first, last)
                if slide is not None:
                    animation += slide.tag(first, last, *slide_geometry)
                events.append(f"Dialogue: 0,{start},{end},{name},,0,0,0,,{animation}{text}\n")
    for layer, title in enumerate(titles, 1):
        start = format_time(title.start, precision=2)
        end = format_time(title.end, precision=2)
        if start != end:
            x, y = round(width * title.x / 100), round(height * title.y / 100)
            size = max(12, round(min(width, height) * title.size / 100))
            color = f"{title.color[5:7]}{title.color[3:5]}{title.color[1:3]}"
            design = TITLE_DESIGNS[title.design]
            border = max(1, round(size * design.border_ratio)) if design.border_ratio else 0
            overrides = rf"{{\an5\pos({x},{y})\fs{size}\c&H{color}&\bord{border}\shad{design.shadow}\b1}}"
            events.append(f"Dialogue: {layer},{start},{end},{title_styles[title.design]},,0,0,0,,"
                          f"{overrides}{ass_text(title.text)}\n")
    return header + "".join(events)


def _subtitle_blocks(cues, *, vtt):
    separator = "." if vtt else ","
    blocks = ["WEBVTT\n\n"] if vtt else []
    for index, cue in enumerate(cues, 1):
        start, end = (format_time(value, separator) for value in (cue.start, cue.end))
        if start == end:
            raise ValueError(f"La fila {index} queda sin duración al redondear a milisegundos.")
        number = "" if vtt else f"{index}\n"
        # Una línea vacía termina el bloque en ambos formatos.
        text = html.escape("\n".join(line for line in cue.text.splitlines() if line.strip()), quote=False)
        blocks.append(f"{number}{start} --> {end}\n{text}\n\n")
    return "".join(blocks)


def save_cues(path, cues, width, height, style, *, caption_height=0, sources=(), overwrite=False):
    """Publica un archivo de subtítulos completo desde un temporal en el mismo volumen."""
    target = Path(path).resolve()
    extension = target.suffix.lower()
    if extension not in {".ass", ".srt", ".vtt"}:
        raise ValueError("Elige una extensión SRT, VTT o ASS.")
    sources = tuple(sources)
    protect_sources(target, sources)
    if target.exists() and not overwrite:
        raise FileExistsError(f"El archivo {target.name} ya existe.")

    cues = tuple(cues)
    if not cues:
        raise ValueError("No hay subtítulos para guardar.")
    if extension == ".ass":
        content = _ass_content(cues, width, height, style, caption_height=caption_height)
        if "\nDialogue: " not in content:
            raise ValueError("Los subtítulos ASS quedan sin duración al redondear a centésimas de segundo.")
    else:
        content = _subtitle_blocks(cues, vtt=extension == ".vtt")

    with TemporaryDirectory(prefix="mvs-subtitulos-", dir=target.parent) as directory:
        output = Path(directory) / f"subtitulos{extension}"
        output.write_text(content, encoding="utf-8", newline="\n")
        if output.read_bytes() != content.encode("utf-8"):
            raise MediaError("No se pudo verificar el archivo de subtítulos temporal.")
        protect_sources(target, sources)
        publish_output(output, target, overwrite)
    return target
