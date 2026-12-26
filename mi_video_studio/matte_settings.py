"""Opciones que afectan a la máscara de una persona."""

from dataclasses import dataclass

from .media import MediaError

MATTE_SAMPLE_SECONDS = 3
MAX_STABILIZATION = 80


@dataclass(frozen=True)
class MatteSettings:
    edge_smoothing: int = 0
    stabilization: int = 13

    def __post_init__(self):
        if type(self.edge_smoothing) is not int or not 0 <= self.edge_smoothing <= 100:
            raise MediaError("El suavizado de bordes debe estar entre 0 y 100 %.")
        if type(self.stabilization) is not int or not 0 <= self.stabilization <= MAX_STABILIZATION:
            raise MediaError(f"La estabilización temporal debe estar entre 0 y {MAX_STABILIZATION} %.")


DEFAULT_MATTE_SETTINGS = MatteSettings()
