import json
import math
import struct
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.audio_analysis import (Loudness, analyze_wav, measure_loudness, noise_filter)
from mi_video_studio.audio_export import export_wav
from mi_video_studio.audio_tracks import AudioClip
from mi_video_studio.media import MediaError, Tools, capture
from mi_video_studio.projects import Project, load_project, save_project
from mi_video_studio.render import Edit, export_mp4, normalization_gain


def pcm_metric(tools, path, start=0.2, duration=1.0, *, channel=1):
    raw = capture([tools.ffmpeg, "-v", "error", "-ss", str(start), "-i", path, "-t", str(duration),
                   "-ac", "1", "-ar", "48000", "-f", "s16le", "-"], binary=True)
    values = [value for value, in struct.iter_unpack("<h", raw)]
    rms = math.sqrt(sum(value * value for value in values) / max(1, len(values)))
    edge = math.sqrt(sum((a - b) ** 2 for a, b in zip(values, values[1:])) / max(1, len(values) - 1))
    return rms, edge


class AudioProcessingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-proceso-audio-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        tools = cls.tools
        cls.base = cls.root / "base.mp4"
        cls.tone = cls.root / "tono.wav"
        cls.noisy = cls.root / "ruido.wav"
        cls.silence = cls.root / "silencio.wav"
        cls.hot = cls.root / "caliente.wav"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.base])
        for frequency, target, extra in ((440, cls.tone, ""),):
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     f"sine=frequency={frequency}:sample_rate=48000:duration=2",
                     "-af", f"{extra}aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s16le", target])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000:duration=2",
                 "-f", "lavfi", "-i", "anoisesrc=color=white:amplitude=0.1:sample_rate=48000:duration=2",
                 "-filter_complex", "[0:a][1:a]amix=inputs=2:normalize=0,aformat=channel_layouts=stereo[a]",
                 "-map", "[a]", "-c:a", "pcm_s16le", cls.noisy])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "anullsrc=channel_layout=stereo:sample_rate=48000:d=2", "-c:a", "pcm_s16le", cls.silence])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000:duration=2",
                 "-af", "volume=20,aresample=48000,aformat=channel_layouts=stereo",
                 "-c:a", "pcm_s16le", cls.hot])

    def test_levels_loudness_and_filters_handle_signal_saturation_and_silence(self):
        tone = analyze_wav(self.tools, self.tone, Event())
        self.assertIsNotNone(tone.peak_db)
        self.assertIsNotNone(tone.lufs)
        self.assertFalse(tone.saturated)
        self.assertGreater(tone.peak, 0.05)
        silence = analyze_wav(self.tools, self.silence, Event())
        self.assertIsNone(silence.peak_db)
        self.assertIsNone(silence.rms_db)
        self.assertIsNone(silence.lufs)
        self.assertFalse(silence.saturated)
        for value in (silence.peak, silence.peak_db, silence.rms_db, silence.lufs):
            if value is not None:
                self.assertTrue(math.isfinite(value))
        hot = analyze_wav(self.tools, self.hot, Event())
        self.assertTrue(hot.saturated)
        self.assertGreater(hot.clipped, 0)
        self.assertGreaterEqual(hot.peak_db, -0.1)
        self.assertEqual(Loudness().gain_db(), 0.0)
        self.assertEqual(Loudness(-70.0, -70.0).gain_db(), 0.0)
        self.assertAlmostEqual(Loudness(-20.0, -10.0).gain_db(), 4.0, places=3)
        self.assertAlmostEqual(Loudness(-20.0, -0.5).gain_db(), -1.0, places=3)
        self.assertEqual(noise_filter(self.tools, 0), "")
        self.assertIn("afftdn=", noise_filter(self.tools, 50))
        with patch("mi_video_studio.audio_analysis.filter_available", return_value=False):
            self.assertEqual(noise_filter(self.tools, 50), "")
        with self.assertRaises(MediaError):
            noise_filter(self.tools, 101)

    def test_normalization_uses_measured_two_pass_gain_in_wav_and_mp4_and_keeps_silence(self):
        base, tone = self.tools.probe(self.base), self.tools.probe(self.tone)
        plain = Edit(base, 0, 2, edge=0, fps=30, sound=AudioClip(tone, 0, 2, volume=20))
        normalized = replace(plain, normalize_audio=True)
        with TemporaryDirectory(prefix="mvs-normalizar-prueba-") as directory:
            root = Path(directory)
            plain_wav, normalized_wav = root / "normal.wav", root / "normalizado.wav"
            export_wav(self.tools, plain, "mix", plain_wav, Event(), lambda _: None)
            export_wav(self.tools, normalized, "mix", normalized_wav, Event(), lambda _: None)
            before = measure_loudness(self.tools, plain_wav, Event()).integrated
            after = measure_loudness(self.tools, normalized_wav, Event()).integrated
            self.assertIsNotNone(before)
            self.assertGreater(before, -60)
            self.assertAlmostEqual(after, -16.0, delta=1.0)
            self.assertGreater(after - before, 5)
            self.assertAlmostEqual(normalization_gain(self.tools, normalized, Event()),
                                   after - before, delta=0.5)
            movie = root / "normalizado.mp4"
            export_mp4(self.tools, normalized, movie, Event(), lambda _: None)
            result = self.tools.probe(movie)
            self.assertTrue(result.has_audio)
            self.assertAlmostEqual(result.duration, 2.0, delta=0.08)
            self.assertAlmostEqual(measure_loudness(self.tools, movie, Event()).integrated, after, delta=1.0)

            silent_media = self.tools.probe(self.silence)
            silent_edit = Edit(base, 0, 2, edge=0, fps=30, sound=AudioClip(silent_media, 0, 2),
                               normalize_audio=True)
            self.assertEqual(normalization_gain(self.tools, silent_edit, Event()), 0.0)
            silent_wav = root / "silencio.wav"
            export_wav(self.tools, silent_edit, "mix", silent_wav, Event(), lambda _: None)
            levels = analyze_wav(self.tools, silent_wav, Event())
            self.assertIsNone(levels.peak_db)
            self.assertIsNone(levels.lufs)
            self.assertEqual(levels.clipped, 0)

            fallback = root / "sin-normalizar.wav"
            with patch("mi_video_studio.render.filter_available", return_value=False):
                export_wav(self.tools, normalized, "mix", fallback, Event(), lambda _: None)
            self.assertEqual(fallback.read_bytes(), plain_wav.read_bytes())

    def test_noise_reduction_lowers_noise_in_wav_and_mp4_and_falls_back_without_filter(self):
        base, noisy = self.tools.probe(self.base), self.tools.probe(self.noisy)
        dry = Edit(base, 0, 2, edge=0, fps=30, sound=AudioClip(noisy, 0, 2))
        wet = replace(dry, noise_reduction=100)
        with TemporaryDirectory(prefix="mvs-ruido-prueba-") as directory:
            root = Path(directory)
            dry_wav, wet_wav = root / "seco.wav", root / "reducido.wav"
            export_wav(self.tools, dry, 0, dry_wav, Event(), lambda _: None)
            export_wav(self.tools, wet, 0, wet_wav, Event(), lambda _: None)
            dry_rms, dry_edge = pcm_metric(self.tools, dry_wav)
            wet_rms, wet_edge = pcm_metric(self.tools, wet_wav)
            self.assertGreater(dry_edge, 500)
            self.assertLess(wet_edge, dry_edge * 0.72)
            self.assertLess(wet_rms, dry_rms)
            self.assertAlmostEqual(self.tools.probe(wet_wav).duration, 2.0, delta=0.05)

            dry_mp4, wet_mp4 = root / "seco.mp4", root / "reducido.mp4"
            export_mp4(self.tools, dry, dry_mp4, Event(), lambda _: None)
            export_mp4(self.tools, wet, wet_mp4, Event(), lambda _: None)
            _, dry_movie_edge = pcm_metric(self.tools, dry_mp4)
            wet_movie_rms, wet_movie_edge = pcm_metric(self.tools, wet_mp4)
            self.assertLess(wet_movie_edge, dry_movie_edge * 0.85)
            self.assertGreater(wet_movie_rms, 100)
            self.assertAlmostEqual(self.tools.probe(wet_mp4).duration, 2.0, delta=0.08)

            fallback = root / "sin-filtro.wav"
            with patch("mi_video_studio.audio_analysis.filter_available", return_value=False):
                export_wav(self.tools, wet, 0, fallback, Event(), lambda _: None)
            self.assertEqual(fallback.read_bytes(), dry_wav.read_bytes())

    def test_audio_processing_settings_roundtrip_with_versions_31_and_32(self):
        base, tone = self.tools.probe(self.base), self.tools.probe(self.tone)
        plain = Edit(base, 0, 2, edge=0, fps=30, sound=AudioClip(tone, 0, 2))
        with TemporaryDirectory(prefix="mvs-audio-versiones-") as directory:
            root = Path(directory)
            manifest = root / "audio.mvs"
            normalized = replace(plain, normalize_audio=True)
            save_project(manifest, Project((base, tone), normalized))
            record = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(record["version"], 31)
            self.assertTrue(record["edit"]["normalize_audio"])
            self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, normalized)
            record["version"] = 30
            manifest.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(MediaError, "versión 31"):
                load_project(manifest, self.tools, Event(), lambda _: None)

            reduced = replace(plain, noise_reduction=60)
            save_project(manifest, Project((base, tone), reduced), overwrite=True)
            record = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(record["version"], 32)
            self.assertEqual(record["edit"]["noise_reduction"], 60)
            self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, reduced)
            record["version"] = 31
            manifest.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(MediaError, "versión 32"):
                load_project(manifest, self.tools, Event(), lambda _: None)

            both = replace(plain, normalize_audio=True, noise_reduction=40)
            save_project(manifest, Project((base, tone), both), overwrite=True)
            self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, both)
            save_project(manifest, Project((base, tone), plain), overwrite=True)
            self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["version"], 1)
            for broken in (replace(plain, noise_reduction=101), replace(plain, normalize_audio=1)):
                with self.subTest(broken=broken), self.assertRaisesRegex(MediaError, "normalización"):
                    broken.validate()


if __name__ == "__main__":
    unittest.main()
