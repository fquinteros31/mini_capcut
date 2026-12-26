"""Reglas locales y sugerencias explícitas para los subtítulos."""

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from itertools import groupby

from .subtitles import revise_cue

WORD = re.compile(r"(?<!\w)[^\W_][\w\u0300-\u036f]*(?:[-'’][^\W_][\w\u0300-\u036f]*)*(?!\w)")


def _key(value):
    # La tilde de una vocal no distingue marcas; la ñ sigue siendo una letra distinta de la n.
    plain = unicodedata.normalize("NFD", value.casefold().replace("’", "'"))
    return unicodedata.normalize("NFC", plain.replace("\u0301", ""))


@dataclass(frozen=True)
class Rule:
    heard: str
    desired: str

    def __post_init__(self):
        if not all(isinstance(value, str) and WORD.fullmatch(value) for value in (self.heard, self.desired)):
            raise ValueError("Escribe una palabra en cada columna. Se admiten guiones y apóstrofos interiores.")


def validate_rules(rules):
    keys = [_key(rule.heard) for rule in rules]
    if len(set(keys)) != len(keys):
        raise ValueError("Hay dos reglas para la misma palabra oída.")


def read_profiles(raw):
    if not raw:
        return {}, None
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
            raise ValueError
        profiles = {}
        for name, entries in data["profiles"].items():
            if not name.strip() or name != name.strip() or len(name.splitlines()) != 1 or not isinstance(entries, list):
                raise ValueError
            rules = tuple(Rule(**entry) for entry in entries)
            validate_rules(rules)
            profiles[name] = rules
        if len({name.casefold() for name in profiles}) != len(profiles):
            raise ValueError
        active = data["active"]
        if active is not None and active not in profiles:
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("El diccionario guardado tiene un formato inválido o una versión incompatible.") from error
    return profiles, active


def write_profiles(profiles, active):
    return json.dumps({"version": 1, "active": active, "profiles": {
        name: [asdict(rule) for rule in rules] for name, rules in profiles.items()
    }}, ensure_ascii=False)


@dataclass(frozen=True)
class Suggestion:
    row: int
    start: int
    end: int
    heard: str
    desired: str


def suggestions(cues, rules):
    lookup = {_key(rule.heard): rule.desired for rule in rules}
    found = []
    for row, cue in enumerate(cues):
        if cue is None:
            continue
        for match in WORD.finditer(cue.text):
            heard = match[0]
            desired = lookup.get(_key(heard))
            if desired is None or heard == desired:
                continue
            # Un reemplazo posicional solo es seguro si A02 puede asociar los intervalos existentes.
            start, end = match.span()
            proposed = cue.text[:start] + desired + cue.text[end:]
            _, loss = revise_cue(cue, cue.start, cue.end, proposed, word_order_confirmed=True)
            if not loss:
                found.append(Suggestion(row, start, end, heard, desired))
    return tuple(found)


def apply_suggestions(cues, selected):
    updated = list(cues)
    ordered = sorted(set(selected), key=lambda item: (item.row, item.start))
    for row, changes in groupby(ordered, key=lambda item: item.row):
        cue = updated[row]
        parts, end = [], 0
        for change in changes:
            if change.start < end or cue.text[change.start:change.end] != change.heard:
                raise ValueError("El texto cambió. Vuelve a buscar sugerencias.")
            parts.extend((cue.text[end:change.start], change.desired))
            end = change.end
        parts.append(cue.text[end:])
        revised, loss = revise_cue(cue, cue.start, cue.end, "".join(parts), word_order_confirmed=True)
        if loss:
            raise ValueError(loss)
        updated[row] = revised
    return tuple(updated)
