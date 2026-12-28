import hashlib
import json
import struct
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.batch import (BatchRequest, BatchState, export_batch, plan_batch, retry_failed)
from mi_video_studio.edit_settings import ExportProfile
from mi_video_studio.media import Tools, capture
from mi_video_studio.projects import Project, save_project
from mi_video_studio.render import Edit, H264Encoder


def pcm_frequency(tools, path, start=0.2, duration=0.2):
    raw = capture([tools.ffmpeg, "-v", "error", "-ss", str(start), "-i", path, "-t", str(duration),
                   "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True)
    values = [value for value, in struct.iter_unpack("<h", raw)]
    crossings = sum(1 for first, second in zip(values, values[1:]) if (first < 0) != (second < 0))
    return crossings / (2 * duration)


class BatchExportTests(unittest.TestCase):
    def setUp(self):
        self.tools = Tools.detect()
        if self.tools is None:
            self.skipTest("FFmpeg y FFprobe no disponibles")
        folder = TemporaryDirectory(prefix="mvs-lote-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.destination = self.root / "exportaciones"
        self.destination.mkdir()
        self.source = self.root / "original.mp4"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=frequency=330:duration=2", "-shortest",
                 "-c:v", "libx264", "-c:a", "aac", self.source])
        self.media = self.tools.probe(self.source)

    def _save(self, name, *, source=None, duration=1.2, **settings):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        media = self.media if source is None else source
        return save_project(path, Project((media,), Edit(media, 0, duration, edge=0, **settings)))

    def test_exports_in_order_with_saved_settings_and_isolates_missing_media(self):
        first = self._save("oferta.mvs")
        output_exists = self.destination / "OFERTA.MP4"
        original = self.source.read_bytes()
        output_exists.write_bytes(original)
        absent = replace(self.media, path=self.destination / "oferta (2).mp4")
        missing = self._save("perdido.mvs", source=absent)
        last = self._save("anuncios/oferta.mvs", aspect="9:16", fps=25)
        entries = plan_batch((first, missing, last, first), self.destination)
        self.assertEqual([entry.output.name for entry in entries],
                         ["oferta (2).mp4", "perdido.mp4", "oferta (3).mp4"])

        reports, progress = [], []
        inspected = []
        probe = Tools.probe

        def record_probe(tools, path, cancel=None):
            inspected.append(path)
            return probe(tools, path, cancel)

        with patch.object(Tools, "probe", record_probe):
            states = export_batch(self.tools, entries, H264Encoder.CPU, Event(), progress.append,
                                  lambda row, state, detail: reports.append((row, state, detail)))
        self.assertEqual(inspected.count(self.source), 1)
        self.assertEqual(states, (BatchState.EXPORTED, BatchState.FAILED, BatchState.EXPORTED))
        self.assertIn("oferta (2).mp4", next(detail for row, state, detail in reports if state == BatchState.FAILED))
        self.assertEqual(progress[-1], 100)
        self.assertFalse(entries[1].output.exists())
        for entry in (entries[0], entries[2]):
            media = self.tools.probe(entry.output)
            self.assertTrue(media.has_audio)
            self.assertAlmostEqual(media.duration, 1.2, delta=0.05)
        self.assertEqual((self.tools.probe(entries[0].output).width, self.tools.probe(entries[0].output).height), (160, 90))
        vertical = self.tools.probe(entries[2].output)
        self.assertAlmostEqual(vertical.width / vertical.height, 9 / 16, delta=0.01)
        self.assertAlmostEqual(vertical.fps, 25)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(output_exists.read_bytes(), original)

    def test_cancel_preserves_written_outputs(self):
        entries = plan_batch((self._save("primero.mvs"), self._save("segundo.mvs")), self.destination)
        cancel = Event()

        def report(row, state, detail):
            if row == 1 and state == BatchState.EXPORTING:
                cancel.set()

        states = export_batch(self.tools, entries, H264Encoder.CPU, cancel, lambda _: None, report)
        self.assertEqual(states, (BatchState.EXPORTED, BatchState.CANCELLED))
        self.assertTrue(entries[0].output.is_file())
        self.assertFalse(entries[1].output.exists())
        self.assertEqual(list(self.destination.iterdir()), [entries[0].output])

    def test_corrupt_and_short_sources_fail_without_stopping_other_projects(self):
        valid = self._save("valido.mvs", volume=0)
        damaged_path, short_path = (self.root / name for name in ("danado.mp4", "corto.mp4"))
        damaged = self._save("danado.mvs", source=replace(self.media, path=damaged_path))
        shortened = self._save("corto.mvs", source=replace(self.media, path=short_path))
        damaged_path.write_bytes(b"x")
        capture([self.tools.ffmpeg, "-v", "error", "-i", self.source, "-t", "0.4", short_path])
        entries = plan_batch((valid, damaged, shortened), self.destination)
        reports = []
        states = export_batch(self.tools, entries, H264Encoder.CPU, Event(), lambda _: None,
                              lambda row, state, detail: reports.append((row, state, detail)), sample=True)
        self.assertEqual(states, (BatchState.EXPORTED, BatchState.FAILED, BatchState.FAILED))
        failures = {row: detail for row, state, detail in reports if state == BatchState.FAILED}
        self.assertIn("inspeccionar", failures[1])
        self.assertIn("cubrir el intervalo", failures[2])
        statuses = [state for _, state, _ in reports]
        self.assertLess(max(i for i, state in enumerate(statuses) if state == BatchState.FAILED),
                        statuses.index(BatchState.EXPORTING))
        self.assertIn("sin sonido", reports[-1][2])
        self.assertEqual(list(self.destination.iterdir()), [entries[0].output])

        restored = self.source.read_bytes()
        for source in (damaged_path, short_path):
            source.write_bytes(restored)
        states = export_batch(self.tools, entries[1:], H264Encoder.CPU, Event(), lambda _: None, lambda *_: None)
        self.assertEqual(states, (BatchState.EXPORTED, BatchState.EXPORTED))
        self.assertEqual(self.source.read_bytes(), restored)

    def test_two_profiles_same_project_reserve_names_and_report_progress_time(self):
        reels = ExportProfile("9:16", 480, 25, H264Encoder.CPU.value, 360, 640)
        youtube = ExportProfile("16:9", 480, 24, H264Encoder.CPU.value)
        first = self._save("uno/oferta.mvs", duration=0.5)
        second = self._save("dos/oferta.mvs", duration=0.5)
        collision = self.destination / "oferta - Redes.mp4"
        collision.write_bytes(b"archivo ajeno")
        originals = {path: hashlib.sha256(path.read_bytes()).digest() for path in (first, second)}
        requests = (
            BatchRequest(first, "Redes", reels),
            BatchRequest(first, "Redes", reels),
            BatchRequest(first, "YouTube", youtube),
            BatchRequest(second, "Redes", reels),
        )
        entries = plan_batch(requests, self.destination)
        self.assertEqual([entry.output.name for entry in entries],
                         ["oferta - Redes (2).mp4", "oferta - YouTube.mp4", "oferta - Redes (3).mp4"])
        self.assertIs(entries[0].profile, reels)
        updates = {index: [] for index in range(3)}
        with patch("mi_video_studio.render.quick_sync_available",
                   side_effect=AssertionError("El perfil debía usar CPU")):
            states = export_batch(
                self.tools, entries, H264Encoder.QUICK_SYNC, Event(), lambda _: None, lambda *_: None,
                job_progress=lambda index, percent, elapsed: updates[index].append((percent, elapsed)))
        self.assertEqual(states, (BatchState.EXPORTED,) * 3)
        expected = ((360, 640, 25), (854, 480, 24), (360, 640, 25))
        for entry, (width, height, fps) in zip(entries, expected):
            media = self.tools.probe(entry.output)
            self.assertEqual((media.width, media.height), (width, height))
            self.assertAlmostEqual(media.fps, fps)
            self.assertAlmostEqual(media.duration, 0.5, delta=0.08)
            capture([self.tools.ffmpeg, "-v", "error", "-i", entry.output, "-f", "null", "-"], timeout=20)
        self.assertEqual(collision.read_bytes(), b"archivo ajeno")
        for index, values in updates.items():
            self.assertGreaterEqual(len(values), 2)
            self.assertEqual(values[-1][0], 100)
            self.assertGreaterEqual(values[-1][1], 0.0)
            self.assertEqual([percent for percent, _ in values], sorted(percent for percent, _ in values))
        for path, digest in originals.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)

    def test_file_appearing_after_plan_is_preserved_and_retry_reserves_another_name(self):
        project = self._save("aparece.mvs", duration=0.5)
        profile = ExportProfile("Original", 0, 24, H264Encoder.CPU.value, 320, 180)
        entries = plan_batch([BatchRequest(project, "Reels", profile)], self.destination)
        self.assertEqual(entries[0].output.name, "aparece - Reels.mp4")
        digest = hashlib.sha256(project.read_bytes()).digest()
        entries[0].output.write_bytes(b"externo")
        reports = []
        states = export_batch(self.tools, entries, H264Encoder.CPU, Event(), lambda _: None,
                              lambda row, state, detail: reports.append((row, state, detail)))
        self.assertEqual(states, (BatchState.FAILED,))
        self.assertIn("ya existe", reports[-1][2])
        self.assertEqual(entries[0].output.read_bytes(), b"externo")
        retry = retry_failed(entries, states, self.destination)
        self.assertEqual(len(retry), 1)
        self.assertEqual(retry[0].output.name, "aparece - Reels (2).mp4")
        self.assertEqual(retry[0].profile, profile)
        states = export_batch(self.tools, retry, H264Encoder.CPU, Event(), lambda _: None, lambda *_: None)
        self.assertEqual(states, (BatchState.EXPORTED,))
        self.assertEqual(entries[0].output.read_bytes(), b"externo")
        media = self.tools.probe(retry[0].output)
        self.assertEqual((media.width, media.height), (320, 180))
        self.assertAlmostEqual(media.fps, 24)
        capture([self.tools.ffmpeg, "-v", "error", "-i", retry[0].output, "-f", "null", "-"], timeout=20)
        self.assertEqual(hashlib.sha256(project.read_bytes()).digest(), digest)

    def test_batch_uses_each_selected_audio_stream_and_fails_only_missing_indices(self):
        multi = self.root / "dos-tonos.mkv"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                 "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                 "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-c:a", "pcm_s16le", "-shortest", multi])
        first = self.tools.probe(multi)
        second = self.tools.probe(multi, audio_index=1)
        self.assertEqual((first.audio_index, first.audio_streams), (0, 2))
        self.assertEqual((second.audio_index, second.audio_streams), (1, 2))

        def save_stream(name, media):
            return save_project(self.root / f"{name}.mvs", Project((media,), Edit(media, 0, 1.2, edge=0)))

        first_project = save_stream("primero", first)
        second_project = save_stream("segundo", second)
        repeated_project = save_stream("repetido", first)
        record = json.loads(second_project.read_text(encoding="utf-8"))
        self.assertEqual((record["version"], record["media_audio"]), (35, [1]))
        record["media_audio"] = [2]
        invalid_project = self.root / "inexistente.mvs"
        invalid_project.write_text(json.dumps(record), encoding="utf-8")
        original = multi.read_bytes()
        entries = plan_batch((first_project, second_project, repeated_project, invalid_project), self.destination)
        inspected = []
        original_probe = Tools.probe

        def record_probe(tools, path, cancel=None, *, audio_index=0):
            if Path(path) == multi:
                inspected.append(audio_index)
            if audio_index:
                return original_probe(tools, path, cancel, audio_index=audio_index)
            return original_probe(tools, path, cancel)

        reports = []
        with patch.object(Tools, "probe", record_probe):
            states = export_batch(self.tools, entries, H264Encoder.CPU, Event(), lambda _: None,
                                  lambda row, state, detail: reports.append((row, state, detail)))
        self.assertEqual(states, (BatchState.EXPORTED, BatchState.EXPORTED, BatchState.EXPORTED,
                                  BatchState.FAILED))
        self.assertEqual(sorted(inspected), [0, 1, 2])
        self.assertTrue(any(row == 3 and state == BatchState.FAILED and "flujo de audio" in detail
                            for row, state, detail in reports))
        for entry, expected in ((entries[0], 440), (entries[1], 880), (entries[2], 440)):
            self.assertTrue(entry.output.is_file())
            self.assertAlmostEqual(pcm_frequency(self.tools, entry.output), expected, delta=45)
            self.assertAlmostEqual(self.tools.probe(entry.output).duration, 1.2, delta=0.08)
        self.assertFalse(entries[3].output.exists())
        self.assertEqual(multi.read_bytes(), original)

    def test_cancel_halfway_keeps_completed_output_and_retry_runs_only_failed(self):
        good = self._save("correcto.mvs", duration=0.5)
        missing_media = replace(self.media, path=self.root / "faltante.mp4")
        failed = self._save("falta.mvs", source=missing_media, duration=0.5)
        last = self._save("ultimo.mvs", duration=0.5)
        profile = ExportProfile("Original", 0, 30, H264Encoder.CPU.value, 320, 180)
        originals = {path: hashlib.sha256(path.read_bytes()).digest() for path in (good, failed, last)}
        entries = plan_batch((BatchRequest(good, "Lote", profile), BatchRequest(failed, "Lote", profile),
                              BatchRequest(last, "Lote", profile)), self.destination)
        cancel = Event()

        def report(row, state, detail):
            if row == 2 and state == BatchState.EXPORTING:
                cancel.set()

        states = export_batch(self.tools, entries, H264Encoder.CPU, cancel, lambda _: None, report)
        self.assertEqual(states, (BatchState.EXPORTED, BatchState.FAILED, BatchState.CANCELLED))
        self.assertTrue(entries[0].output.is_file())
        self.assertFalse(entries[2].output.exists())
        self.assertEqual(list(self.destination.iterdir()), [entries[0].output])
        completed = entries[0].output.read_bytes()
        capture([self.tools.ffmpeg, "-v", "error", "-i", entries[0].output, "-f", "null", "-"], timeout=20)
        missing_media.path.write_bytes(self.source.read_bytes())
        retry = retry_failed(entries, states, self.destination)
        self.assertEqual(len(retry), 1)
        self.assertEqual(retry[0].project, failed)
        self.assertEqual(retry[0].profile, profile)
        states = export_batch(self.tools, retry, H264Encoder.CPU, Event(), lambda _: None, lambda *_: None)
        self.assertEqual(states, (BatchState.EXPORTED,))
        self.assertEqual(entries[0].output.read_bytes(), completed)
        self.assertFalse(entries[2].output.exists())
        media = self.tools.probe(retry[0].output)
        self.assertEqual((media.width, media.height), (320, 180))
        capture([self.tools.ffmpeg, "-v", "error", "-i", retry[0].output, "-f", "null", "-"], timeout=20)
        for path, digest in originals.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
