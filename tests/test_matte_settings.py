import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from mi_video_studio import ai_runtime
from mi_video_studio.matte_settings import DEFAULT_MATTE_SETTINGS, MatteSettings
from mi_video_studio.media import Media, MediaError


class MatteSettingsTests(unittest.TestCase):
    def test_rejects_invalid_adjustments(self):
        for edge, stabilization in ((-1, 13), (101, 13), (False, 13), (4, 81), (4, 1.5)):
            with self.subTest(edge=edge, stabilization=stabilization), self.assertRaises(MediaError):
                MatteSettings(edge, stabilization)

    def test_short_trial_stays_out_of_the_full_cache_and_defaults_reuse_previous_key(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root / "original.mp4"
            source.write_bytes(b"video de prueba")
            fixture = Media(source, 8, 160, 90, 30, True)
            cache = root / "cache"
            requests = []

            def run(request, cancel, progress):
                requests.append(request)
                Path(request["output"]).write_text(str(request["duration"]), encoding="utf-8")

            def probe(path, cancel):
                return Media(path, float(path.read_text(encoding="utf-8")), 160, 90, 24, True, alpha=True)

            def process(settings=DEFAULT_MATTE_SETTINGS):
                return ai_runtime.remove_background(tools, fixture, mode, Event(), lambda _: None, settings=settings)

            tools = SimpleNamespace(ffmpeg="fixture", probe=probe)
            mode = next(iter(ai_runtime.MODES))
            edge, fps, quality = ai_runtime.MODES[mode]
            key = f"matte-v3:{ai_runtime.HUMAN.revision}:{edge}:{fps}:{quality}:audio:0".encode("ascii")
            previous = cache / f"{hashlib.sha256(key + source.read_bytes()).hexdigest()}.webm"
            cache.mkdir()
            previous.write_text("8", encoding="utf-8")
            with (patch.object(ai_runtime, "check_model", return_value=root),
                  patch.object(ai_runtime, "background_cache", return_value=cache),
                  patch.object(ai_runtime, "_run", side_effect=run)):
                self.assertEqual(process().path, previous)
                self.assertEqual(requests, [])
                tuned = MatteSettings(30, 45)
                sample = ai_runtime.preview_background(tools, fixture, mode, tuned, 2.5,
                                                       root / "muestra.webm", Event(), lambda _: None)
                self.assertEqual(sample.duration, 3)
                self.assertEqual(requests[0]["sample_start"], 2.5)
                self.assertEqual(requests[0]["mask"], {"edge_smoothing": 30, "stabilization": 45})
                self.assertEqual(list(cache.iterdir()), [previous])
                changed = process(tuned)
                self.assertEqual(changed.duration, 8)
                self.assertNotEqual(changed.path, previous)
                self.assertNotIn("sample_start", requests[1])
                self.assertEqual(process(tuned).path, changed.path)
                self.assertEqual(len(requests), 2)
            self.assertEqual(source.read_bytes(), b"video de prueba")
