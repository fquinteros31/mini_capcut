import hashlib
import json
import stat
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mi_video_studio.library import (ASSET_BLOCK_SIZE, LibraryEntry, MemeSettings, asset_path, inspect_library, list_entries,
                                     save_asset, verify_asset)
from mi_video_studio.media import Cancelled, Media, MediaError, publish_output


class LibraryScanTests(unittest.TestCase):
    def test_optional_layer_settings_keep_previous_records_readable_and_reject_invalid_values(self):
        existing = {"identifier": "1" * 32, "asset": f"{'a' * 64}.mp4",
                    "name": "Archivo anterior", "category": "", "tags": ""}
        self.assertIsNone(LibraryEntry(**existing).settings)
        settings = MemeSettings(0.75, 1.4, 35, 19, 83, 62, 140)
        record = {**existing, "settings": asdict(settings)}
        entry = LibraryEntry(**record)
        self.assertEqual(entry.settings, settings)
        self.assertEqual(asdict(entry)["settings"], record["settings"])
        for invalid in ({"start": 3}, {"group_id": 1}, {"opacity": True}, {"scale": 0},
                        {"source_start": float("inf")}, {"duration": float("nan")}, {"volume": 201}):
            with self.subTest(invalid=invalid), self.assertRaises((TypeError, ValueError)):
                LibraryEntry(**{**record, "settings": {**record["settings"], **invalid}})

    def test_rejects_damaged_duplicate_without_replacing_existing_asset_or_entry(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "original.png"
            original = b"contenido original"
            source.write_bytes(original)
            media = Media(source, 0, 16, 16, 0, False, still=True)
            library = root / "biblioteca"
            with patch("mi_video_studio.library.library_root", return_value=library):
                first = save_asset(media, "Original", "", "", Event(), lambda _: None)
                entry_path = library / f"{first.identifier}.json"
                previous = entry_path.read_bytes()
                stored = asset_path(first)
                damaged = b"X" + original[1:]
                stored.write_bytes(damaged)
                with self.assertRaisesRegex(MediaError, "dañado"):
                    save_asset(media, "Otra ficha", "", "", Event(), lambda _: None)
                self.assertEqual(list_entries(), (first,))
                self.assertEqual(entry_path.read_bytes(), previous)
                self.assertEqual(stored.read_bytes(), damaged)
                self.assertEqual(source.read_bytes(), original)
                self.assertEqual(list(stored.parent.iterdir()), [stored])

    def test_concurrent_saves_share_verified_content_but_keep_distinct_same_size_assets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            first_source, other_source = root / "primero.png", root / "distinto.png"
            first_source.write_bytes(b"aaaa")
            other_source.write_bytes(b"bbbb")
            media = Media(first_source, 0, 16, 16, 0, False, still=True)
            other = Media(other_source, 0, 16, 16, 0, False, still=True)
            library = root / "biblioteca"
            arrived = Barrier(2)

            def publish_together(staged, target, overwrite):
                if target.parent == library / "assets":
                    arrived.wait(timeout=10)
                return publish_output(staged, target, overwrite)

            def store(name):
                return save_asset(media, name, "", "", Event(), lambda _: None)

            with patch("mi_video_studio.library.library_root", return_value=library):
                with (patch("mi_video_studio.library.publish_output", side_effect=publish_together),
                      ThreadPoolExecutor(max_workers=2) as workers):
                    saved = tuple(workers.map(store, ("Copia uno", "Copia dos")))
                self.assertNotEqual(saved[0].identifier, saved[1].identifier)
                self.assertEqual(verify_asset(saved[0], Event()), verify_asset(saved[1], Event()))
                third = save_asset(other, "Distinto", "", "", Event(), lambda _: None)
                self.assertEqual(set(list_entries()), {*saved, third})
                self.assertNotEqual(asset_path(saved[0]), asset_path(third))
                for entry, content in ((saved[0], b"aaaa"), (third, b"bbbb")):
                    stored = verify_asset(entry, Event())
                    self.assertEqual(stored.name, f"{hashlib.sha256(content).hexdigest()}.png")
                    self.assertEqual(stored.read_bytes(), content)
                self.assertEqual(set((library / "assets").iterdir()), {asset_path(saved[0]), asset_path(third)})

    def test_cancelling_hash_of_existing_asset_keeps_previous_entry(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "original.png"
            content = b"a" * (ASSET_BLOCK_SIZE + 16)
            source.write_bytes(content)
            media = Media(source, 0, 16, 16, 0, False, still=True)
            cancel = Event()
            actual_digest = hashlib.sha256()
            interrupted = Mock()

            def interrupt_after_first_block(block):
                actual_digest.update(block)
                cancel.set()

            interrupted.update.side_effect = interrupt_after_first_block
            with patch("mi_video_studio.library.library_root", return_value=root / "biblioteca"):
                first = save_asset(media, "Original", "", "", Event(), lambda _: None)
                with (patch("mi_video_studio.library.hashlib.sha256",
                            side_effect=(hashlib.sha256(), interrupted)),
                      self.assertRaises(Cancelled)):
                    save_asset(media, "Cancelado", "", "", cancel, lambda _: None)
                interrupted.update.assert_called_once()
                self.assertEqual(len(interrupted.update.call_args.args[0]), ASSET_BLOCK_SIZE)
                self.assertEqual(list_entries(), (first,))
                stored = verify_asset(first, Event())
                self.assertEqual(stored.read_bytes(), content)
                self.assertEqual(list(stored.parent.iterdir()), [stored])

    def test_inspection_keeps_valid_entries_and_reports_each_problem(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "assets").mkdir()
            (root / "thumbnails").mkdir()
            first = LibraryEntry("1" * 32, f"{'a' * 64}.png", "Alfa", "Anuncios", "oferta")
            second = LibraryEntry("2" * 32, f"{'b' * 64}.png", "Beta", "Anuncios", "precio")
            missing = LibraryEntry("3" * 32, f"{'c' * 64}.png", "Ausente", "", "")
            for entry in (first, second, missing):
                (root / f"{entry.identifier}.json").write_text(json.dumps(asdict(entry)), encoding="utf-8")
            for entry in (first, second):
                (root / "assets" / entry.asset).write_bytes(b"recurso")
            for entry in (first, missing):
                (root / "thumbnails" / f"{entry.asset}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            invalid = root / "rota.json"
            invalid.write_bytes(b'{"name":')
            mismatch = root / f"{'4' * 32}.json"
            mismatch.write_text(json.dumps(asdict(first)), encoding="utf-8")
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
            with patch("mi_video_studio.library.library_root", return_value=root):
                scan = inspect_library()
                cards = {card.entry: card for card in scan.cards}
                self.assertEqual(set(list_entries()), {first, second, missing})
                self.assertTrue(cards[first].thumbnail)
                self.assertIsNone(cards[second].thumbnail)
                self.assertFalse(cards[second].asset_error)
                self.assertIn("Falta", cards[missing].asset_error)
                self.assertEqual({issue.filename for issue in scan.issues},
                                 {invalid.name, mismatch.name, f"{second.identifier}.json", f"{missing.identifier}.json"})
                cancelled = Event()
                cancelled.set()
                with self.assertRaises(Cancelled):
                    inspect_library(cancelled)
            self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)

    def test_redirected_asset_directory_is_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            assets = root / "assets"
            assets.mkdir()
            entry = LibraryEntry("1" * 32, f"{'a' * 64}.png", "Alfa", "", "")
            (root / f"{entry.identifier}.json").write_text(json.dumps(asdict(entry)), encoding="utf-8")
            resource = assets / entry.asset
            resource.write_bytes(b"recurso")
            lstat = Path.lstat

            def fake_junction(path):
                if path == assets:
                    return SimpleNamespace(st_mode=stat.S_IFDIR,
                                           st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return lstat(path)

            with (patch("mi_video_studio.library.library_root", return_value=root),
                  patch.object(Path, "lstat", fake_junction)):
                scan = inspect_library()
                self.assertIn("redirección", scan.cards[0].asset_error)
                with self.assertRaisesRegex(MediaError, "redirección"):
                    asset_path(entry)
            self.assertEqual(resource.read_bytes(), b"recurso")
