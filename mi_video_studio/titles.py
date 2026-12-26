"""Textos sobre el lienzo, con posición y tamaño relativos a la salida."""

import math
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TitleDesign:
    font: str
    outline: str
    border_style: int = 1
    border_ratio: float = 1 / 14
    italic: bool = False
    shadow: int = 1


DEFAULT_TITLE_DESIGN = "Clásico"
TITLE_DESIGNS = {
    DEFAULT_TITLE_DESIGN: TitleDesign("Arial", "0013191D"),
    "Rótulo oscuro": TitleDesign("Arial", "3013191D", border_style=3, border_ratio=0.2, shadow=0),
    "Etiqueta turquesa": TitleDesign("Arial", "00756B05", border_style=3, border_ratio=0.22, shadow=0),
    "Contorno grueso": TitleDesign("Arial", "000A0A0A", border_ratio=0.17, shadow=2),
    "Editorial": TitleDesign("Georgia", "0013191D", border_ratio=0.04, italic=True, shadow=2),
    "Minimalista": TitleDesign("Segoe UI", "0013191D", border_ratio=0, shadow=0),
}


@dataclass(frozen=True)
class Title:
    text: str
    start: float
    end: float
    x: int = 50
    y: int = 23
    size: int = 9
    color: str = "#FFFFFF"
    design: str = DEFAULT_TITLE_DESIGN
    group_id: int = 0

    def __post_init__(self):
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("Ingresa un texto para el título.")
        if not (math.isfinite(self.start) and math.isfinite(self.end) and 0 <= self.start < self.end):
            raise ValueError("El fin del título debe ser posterior a su inicio.")
        if not all(type(value) is int and 0 <= value <= 100 for value in (self.x, self.y)):
            raise ValueError("La posición del título debe estar entre 0 y 100 %.")
        if type(self.size) is not int or not 2 <= self.size <= 30:
            raise ValueError("El tamaño del título debe estar entre 2 y 30 %.")
        if not isinstance(self.color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", self.color):
            raise ValueError("Usa un color hexadecimal #RRGGBB.")
        if not isinstance(self.design, str) or self.design not in TITLE_DESIGNS:
            raise ValueError("Selecciona un diseño de texto compatible.")
