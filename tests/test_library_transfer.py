import json
import stat
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from mi_video_studio import library
from mi_video_studio.library_transfer import MANIFEST, export_library, import_library, plan_import
from mi_video_studio.media import Cancelled, MediaError, Tools, capture, publish_output
from mi_video_studio.render import ChromaSettings


class LibraryTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")

    def setUp(self):
        folder = TemporaryDirectory(prefix="mvs-intercambio-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "original.png"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=48x32",
                 "-frames:v", "1", "-threads", "1", self.source])
        self.original = self.source.read_bytes()
        self.sender = self.root / "emisora"
        self.receiver = self.root / "receptora"
        self.local = self.sender
        local = patch("mi_video_studio.library.library_root", side_effect=lambda: self.local)
        local.start()
        self.addCleanup(local.stop)
        self.cancel = Event()
        self.report = lambda _: None
        media = self.tools.probe(self.source)
        self.first = library.save_asset(media, "Primera", "Reacciones", "prueba", self.cancel, self.report,
                                        settings=library.MemeSettings(0, 1.2, 45, 25, 70, 64, 90))
        alternate = self.source.with_suffix(".bmp")
        alternate.write_bytes(self.original)
        self.second = library.save_asset(self.tools.probe(alternate), "Segunda", "", "", self.cancel, self.report)
        self.bundle = export_library((self.first, self.second), self.root, "Para llevar", self.cancel, self.report)
        self.local = self.receiver

    def plan(self):
        return plan_import(self.bundle, self.tools, self.cancel, self.report)

    def install(self, plan=None, progress=None):
        return import_library(plan or self.plan(), self.tools, self.cancel, progress or self.report)

    def test_round_trip_uses_only_bundle_and_keeps_existing_metadata_on_collision(self):
        record = (self.bundle / MANIFEST).read_text(encoding="utf-8")
        data = json.loads(record)
        self.assertEqual(set(data), {"version", "entries", "assets"})
        self.assertNotIn(str(self.root), record)
        self.assertEqual(list(data["assets"]), [self.first.asset])
        self.assertEqual({item["asset"] for item in data["entries"]}, {self.first.asset})

        # El recurso local con otra extensión válida reutiliza el mismo contenido.
        local_media = self.tools.probe(self.source.with_suffix(".bmp"))
        retained = library.save_asset(local_media, "Ya existente", "", "", self.cancel, self.report)
        local_record = replace(retained, identifier=self.first.identifier, name="Colisión local")
        library._save_entry(local_record, False)
        rmtree(self.sender)
        self.source.unlink()
        local_media.path.unlink()

        plan = self.plan()
        self.assertEqual((len(plan.additions), plan.collisions, plan.skipped), (2, 1, 0))
        self.assertEqual(self.install(plan), 2)
        entries = {entry.name: entry for entry in library.list_entries()}
        self.assertEqual(entries["Ya existente"], retained)
        self.assertEqual(entries["Colisión local"], local_record)
        self.assertNotEqual(entries["Primera"].identifier, self.first.identifier)
        self.assertEqual(entries["Primera"], replace(self.first, identifier=entries["Primera"].identifier,
                                                     asset=retained.asset))
        self.assertEqual(entries["Segunda"], replace(self.second, asset=retained.asset))
        self.assertEqual({entry.asset for entry in entries.values()}, {retained.asset})
        self.assertEqual(library.verify_asset(entries["Primera"], self.cancel).read_bytes(), self.original)
        self.assertTrue(library.thumbnail_path(entries["Primera"]).is_file())

    def test_moved_bundle_recovers_trimmed_video_audio_and_webm_alpha(self):
        self.local = self.sender
        video, transparent = self.root / "video.mp4", self.root / "alfa.webm"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=64x48:r=30:d=0.6",
                 "-f", "lavfi", "-i", "sine=duration=0.6", "-c:v", "libx264", "-c:a", "aac", video])
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "color=red@0.5:s=64x48:r=30:d=0.6,format=yuva420p",
                 "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0", transparent])
        settings = library.MemeSettings(0.15, 0.35, 45, 20, 60, 70, 50, ChromaSettings("#FF00FF", 9, 4))
        entries = tuple(library.save_asset(self.tools.probe(path), path.stem, "", "", self.cancel, self.report,
                                           chroma=True, settings=settings) for path in (video, transparent))
        produced = export_library(entries, self.root, "Multimedia", self.cancel, self.report)
        parent = self.root / "Trasladada"
        parent.mkdir()
        self.bundle = produced.rename(parent / "Biblioteca")
        self.local = self.receiver
        rmtree(self.sender)
        video.unlink()
        transparent.unlink()
        self.assertEqual(self.install(), 2)
        self.assertEqual(set(library.list_entries()), set(entries))
        recovered = [self.tools.probe(library.verify_asset(entry, self.cancel)) for entry in entries]
        self.assertTrue(recovered[0].has_audio)
        self.assertTrue(recovered[1].alpha)
        overlay = library.list_entries()[0].settings.overlay(recovered[1], chroma=True)
        self.assertTrue(overlay.chroma)
        self.assertEqual(overlay.chroma_settings, settings.chroma_settings)

    def test_cancel_during_copy_or_publication_preserves_existing_cards_and_allows_retry(self):
        original = library.save_asset(self.tools.probe(self.source), "Local", "", "", self.cancel, self.report)
        plan = self.plan()
        with self.assertRaises(Cancelled):
            self.install(plan, lambda _: self.cancel.set())
        self.assertEqual(library.list_entries(), (original,))
        self.cancel.clear()

        published = []

        def fail_second(source, target, overwrite):
            if target.suffix == ".json":
                if published:
                    raise OSError("fallo de publicación")
                published.append(target)
            publish_output(source, target, overwrite)

        with patch("mi_video_studio.library_transfer.publish_output", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "fallo de publicación"):
                self.install(plan)
        self.assertEqual(library.list_entries(), (original,))
        self.assertEqual(self.install(plan), 2)
        repeated = self.plan()
        self.assertEqual((repeated.additions, repeated.skipped), ((), 2))
        self.assertEqual(self.install(repeated), 0)

    def test_changed_package_space_and_cancel_keep_destination_and_sources_intact(self):
        plan = self.plan()
        with patch("mi_video_studio.library_transfer.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(MediaError, "espacio"):
                self.install(plan)
            self.local = self.sender
            with self.assertRaisesRegex(MediaError, "espacio"):
                export_library((self.first,), self.root, "No cabe", self.cancel, self.report)
            with self.assertRaisesRegex(MediaError, "existe"):
                export_library((self.first,), self.root, self.bundle.name, self.cancel, self.report)
        with self.assertRaises(Cancelled):
            export_library((self.first,), self.root, "Cancelada", self.cancel, lambda _: self.cancel.set())
        self.cancel.clear()
        self.local = self.receiver
        self.assertFalse((self.root / "Cancelada").exists())
        self.assertFalse((self.root / "No cabe").exists())
        with self.assertRaises(Cancelled):
            self.install(plan, lambda _: self.cancel.set())
        self.cancel.clear()
        copy = self.bundle / "assets" / self.first.asset
        copy.write_bytes(b"X" + self.original[1:])
        with self.assertRaisesRegex(MediaError, "SHA-256"):
            self.plan()
        with self.assertRaisesRegex(MediaError, "SHA-256"):
            self.install(plan)
        self.assertEqual(library.list_entries(), ())
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_manifest_validation_rejects_unsafe_paths_and_accepts_empty_transfer(self):
        manifest = self.bundle / MANIFEST
        good = json.loads(manifest.read_text(encoding="utf-8"))
        empty = {"version": 1, "entries": [], "assets": {}}

        def write(record):
            manifest.write_text(json.dumps(record), encoding="utf-8")

        for invalid in ({**good, "version": True}, {**good, "version": 2},
                        {**good, "assets": {"../original.png": 10}},
                        {**good, "entries": good["entries"] + good["entries"]}):
            with self.subTest(invalid=invalid), self.assertRaises(MediaError):
                write(invalid)
                self.plan()
        write(empty)
        plan = self.plan()
        self.assertEqual((plan.additions, plan.skipped, plan.collisions), ((), 0, 0))
        self.assertEqual(self.install(plan), 0)
        self.assertFalse(self.receiver.exists())
        write(good)
        resource = self.bundle / "assets" / self.first.asset
        lstat = Path.lstat

        def redirected(path):
            if path == resource.parent:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            if path == resource:
                return SimpleNamespace(st_mode=stat.S_IFLNK)
            return lstat(path)

        with patch.object(Path, "lstat", redirected), self.assertRaisesRegex(MediaError, "enlace|redirección"):
            self.plan()

    def test_review_must_be_repeated_if_an_identifier_appears_before_confirmation(self):
        plan = self.plan()
        entry = replace(self.first, name="Local posterior")
        library._save_entry(entry, False)
        with self.assertRaisesRegex(MediaError, "cambió después"):
            self.install(plan)
        self.assertEqual(library.list_entries(), (entry,))

    def test_audio_without_video_is_rejected_even_with_valid_checksum(self):
        self.local = self.sender
        audio = self.root / "audio.wav"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.2", audio])
        data = audio.read_bytes()
        name = f"{sha256(data).hexdigest()}.wav"
        (self.bundle / "assets" / name).write_bytes(data)
        record = library.entry_record(replace(self.first, asset=name, settings=None))
        (self.bundle / MANIFEST).write_text(json.dumps({"version": 1, "entries": [record], "assets": {name: len(data)}}),
                                           encoding="utf-8")
        self.local = self.receiver
        with self.assertRaises(MediaError):
            self.plan()
