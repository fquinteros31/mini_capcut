"""Plantillas de texto reutilizables entre montajes de distinta duración."""

import json
import math
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .media import MediaError, publish_output
from .titles import DEFAULT_TITLE_DESIGN, Title

PRESETS = {
    "Oferta de producto": (
        Title("Oferta especial", 0, 0.95, y=18, size=10),
        Title("$9.990", 0.12, 0.95, y=51, size=17, color="#FFD583"),
        Title("Compra ahora", 0.5, 1, y=79, size=8, color="#FFB487"),
    ),
    "Presentación de producto": (
        Title("Nombre del producto", 0, 0.45, y=24, size=10),
        Title("Beneficio principal", 0.37, 0.78, y=66, size=8, color="#FFD583"),
        Title("Conoce más", 0.74, 1, y=80, size=8, color="#FFB487"),
    ),
    "Antes y después": (
        Title("Antes", 0, 0.5, x=16, y=13, size=10),
        Title("Después", 0.5, 1, x=17, y=13, size=10, color="#FFD583"),
    ),
    "Nombre y cargo": (
        Title("Nombre de la persona", 0.06, 0.43, x=36, y=76, size=7, design="Rótulo oscuro"),
        Title("Cargo o especialidad", 0.08, 0.43, x=36, y=87, size=5, color="#B3FFF2", design="Rótulo oscuro"),
    ),
    "Anuncio breve": (
        Title("NUEVO", 0.02, 0.55, y=22, size=10, design="Etiqueta turquesa"),
        Title("Descúbrelo aquí", 0.54, 1, y=76, size=9, design="Contorno grueso"),
    ),
    "Portada editorial": (
        Title("Una historia que contar", 0, 0.48, y=41, size=9, design="Editorial"),
        Title("ESPECIAL", 0, 0.48, y=62, size=5, color="#FFD583", design="Minimalista"),
    ),
}


def scale_titles(titles, factor):
    if not math.isfinite(factor) or factor <= 0:
        raise MediaError("La plantilla necesita un montaje con duración positiva.")
    return tuple(replace(title, start=title.start * factor, end=title.end * factor) for title in titles)


def save_template(path, titles, duration, *, overwrite=False):
    target = Path(path).resolve()
    if target.suffix.lower() != ".mvst":
        raise MediaError("Usa la extensión .mvst para guardar la plantilla.")
    if not titles:
        raise MediaError("Añade al menos un texto para guardar la plantilla.")
    if target.exists() and not overwrite:
        raise MediaError("Ya existe una plantilla con ese nombre.")
    if not math.isfinite(duration) or duration <= 0:
        raise MediaError("La plantilla necesita un montaje con duración positiva.")
    relative = scale_titles(titles, 1 / duration)
    styled = any(title.design != DEFAULT_TITLE_DESIGN for title in relative)
    rows = [{key: value for key, value in asdict(title).items() if key != "group_id" and (key != "design" or styled)}
            for title in relative]
    data = {"format": "mi-video-studio-textos", "version": 2 if styled else 1, "titles": rows}
    with TemporaryDirectory(prefix="mvs-template-", dir=target.parent) as directory:
        staged = Path(directory) / "template.json"
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        publish_output(staged, target, overwrite)


def load_template(path, duration):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data["format"] != "mi-video-studio-textos" or type(data["version"]) is not int or data["version"] not in (1, 2):
            raise ValueError("Formato desconocido.")
        if not isinstance(data["titles"], list) or not data["titles"]:
            raise ValueError("La plantilla no contiene textos.")
        titles = tuple(Title(**(title | {"group_id": 0})) for title in data["titles"])
        return scale_titles(titles, duration)
    except (TypeError, KeyError, ValueError, OverflowError) as error:
        raise MediaError("El archivo no contiene una plantilla de textos compatible.") from error
