import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.batch import BatchState, export_batch, plan_batch
from mi_video_studio.media import Tools, capture
from mi_video_studio.projects import Project, save_project
from mi_video_studio.render import Edit, H264Encoder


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

    def _save(self, name, *, source=None, **settings):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        media = self.media if source is None else source
        return save_project(path, Project((media,), Edit(media, 0, 1.2, edge=0, **settings)))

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
