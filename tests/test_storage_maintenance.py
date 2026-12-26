import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.component_catalog import MODEL_SPECS, component_lock
from mi_video_studio.media import Cancelled, MediaError
from mi_video_studio.session_cleanup import SESSION_MARKER
from mi_video_studio.storage_maintenance import (CleanupResult, StorageCategory, StorageItem, StorageLocations,
                                                  cleanup_selected, inventory_storage)


def make_junction(link, target):
    try:
        os.symlink(target, link, target_is_directory=True)
        if os.path.lexists(link):
            return
    except OSError:
        pass
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                            capture_output=True)
    if result.returncode != 0 or not os.path.lexists(link):
        raise unittest.SkipTest("El entorno no permite crear uniones para la prueba")


class StorageMaintenanceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-espacio-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        workspace = self.root / "perfil"
        components = workspace / "components"
        components.mkdir(parents=True)
        self.locations = StorageLocations(
            components=components,
            workspace=workspace,
            recovery=workspace / ".cache" / "recovery",
            backgrounds=workspace / ".cache" / "backgrounds",
            library=workspace / ".library",
            derived=workspace / ".derived",
            brand=workspace / ".brand",
            temp=self.root / "temp",
            shared_models=self.root / "modelos compartidos",
            exports=(self.root / "salida.mp4",),
        )
        self.locations.temp.mkdir()
        for folder in (self.locations.recovery, self.locations.backgrounds, self.locations.library,
                       self.locations.derived, self.locations.brand, self.locations.shared_models):
            folder.mkdir(parents=True)
        (self.locations.recovery / "recuperacion.mvs").write_bytes(b"recuperacion")
        (self.locations.backgrounds / "fondo.webm").write_bytes(b"fondo")
        (self.locations.library / "ficha.json").write_bytes(b"biblioteca")
        (self.locations.derived / "derivado.png").write_bytes(b"derivado")
        (self.locations.brand / "perfil.json").write_bytes(b"marca")
        (self.locations.shared_models / "compartido.bin").write_bytes(b"compartido")
        self.locations.exports[0].write_bytes(b"exportacion")
        (components / "ffmpeg-respaldo").mkdir()
        (components / "ffmpeg-respaldo" / "activo.bin").write_bytes(b"activo")
        (components / "ffmpeg-respaldo-anterior").mkdir()
        (components / "ffmpeg-respaldo-anterior" / "anterior.bin").write_bytes(b"anterior")
        self.model_spec = MODEL_SPECS[0]
        self.local_model = (components / "models" / self.model_spec.model.repo.split("/")[-1]
                            / self.model_spec.model.revision)
        self.local_model.mkdir(parents=True)
        (self.local_model / "modelo.bin").write_bytes(b"modelo local")
        (components / "models" / "carpeta-inesperada").mkdir()
        (components / "models" / "carpeta-inesperada" / "ajeno.bin").write_bytes(b"ajeno")
        self.inactive = self.make_session("mvs-vista-rapida-inactiva", 2_147_483_647, b"inactiva")
        self.active = self.make_session("mvs-vista-rapida-activa", os.getpid(), b"activa")
        self.unmarked = self.locations.temp / "mvs-tramo-sin-marca"
        self.unmarked.mkdir()
        (self.unmarked / "archivo.bin").write_bytes(b"sin marca")
        (self.locations.temp / "carpeta ajena").mkdir()
        (self.locations.temp / "carpeta ajena" / "dato.bin").write_bytes(b"ajeno")

    def make_session(self, name, pid, content):
        path = self.locations.temp / name
        path.mkdir()
        (path / SESSION_MARKER).write_text(json.dumps({"pid": pid}), encoding="utf-8")
        (path / "vista.mp4").write_bytes(content)
        return path

    def inventory(self):
        return inventory_storage(locations=self.locations)

    def test_inventory_classifies_categories_sizes_dates_and_protection(self):
        inventory = self.inventory()
        by_path = {item.path: item for item in inventory.items}
        self.assertEqual(by_path[self.inactive].category, StorageCategory.SESSION_TEMP)
        self.assertTrue(by_path[self.inactive].removable)
        self.assertEqual(by_path[self.inactive].size_bytes,
                         len((self.inactive / "vista.mp4").read_bytes()) + len((self.inactive / SESSION_MARKER).read_bytes()))
        self.assertGreater(by_path[self.inactive].modified_ns, 0)
        self.assertFalse(by_path[self.active].removable)
        self.assertIn("Sesión activa", by_path[self.active].protection_reason)
        self.assertFalse(by_path[self.unmarked].removable)
        self.assertIn("sin marca", by_path[self.unmarked].protection_reason)
        self.assertNotIn(self.locations.temp / "carpeta ajena", by_path)

        recovery = by_path[self.locations.recovery / "recuperacion.mvs"]
        self.assertEqual((recovery.category, recovery.removable), (StorageCategory.RECOVERY, False))
        self.assertIn("recuperación", recovery.protection_reason)
        backgrounds = by_path[self.locations.backgrounds / "fondo.webm"]
        self.assertEqual((backgrounds.category, backgrounds.removable), (StorageCategory.BACKGROUNDS, False))
        library_item = by_path[self.locations.library / "ficha.json"]
        self.assertEqual((library_item.category, library_item.removable), (StorageCategory.LIBRARY, False))
        derived = by_path[self.locations.derived / "derivado.png"]
        self.assertEqual((derived.category, derived.removable), (StorageCategory.DERIVED, False))
        shared = by_path[self.locations.shared_models / "compartido.bin"]
        self.assertEqual((shared.category, shared.removable), (StorageCategory.SHARED_MODELS, False))
        export = by_path[self.locations.exports[0]]
        self.assertEqual((export.category, export.removable), (StorageCategory.EXPORTS, False))
        brand = by_path[self.locations.brand / "perfil.json"]
        self.assertEqual((brand.category, brand.removable), (StorageCategory.BRAND, False))

        active_backup = by_path[self.locations.components / "ffmpeg-respaldo"]
        old_backup = by_path[self.locations.components / "ffmpeg-respaldo-anterior"]
        self.assertFalse(active_backup.removable)
        self.assertTrue(old_backup.removable)
        self.assertEqual(old_backup.category, StorageCategory.BACKUPS)

        local_model = by_path[self.local_model]
        self.assertEqual(local_model.category, StorageCategory.LOCAL_MODELS)
        self.assertTrue(local_model.removable)
        self.assertTrue(local_model.independent)
        self.assertIn("Reinstalarlo", local_model.warning)
        unexpected = by_path[self.locations.components / "models" / "carpeta-inesperada"]
        self.assertEqual(unexpected.category, StorageCategory.LOCAL_MODELS)
        self.assertFalse(unexpected.removable)
        self.assertIn("inesperada", unexpected.protection_reason)

        self.assertEqual(set(inventory.removable_items),
                         {by_path[self.inactive], old_backup, local_model})
        self.assertEqual(inventory.total_bytes, sum(item.size_bytes for item in inventory.items))
        self.assertEqual(inventory.removable_bytes, sum(item.size_bytes for item in inventory.removable_items))

        cancel = Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            inventory_storage(cancel, locations=self.locations)
        cancel.clear()

        def stop(value):
            if value:
                cancel.set()

        with self.assertRaises(Cancelled):
            inventory_storage(cancel, stop, locations=self.locations)

    def test_links_and_junctions_are_rejected_without_touching_external_sentinel(self):
        sentinel = self.root / "centinela"
        sentinel.mkdir()
        marker = sentinel / "no-borrar.txt"
        marker.write_text("centinela intacto", encoding="utf-8")
        linked_session = self.locations.temp / "mvs-vista-rapida-enlazada"
        linked_session.mkdir()
        (linked_session / SESSION_MARKER).write_text(json.dumps({"pid": 2_147_483_647}), encoding="utf-8")
        make_junction(linked_session / "enlace", sentinel)
        linked_backup = self.locations.components / "ffmpeg-respaldo-enlazado"
        linked_backup.mkdir()
        make_junction(linked_backup / "enlace", sentinel)

        inventory = self.inventory()
        by_path = {item.path: item for item in inventory.items}
        self.assertFalse(by_path[linked_session].removable)
        self.assertIn("enlace", by_path[linked_session].protection_reason)
        self.assertFalse(by_path[linked_backup].removable)
        self.assertIn("enlace", by_path[linked_backup].protection_reason)
        result = cleanup_selected(inventory, (linked_session, linked_backup), locations=self.locations)
        self.assertEqual(result.deleted, ())
        self.assertEqual(len(result.skipped), 2)
        self.assertTrue(linked_session.exists())
        self.assertTrue(linked_backup.exists())
        self.assertEqual(marker.read_text(encoding="utf-8"), "centinela intacto")

        forged = StorageItem(sentinel, self.locations.temp, StorageCategory.SESSION_TEMP, 0, 0,
                             "falso", True, fingerprint="0:0:0", is_directory=True)
        result = cleanup_selected(inventory, (forged,), locations=self.locations)
        self.assertEqual(result.deleted, ())
        self.assertIn("no pertenece", result.skipped[0][1])
        self.assertTrue(marker.exists())

    def test_active_session_or_cleanup_lock_protects_work(self):
        inventory = self.inventory()
        by_path = {item.path: item for item in inventory.items}
        result = cleanup_selected(inventory, (self.active,), locations=self.locations)
        self.assertEqual(result.deleted, ())
        self.assertTrue(self.active.exists())
        self.assertIn("Sesión activa", result.skipped[0][1])

        with component_lock("storage", "mantenimiento de espacio", root=self.locations.components):
            with self.assertRaisesRegex(MediaError, "Otra instancia"):
                cleanup_selected(inventory, (by_path[self.inactive],), locations=self.locations)
        self.assertTrue(self.inactive.exists())

        result = cleanup_selected(inventory, (by_path[self.inactive], by_path[self.locations.recovery / "recuperacion.mvs"]),
                                  locations=self.locations)
        self.assertEqual(result.deleted, (self.inactive,))
        self.assertFalse(self.inactive.exists())
        self.assertEqual(len(result.skipped), 1)
        self.assertTrue((self.locations.recovery / "recuperacion.mvs").is_file())
        self.assertTrue((self.locations.temp / "carpeta ajena" / "dato.bin").is_file())

    def test_cancellation_and_result_are_partial_and_respect_individual_models(self):
        second = self.make_session("mvs-vista-rapida-segunda", 2_147_483_647, b"segunda")
        inventory = self.inventory()
        by_path = {item.path: item for item in inventory.items}
        cancel = Event()
        progress = []

        def stop(value):
            progress.append(value)
            cancel.set()

        result = cleanup_selected(inventory, (by_path[self.inactive], by_path[second], by_path[self.local_model]),
                                  cancel, stop, locations=self.locations)
        self.assertIsInstance(result, CleanupResult)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.deleted, (self.inactive,))
        self.assertFalse(self.inactive.exists())
        self.assertTrue(second.exists())
        self.assertTrue(self.local_model.exists())
        self.assertEqual(progress, [33])

        result = cleanup_selected(inventory, (by_path[second], by_path[self.local_model]), locations=self.locations)
        self.assertFalse(result.cancelled)
        self.assertEqual(result.deleted, (second, self.local_model))
        self.assertFalse(second.exists())
        self.assertFalse(self.local_model.exists())
        self.assertTrue((self.locations.components / "ffmpeg-respaldo-anterior").is_dir())
