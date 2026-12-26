import json
import unittest
import wave
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from mi_video_studio.media import Cancelled, MediaError, Tools, capture
from mi_video_studio.png_sequence import AUDIO_NAME, PATTERN, default_rate, export_png_sequence


class PngSequenceTests(unittest.TestCase):
    def setUp(self):
        self.tools = Tools.detect()
        if self.tools is None:
            self.skipTest("FFmpeg y FFprobe no disponibles")
        folder = TemporaryDirectory(prefix="mvs-png-prueba-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        raw = self.root / "mascara.rgba"
        row = bytes((255, 0, 0, 0)) * 16 + bytes((0, 255, 0, 126)) * 16 + bytes((0, 0, 255, 255)) * 16
        raw.write_bytes(row * 32 * 20)
        self.source = self.root / "recorte.webm"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "rawvideo", "-pixel_format", "rgba",
                 "-video_size", "48x32", "-framerate", "25", "-i", raw, "-f", "lavfi", "-i",
                 "sine=frequency=440:duration=0.8", "-map", "0:v:0", "-map", "1:a:0",
                 "-c:v", "libvpx-vp9", "-lossless", "1", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
                 "-threads", "1", "-c:a", "libopus", self.source])
        self.media = self.tools.probe(self.source)

    def test_numbered_rgba_frames_requested_rate_and_separate_audio(self):
        original = self.source.read_bytes()
        self.assertEqual(default_rate(self.media), Fraction(25))
        result = export_png_sequence(self.tools, self.media, self.root, "Recorte 100 %", Fraction(30), True,
                                     Event(), lambda _: None)
        manifest = json.loads((result.directory / "secuencia.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["fps"], {"numerador": 30, "denominador": 1})
        self.assertEqual(result.frames, 24)
        self.assertEqual(manifest["fotogramas"], result.frames)
        self.assertEqual(manifest["audio"], AUDIO_NAME)
        self.assertEqual({path.name for path in result.directory.iterdir()},
                         {AUDIO_NAME, "secuencia.json", *(PATTERN % i for i in range(1, 25))})
        for index in (1, result.frames):
            pixels = capture([self.tools.ffmpeg, "-v", "error", "-i", result.directory / (PATTERN % index),
                              "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-threads", "1", "-"],
                             binary=True)
            y = 16 * 48
            self.assertLess(pixels[(y + 8) * 4 + 3], 12)
            self.assertTrue(115 < pixels[(y + 24) * 4 + 3] < 140)
            self.assertGreater(pixels[(y + 40) * 4 + 3], 240)
        with wave.open(str(result.directory / AUDIO_NAME), "rb") as sound:
            self.assertAlmostEqual(sound.getnframes() / sound.getframerate(), 0.8, places=3)
            self.assertTrue(any(sound.readframes(sound.getnframes())))
        self.assertEqual(self.source.read_bytes(), original)

    def test_cancel_and_existing_destinations_keep_originals_and_remove_staging(self):
        original = self.source.read_bytes()
        existing = self.root / "Ocupada"
        existing.mkdir()
        guard = existing / "conservar.txt"
        guard.write_text("conservar", encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "Ya existe"):
            export_png_sequence(self.tools, self.media, self.root, existing.name, Fraction(25), True,
                                Event(), lambda _: None)
        cancel = Event()

        def progress(value):
            if value >= 90:
                cancel.set()

        with self.assertRaises(Cancelled):
            export_png_sequence(self.tools, self.media, self.root, "Cancelada", Fraction(25), False,
                                cancel, progress)
        self.assertFalse((self.root / "Cancelada").exists())
        self.assertEqual(tuple(self.root.glob(".mvs-png-*")), ())
        self.assertEqual(guard.read_text(encoding="utf-8"), "conservar")
        self.assertEqual(self.source.read_bytes(), original)

    def test_audio_is_optional_and_a_video_without_alpha_is_rejected(self):
        quiet = export_png_sequence(self.tools, self.media, self.root, "Sin audio", Fraction(25), False,
                                    Event(), lambda _: None)
        self.assertIsNone(quiet.audio)
        self.assertFalse((quiet.directory / AUDIO_NAME).exists())
        with self.assertRaisesRegex(MediaError, "transparencia"):
            export_png_sequence(self.tools, replace(self.media, alpha=False), self.root, "Opaco",
                                Fraction(25), False, Event(), lambda _: None)
        self.assertFalse((self.root / "Opaco").exists())
