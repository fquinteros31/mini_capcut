"""Ejecuta la suite de pruebas y resume fallos, omisiones y requisitos."""

import os
import sys
import unittest
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
TESTS = PROJECT / "tests"


def prepare_offscreen():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_SCALE_FACTOR", "1.25")
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"))
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    for name in ("segoeui.ttf", "segoeuib.ttf", "consola.ttf"):
        path = Path(os.environ["QT_QPA_FONTDIR"]) / name
        if QFontDatabase.addApplicationFont(str(path)) < 0:
            raise RuntimeError(f"No se pudo cargar la fuente de Windows {path}")
    return app


def skip_category(reason):
    text = reason.casefold()
    if "quick sync" in text or "hardware" in text:
        return "hardware"
    if "ffmpeg" in text or "libass" in text or "windows" in text:
        return "entorno"
    if "mvs_test_ui" in text or "mvs_test_ai" in text or "opcional" in text:
        return "opcionales"
    return "otras"


def print_summary(result):
    categories = defaultdict(list)
    for test, reason in result.skipped:
        categories[skip_category(reason)].append((test, reason))
    labels = (
        ("hardware", "Requieren hardware"),
        ("entorno", "Requieren entorno o capacidades de FFmpeg/Windows"),
        ("opcionales", "Opcionales desactivadas"),
        ("otras", "Otras omisiones"),
    )
    print("\nResumen de pruebas")
    print(f"  Ejecutadas: {result.testsRun}")
    print(f"  Fallos: {len(result.failures)}")
    print(f"  Errores: {len(result.errors)}")
    print(f"  Omitidas: {len(result.skipped)}")
    for key, label in labels:
        entries = categories[key]
        print(f"    {label}: {len(entries)}")
        if key in ("hardware", "entorno"):
            for test, reason in entries:
                print(f"      - {test.id()}: {reason}")
        elif entries:
            reasons = defaultdict(int)
            for _, reason in entries:
                reasons[reason] += 1
            for reason, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0])):
                print(f"      - {count} × {reason}")
    if result.expectedFailures:
        print(f"  Fallos esperados: {len(result.expectedFailures)}")
    if result.unexpectedSuccesses:
        print(f"  Éxitos inesperados: {len(result.unexpectedSuccesses)}")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--offscreen", action="store_true", help="Prepara Qt sin pantalla y fuentes de Windows")
    parser.add_argument("--pattern", default="test_*.py", help="Patrón de archivos de prueba")
    args = parser.parse_args()
    if str(PROJECT) not in sys.path:
        sys.path.insert(0, str(PROJECT))
    if str(TESTS) not in sys.path:
        sys.path.insert(0, str(TESTS))
    app = prepare_offscreen() if args.offscreen else None
    loader = unittest.TestLoader()
    suite = loader.discover(str(TESTS), pattern=args.pattern, top_level_dir=str(TESTS))
    if not suite.countTestCases():
        raise RuntimeError("No se encontraron pruebas.")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print_summary(result)
    if app is not None:
        app.processEvents()
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
