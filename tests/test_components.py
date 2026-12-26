import hashlib
import io
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile

from mi_video_studio.components import ARCHIVE, install_ffmpeg
from mi_video_studio.media import Cancelled, MediaError, Tools


class _Response(io.BytesIO):
    @property
    def headers(self):
        return {"Content-Length": str(self.getbuffer().nbytes)}


@unittest.skipUnless(os.name == "nt", "Instalación administrada de Windows")
class FFmpegInstallTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="mvs-componentes-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.destination = self.root / "ffmpeg"
        self.backup = self.root / "ffmpeg-respaldo"
        self.cancel = Event()
        self.destination.mkdir()
        (self.destination / "anterior.txt").write_text("original", encoding="utf-8")
        archive = io.BytesIO()
        with ZipFile(archive, "w") as files:
            for name in ("bin/ffmpeg.exe", "bin/ffprobe.exe", "LICENSE", "README.txt"):
                files.writestr(f"{ARCHIVE}/{name}", name)
        content = archive.getvalue()
        for mock in (
            patch.dict(os.environ, PROCESSOR_ARCHITECTURE="AMD64"),
            patch("mi_video_studio.media.components_root", return_value=self.root),
            patch("mi_video_studio.component_catalog.components_root", return_value=self.root),
            patch("mi_video_studio.components.SHA256", hashlib.sha256(content).hexdigest()),
            patch("mi_video_studio.components.urlopen", side_effect=lambda *args, **kwargs: _Response(content)),
            patch.object(Tools, "verify", return_value=True),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def assert_original(self):
        self.assertEqual((self.destination / "anterior.txt").read_text(encoding="utf-8"), "original")
        self.assertFalse(self.backup.exists())
        self.assertFalse(list(self.root.glob("staging-ffmpeg-*")))

    def test_install_does_not_overwrite_managed_copy(self):
        with self.assertRaisesRegex(MediaError, "Reparar FFmpeg"):
            install_ffmpeg(self.cancel, lambda _: None)
        self.assert_original()

    def test_repair_validates_before_switching_and_preserves_previous_files(self):
        def progress(value):
            if value < 100:
                self.assert_original_active()

        result = install_ffmpeg(self.cancel, progress, repair=True)
        self.assertEqual(Tools.detect(), result)
        self.assertEqual(result.ffprobe.read_text(encoding="utf-8"), "bin/ffprobe.exe")
        self.assertEqual((self.backup / "anterior.txt").read_text(encoding="utf-8"), "original")
        self.assertFalse(list(self.root.glob("staging-ffmpeg-*")))

    def assert_original_active(self):
        self.assertTrue((self.destination / "anterior.txt").is_file())
        self.assertFalse(self.backup.exists())

    def test_bad_checksum_and_cancellation_leave_active_copy_intact(self):
        with patch("mi_video_studio.components.SHA256", "incorrecto"):
            with self.assertRaisesRegex(MediaError, "SHA-256"):
                install_ffmpeg(self.cancel, lambda _: None, repair=True)
        self.assert_original()
        with self.assertRaises(Cancelled):
            install_ffmpeg(self.cancel, lambda value: self.cancel.set() if value == 94 else None, repair=True)
        self.assert_original()

    def test_activation_failure_restores_previous_copy(self):
        rename = Path.rename

        def fail_activation(source, target):
            if source.name == "package":
                raise PermissionError("La activación fue bloqueada.")
            return rename(source, target)

        with patch.object(Path, "rename", fail_activation):
            with self.assertRaises(PermissionError):
                install_ffmpeg(self.cancel, lambda _: None, repair=True)
        self.assert_original()

    def test_recovers_from_interrupted_activation_and_prevents_parallel_repair(self):
        (self.destination / "bin").mkdir()
        for binary in ("ffmpeg.exe", "ffprobe.exe"):
            (self.destination / "bin" / binary).touch()
        self.destination.rename(self.backup)
        self.assertEqual(Tools.detect().ffmpeg.parent, self.backup / "bin")

        def progress(value):
            if value == 94:
                with self.assertRaisesRegex(MediaError, "Otra instancia"):
                    install_ffmpeg(Event(), lambda _: None, repair=True)

        result = install_ffmpeg(self.cancel, progress, repair=True)
        self.assertEqual(Tools.detect(), result)
        self.assertTrue((self.backup / "anterior.txt").is_file())

    def test_repair_checks_free_space_before_download(self):
        from types import SimpleNamespace

        with patch("mi_video_studio.component_catalog.shutil.disk_usage",
                   return_value=SimpleNamespace(free=10)), \
                patch("mi_video_studio.components.urlopen",
                      side_effect=AssertionError("No debe descargar sin espacio")):
            with self.assertRaisesRegex(MediaError, "Espacio insuficiente"):
                install_ffmpeg(self.cancel, lambda _: None, repair=True)
        self.assert_original()

    def test_inventory_reports_ffmpeg_states_location_test_and_metadata(self):
        from mi_video_studio.component_catalog import (ComponentStatus, component_lock, format_bytes,
                                                       get_component, inspect_component, record_result)
        from mi_video_studio.components import VERSION

        spec = get_component("ffmpeg")
        self.assertEqual((spec.category, spec.version, spec.license), ("Multimedia", VERSION, "GPLv3"))
        self.assertTrue(spec.capabilities)
        self.assertTrue(spec.actions)
        self.assertGreater(spec.required_bytes, 0)
        item = inspect_component(spec)
        self.assertEqual(item.status, ComponentStatus.INCOMPLETE)
        self.assertFalse(item.ready)
        self.assertEqual(item.label, "Incompleto")

        bin_dir = self.destination / "bin"
        bin_dir.mkdir()
        ffmpeg, ffprobe = bin_dir / "ffmpeg.exe", bin_dir / "ffprobe.exe"
        ffmpeg.write_bytes(b"ffmpeg de prueba")
        ffprobe.write_bytes(b"ffprobe de prueba")
        tools = Tools(ffmpeg, ffprobe)
        item = inspect_component(spec, tools=tools)
        self.assertEqual((item.status, item.usable, item.location), (ComponentStatus.DETECTED, True, bin_dir))
        self.assertIsNone(item.last_test_at)
        self.assertEqual(format_bytes(spec.required_bytes), "334 MiB")

        record_result(spec, ComponentStatus.VERIFIED, "Prueba correcta", tools=tools, location=bin_dir)
        item = inspect_component(spec, tools=tools)
        self.assertEqual((item.status, item.last_status), (ComponentStatus.VERIFIED, ComponentStatus.VERIFIED))
        self.assertEqual(item.last_message, "Prueba correcta")
        self.assertTrue(item.last_test_at)

        ffprobe.write_bytes(b"ffprobe alterado")
        item = inspect_component(spec, tools=tools)
        self.assertEqual(item.status, ComponentStatus.DETECTED)
        record_result(spec, ComponentStatus.DAMAGED, "Prueba fallida", tools=tools, location=bin_dir)
        item = inspect_component(spec, tools=tools)
        self.assertEqual((item.status, item.last_status), (ComponentStatus.DAMAGED, ComponentStatus.DAMAGED))
        self.assertFalse(item.ready)
        self.assertEqual(item.label, "Dañado")

        with component_lock("ffmpeg", "FFmpeg", root=self.root):
            item = inspect_component(spec, tools=tools)
            self.assertEqual((item.status, item.in_use, item.label), (ComponentStatus.IN_USE, True, "En uso"))
