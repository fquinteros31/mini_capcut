import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.edit_settings import (ExportOptions, H264Encoder, estimate_export_bytes)
from mi_video_studio.media import MediaError, Tools, capture
from mi_video_studio.projects import Project, load_project, save_project
from mi_video_studio.render import (Edit, _video_options, command, export_mp4)
from mi_video_studio.ui.export_profiles import PREDEFINED, ExportProfile


class ExportOptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-e09-fixture-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.source = cls.root / "base.mp4"
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "color=blue:s=160x90:r=30:d=1", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000:duration=1", "-c:v", "libx264",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", cls.source])

    def test_social_profiles_coexist_with_old_profiles_and_validate_custom_sizes(self):
        names = tuple(PREDEFINED)
        for label in ("Vertical 1080p (9:16)", "Horizontal 1080p (16:9)"):
            self.assertIn(label, names)
        for network in ("Reels", "TikTok", "Facebook", "YouTube"):
            self.assertTrue(any(network in name for name in names))
            profile = next(value for name, value in PREDEFINED.items() if network in name)
            self.assertTrue(profile.aspect in ("9:16", "16:9"))
            self.assertEqual(profile.edge, 1080)
            self.assertEqual(profile.fps, 30)
        old = ExportProfile(**{"aspect": "9:16", "edge": 1080, "fps": 30, "encoder": "libx264"})
        self.assertEqual((old.custom_width, old.custom_height), (0, 0))
        custom = ExportProfile("Original", 480, 25, H264Encoder.CPU.value, 1080, 1920)
        self.assertEqual((custom.custom_width, custom.custom_height), (1080, 1920))
        for values in ({"aspect": "9:16", "edge": 1080, "fps": 30, "custom_width": 1079, "custom_height": 1920},
                       {"aspect": "9:16", "edge": 1080, "fps": 30, "custom_width": 1080, "custom_height": 0},
                       {"aspect": "9:16", "edge": 1080, "fps": 30, "custom_width": 9000, "custom_height": 1920}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                ExportProfile(**values)

    def test_video_options_preserve_default_and_translate_quality_and_bitrate_per_encoder(self):
        self.assertEqual(_video_options(H264Encoder.CPU),
                         ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"])
        self.assertEqual(_video_options(H264Encoder.QUICK_SYNC),
                         ["-c:v", "h264_qsv", "-global_quality", "23", "-pix_fmt", "nv12"])
        quality = ExportOptions("quality", crf=31, qsv_quality=19)
        cpu = _video_options(H264Encoder.CPU, False, quality)
        qsv = _video_options(H264Encoder.QUICK_SYNC, False, quality)
        self.assertEqual((cpu[cpu.index("-crf") + 1], "-b:v" in cpu), ("31", False))
        self.assertEqual((qsv[qsv.index("-global_quality") + 1], "-b:v" in qsv), ("19", False))
        self.assertNotEqual(cpu[cpu.index("-crf") + 1], qsv[qsv.index("-global_quality") + 1])
        bitrate = ExportOptions("bitrate", bitrate_kbps=4200)
        cpu = _video_options(H264Encoder.CPU, False, bitrate)
        qsv = _video_options(H264Encoder.QUICK_SYNC, False, bitrate)
        for options in (cpu, qsv):
            self.assertEqual(options[options.index("-b:v") + 1], "4200k")
            self.assertNotIn("-crf", options)
            self.assertNotIn("-global_quality", options)
        self.assertNotIn("export_options", command(self.tools, Edit(self.tools.probe(self.source), 0, 0.5),
                                                   self.root / "sin-opciones.mp4", False))
        for bad in ({"mode": "otro"}, {"mode": "quality", "crf": 52},
                    {"mode": "quality", "qsv_quality": 0}, {"mode": "bitrate", "bitrate_kbps": 50},
                    {"mode": "default", "bitrate_kbps": 1000}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ExportOptions(**bad)
        self.assertEqual(estimate_export_bytes(10, 4000, 160), 5_356_000)

    def test_cancelled_export_with_bitrate_option_preserves_target_and_removes_temporary(self):
        from mi_video_studio.media import Cancelled
        source = self.tools.probe(self.source)
        edit = Edit(source, 0, 0.4, edge=0, fps=30)
        target = self.root / "cancelado-bitrate.mp4"
        target.write_bytes(b"anterior")
        cancel = Event()
        with self.assertRaises(Cancelled):
            export_mp4(self.tools, edit, target, cancel, lambda _: None, overwrite=True,
                       encoder=H264Encoder.CPU, on_encoder=lambda _: cancel.set(),
                       export_options=ExportOptions("bitrate", bitrate_kbps=1800))
        self.assertEqual(target.read_bytes(), b"anterior")
        self.assertEqual(tuple(self.root.glob("mvs-render-*")), ())

    def test_custom_size_roundtrip_odd_rejection_and_export_reaches_destination(self):
        source = self.tools.probe(self.source)
        edit = Edit(source, 0, 0.4, edge=0, fps=30, custom_width=1080, custom_height=1920)
        self.assertEqual(edit.dimensions(), (1080, 1920))
        edit.validate()
        for width, height in ((1081, 1920), (1080, 1919), (0, 1920), (1080, 8194), (1, 2)):
            with self.subTest(width=width, height=height), self.assertRaisesRegex(MediaError, "personalizado"):
                replace(edit, custom_width=width, custom_height=height).validate()
        with TemporaryDirectory(prefix="mvs-e09-version-") as directory:
            root = Path(directory)
            manifest = root / "personalizado.mvs"
            save_project(manifest, Project((source,), edit))
            record = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(record["version"], 34)
            self.assertEqual((record["edit"]["custom_width"], record["edit"]["custom_height"]), (1080, 1920))
            self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, edit)
            record["version"] = 33
            manifest.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(MediaError, "versión 34"):
                load_project(manifest, self.tools, Event(), lambda _: None)
            reset = replace(edit, custom_width=0, custom_height=0)
            save_project(manifest, Project((source,), reset), overwrite=True)
            self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["version"], 1)

        target = self.root / "salida-personalizada.mp4"
        options = ExportOptions("quality", crf=28, qsv_quality=18)
        export_mp4(self.tools, edit, target, Event(), lambda _: None, export_options=options)
        result = self.tools.probe(target)
        self.assertEqual((result.width, result.height), (1080, 1920))
        self.assertAlmostEqual(result.duration, 0.4, delta=0.08)
        capture([self.tools.ffmpeg, "-v", "error", "-i", target, "-f", "null", "-"], timeout=20)

        target2 = self.root / "salida-bitrate.mp4"
        export_mp4(self.tools, edit, target2, Event(), lambda _: None,
                   export_options=ExportOptions("bitrate", bitrate_kbps=1200))
        result2 = self.tools.probe(target2)
        self.assertEqual((result2.width, result2.height), (1080, 1920))
        capture([self.tools.ffmpeg, "-v", "error", "-i", target2, "-f", "null", "-"], timeout=20)

    def test_quick_sync_fallback_uses_cpu_quality_instead_of_qsv_global_quality(self):
        source = self.tools.probe(self.source)
        edit = Edit(source, 0, 0.4, edge=0, fps=30)
        target = self.root / "respaldo-cpu.mp4"
        target.write_bytes(b"anterior")
        calls = []
        real_command = command

        def fake_command(tools, requested_edit, output, preview, encoder, **kwargs):
            args = real_command(tools, requested_edit, output, preview, encoder, **kwargs)
            calls.append((encoder, list(args)))
            if encoder == H264Encoder.QUICK_SYNC:
                output.write_bytes(b"parcial")
                args[args.index("-c:v") + 1] = "codificador_inexistente"
            return args

        options = ExportOptions("quality", crf=33, qsv_quality=17)
        with patch("mi_video_studio.render.quick_sync_available", return_value=True), \
                patch("mi_video_studio.render.command", side_effect=fake_command):
            export_mp4(self.tools, edit, target, Event(), lambda _: None,
                       encoder=H264Encoder.QUICK_SYNC, export_options=options, overwrite=True)
        self.assertEqual([encoder for encoder, _ in calls], [H264Encoder.QUICK_SYNC, H264Encoder.CPU])
        qsv, cpu = calls[0][1], calls[1][1]
        self.assertEqual(qsv[qsv.index("-global_quality") + 1], "17")
        self.assertEqual(cpu[cpu.index("-crf") + 1], "33")
        self.assertNotIn("-global_quality", cpu)
        self.assertTrue(target.is_file())
        self.assertNotEqual(target.read_bytes(), b"anterior")

    def test_batch_exports_custom_dimensions(self):
        from mi_video_studio.batch import BatchState, export_batch, plan_batch
        with TemporaryDirectory(prefix="mvs-e09-lote-") as directory:
            root = Path(directory)
            source = self.tools.probe(self.source)
            edit = Edit(source, 0, 0.4, edge=0, fps=30, custom_width=320, custom_height=240)
            manifest = save_project(root / "lote.mvs", Project((source,), edit))
            entries = plan_batch([manifest], root)
            report = []
            states = export_batch(self.tools, entries, H264Encoder.CPU, Event(), lambda _: None,
                                  lambda *args: report.append(args))
            self.assertEqual(states, (BatchState.EXPORTED,))
            result = self.tools.probe(entries[0].output)
            self.assertEqual((result.width, result.height), (320, 240))
            self.assertAlmostEqual(result.duration, 0.4, delta=0.08)


if __name__ == "__main__":
    unittest.main()
