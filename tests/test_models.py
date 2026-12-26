import hashlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.media import Cancelled, MediaError
from mi_video_studio.models import (Model, ModelFile, check_model, install_model,
                                    set_shared_models_folder, shared_models_folder)


class SharedModelTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-modelos-compartidos-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.profile = root / "perfil"
        self.portable = root / "portable anterior"
        self.shared = self.portable / "datos" / "components" / "models"
        self.content = b"modelo valido"
        digest = hashlib.sha256(self.content).hexdigest()
        self.model = Model("Whisper prueba", "MIT", "prueba/modelo", "revision",
                           (ModelFile("model.bin", len(self.content), digest),))
        self.external = self.shared / "modelo" / "revision" / "model.bin"
        self.external.parent.mkdir(parents=True)
        self.external.write_bytes(self.content)
        self.enterContext(patch("mi_video_studio.models.components_root", return_value=self.profile))
        self.enterContext(patch("mi_video_studio.component_catalog.components_root", return_value=self.profile))
        self.enterContext(patch("mi_video_studio.models.SPEECH_MODELS", (self.model,)))

    def test_reuses_existing_revision_without_copying_or_downloading(self):
        set_shared_models_folder(self.portable)
        self.assertEqual(shared_models_folder(), self.shared)
        self.assertEqual(self.model.available_directory(), self.external.parent)
        with patch("mi_video_studio.models.urlopen") as download:
            install_model(self.model, Event(), lambda _: None)
            download.assert_not_called()
        self.assertFalse((self.profile / "models").exists())
        self.assertEqual(check_model(self.model, Event()), self.external.parent)
        with self.assertRaises(MediaError):
            set_shared_models_folder(self.profile / "missing")
        self.assertEqual(shared_models_folder(), self.shared)
        set_shared_models_folder(None)
        self.assertFalse(self.model.available())
        self.assertEqual(self.external.read_bytes(), self.content)

    def test_falls_back_to_verified_copy_and_repairs_in_local_profile(self):
        set_shared_models_folder(self.shared)
        local = self.model.directory / "model.bin"
        local.parent.mkdir(parents=True)
        damaged = b"!" * len(self.content)
        local.write_bytes(damaged)
        self.assertEqual(check_model(self.model, Event()), self.external.parent)

        self.external.write_bytes(damaged)
        with patch("mi_video_studio.models.urlopen", return_value=io.BytesIO(self.content)) as download:
            install_model(self.model, Event(), lambda _: None)
            download.assert_called_once()
        self.assertEqual(check_model(self.model, Event()), local.parent)
        self.assertEqual(self.external.read_bytes(), damaged)
        cancel = Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            check_model(self.model, cancel)


class CatalogAndRepairTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-catalogo-modelos-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.profile = self.root / "perfil"
        self.profile.mkdir()
        self.shared = self.root / "compartida"
        self.config = b'{"model": "prueba"}'
        self.content = b"modelo valido"
        self.model = Model("Modelo prueba", "MIT", "prueba/modelo", "revision-1",
                           (ModelFile("config.json", len(self.config), hashlib.sha256(self.config).hexdigest()),
                            ModelFile("model.bin", len(self.content), hashlib.sha256(self.content).hexdigest())))
        self.enterContext(patch("mi_video_studio.models.components_root", return_value=self.profile))
        self.enterContext(patch("mi_video_studio.component_catalog.components_root", return_value=self.profile))
        self.enterContext(patch("mi_video_studio.models.SPEECH_MODELS", (self.model,)))

    def write_local(self, *, config=None, model=None):
        directory = self.model.directory
        directory.mkdir(parents=True, exist_ok=True)
        if config is not None:
            (directory / "config.json").write_bytes(config)
        if model is not None:
            (directory / "model.bin").write_bytes(model)
        return directory

    def test_inventory_distinguishes_states_and_records_last_test(self):
        from mi_video_studio.component_catalog import (ComponentStatus, component_for_model, component_in_use,
                                                       component_lock, inspect_component, record_result, state_path)

        from mi_video_studio.component_catalog import get_component

        spec = component_for_model(self.model)
        self.assertEqual((spec.category, spec.version, spec.license), ("Modelo local", "revision-1", "MIT"))
        self.assertTrue(spec.capabilities)
        self.assertTrue(spec.actions)
        self.assertEqual(spec.required_bytes, len(self.config) + len(self.content))
        whisper = get_component("whisper")
        self.assertEqual((whisper.category, whisper.license), ("Voz", "MIT"))
        self.assertTrue(whisper.version and whisper.capabilities and whisper.actions)
        item = inspect_component(spec)
        self.assertEqual(item.status, ComponentStatus.MISSING)
        self.assertFalse(item.ready)
        self.assertIsNone(item.last_test_at)

        local = self.write_local(config=self.config)
        item = inspect_component(spec)
        self.assertEqual((item.status, item.location, item.ready), (ComponentStatus.INCOMPLETE, local, False))
        self.assertEqual(item.label, "Incompleto")

        (local / "model.bin").write_bytes(self.content)
        item = inspect_component(spec)
        self.assertEqual((item.status, item.ready), (ComponentStatus.DETECTED, True))
        self.assertEqual(item.label, "Detectado por tamaño")
        self.assertIsNone(item.last_test_at)

        record_result(spec, ComponentStatus.VERIFIED, "Huellas correctas", location=local)
        self.assertTrue(state_path().is_file())
        item = inspect_component(spec)
        self.assertEqual((item.status, item.last_status), (ComponentStatus.VERIFIED, ComponentStatus.VERIFIED))
        self.assertEqual(item.last_message, "Huellas correctas")
        self.assertTrue(item.last_test_at)

        (local / "model.bin").write_bytes(b"!" * len(self.content))
        item = inspect_component(spec)
        self.assertEqual(item.status, ComponentStatus.DETECTED)
        self.assertEqual(item.last_status, ComponentStatus.VERIFIED)
        with self.assertRaises(MediaError):
            check_model(self.model, Event())
        record_result(spec, ComponentStatus.DAMAGED, "Huella alterada", location=local)
        item = inspect_component(spec)
        self.assertEqual((item.status, item.ready, item.label), (ComponentStatus.DAMAGED, False, "Dañado"))
        self.assertEqual(item.last_status, ComponentStatus.DAMAGED)
        self.assertIn("Huella alterada", item.last_message)

        with component_lock(spec.key, self.model.label, root=self.profile):
            item = inspect_component(spec)
            self.assertEqual((item.status, item.in_use, item.label), (ComponentStatus.IN_USE, True, "En uso"))
            self.assertTrue(component_in_use(spec.key, root=self.profile))
        self.assertFalse(component_in_use(spec.key, root=self.profile))

        shared = self.shared / "modelo" / self.model.revision
        shared.mkdir(parents=True)
        (shared / "config.json").write_bytes(self.config)
        (shared / "model.bin").write_bytes(self.content)
        set_shared_models_folder(self.shared)
        item = inspect_component(spec)
        self.assertEqual(item.location, shared)
        self.assertTrue(item.linked)
        self.assertEqual(item.status, ComponentStatus.DETECTED)

    def test_install_stages_complete_set_verifies_and_reuses_offline(self):
        from mi_video_studio.component_catalog import ComponentStatus, component_for_model, inspect_component

        local = self.write_local(config=self.config, model=b"!" * len(self.content))
        old = ((local / "config.json").read_bytes(), (local / "model.bin").read_bytes())
        downloads, progress_seen = [], []

        def download(url, timeout=25):
            downloads.append(url)
            return io.BytesIO(self.content)

        def progress(value):
            progress_seen.append(value)
            if value < 100:
                self.assertEqual(((local / "config.json").read_bytes(),
                                  (local / "model.bin").read_bytes()), old)
                self.assertFalse(list(local.glob("*.part")))

        with patch("mi_video_studio.models.urlopen", side_effect=download):
            self.assertEqual(install_model(self.model, Event(), progress), self.model.label)
        self.assertEqual(len(downloads), 1)
        self.assertIn("model.bin", downloads[0])
        self.assertNotIn("config.json", downloads[0])
        self.assertEqual((local / "model.bin").read_bytes(), self.content)
        self.assertEqual(check_model(self.model, Event()), local)
        self.assertEqual(progress_seen[-1], 100)
        parent = self.model.directory.parent
        self.assertFalse(list(parent.glob(".mvs-modelo-*")))
        self.assertFalse(list(parent.glob(".*.respaldo-*")))
        item = inspect_component(component_for_model(self.model))
        self.assertEqual(item.status, ComponentStatus.VERIFIED)
        self.assertTrue(item.last_test_at)

        with patch("mi_video_studio.models.urlopen", side_effect=AssertionError("No debe usar la red")):
            self.assertEqual(install_model(self.model, Event(), lambda _: None), self.model.label)
        self.assertEqual(check_model(self.model, Event()), local)

    def test_interrupted_download_leaves_previous_set_and_no_partials(self):
        local = self.write_local(config=self.config, model=b"!" * len(self.content))
        old = ((local / "config.json").read_bytes(), (local / "model.bin").read_bytes())
        with patch("mi_video_studio.models.urlopen", return_value=io.BytesIO(self.content[:-3])):
            with self.assertRaisesRegex(MediaError, "huella publicada"):
                install_model(self.model, Event(), lambda _: None)
        self.assertEqual(((local / "config.json").read_bytes(), (local / "model.bin").read_bytes()), old)
        self.assertEqual(list(local.glob("*.part")), [])
        parent = self.model.directory.parent
        self.assertEqual(list(parent.glob(".mvs-modelo-*")), [])
        self.assertEqual(list(parent.glob(".*.respaldo-*")), [])

    def test_minimal_test_or_activation_failure_rolls_back_previous_set(self):
        from mi_video_studio.component_catalog import component_for_model

        local = self.write_local(config=self.config, model=b"!" * len(self.content))
        old = ((local / "config.json").read_bytes(), (local / "model.bin").read_bytes())
        parent = self.model.directory.parent

        def download(url, timeout=25):
            return io.BytesIO(self.content)

        with patch("mi_video_studio.models.urlopen", side_effect=download), \
                patch("mi_video_studio.component_catalog.minimal_model_test",
                      side_effect=MediaError("La prueba mínima falló")):
            with self.assertRaisesRegex(MediaError, "prueba mínima"):
                install_model(self.model, Event(), lambda _: None)
        self.assertEqual(((local / "config.json").read_bytes(), (local / "model.bin").read_bytes()), old)
        self.assertEqual(list(parent.glob(".mvs-modelo-*")), [])
        self.assertEqual(list(parent.glob(".*.respaldo-*")), [])

        rename = Path.rename

        def fail_activation(source, target):
            if source.name == "conjunto":
                raise PermissionError("Activación bloqueada")
            return rename(source, target)

        with patch("mi_video_studio.models.urlopen", side_effect=download), \
                patch.object(Path, "rename", fail_activation):
            with self.assertRaises(PermissionError):
                install_model(self.model, Event(), lambda _: None)
        self.assertEqual(((local / "config.json").read_bytes(), (local / "model.bin").read_bytes()), old)
        self.assertEqual(list(parent.glob(".mvs-modelo-*")), [])
        self.assertEqual(list(parent.glob(".*.respaldo-*")), [])
        self.assertNotEqual(component_for_model(self.model).key, "")

    def test_install_checks_space_and_rejects_concurrent_repair(self):
        from types import SimpleNamespace

        from mi_video_studio.component_catalog import component_for_model, component_lock

        local = self.write_local(config=self.config, model=b"!" * len(self.content))
        old = (local / "model.bin").read_bytes()
        with patch("mi_video_studio.component_catalog.shutil.disk_usage",
                   return_value=SimpleNamespace(free=10)), \
                patch("mi_video_studio.models.urlopen",
                      side_effect=AssertionError("No debe descargar sin espacio")):
            with self.assertRaisesRegex(MediaError, "Espacio insuficiente"):
                install_model(self.model, Event(), lambda _: None)
        self.assertEqual((local / "model.bin").read_bytes(), old)
        spec = component_for_model(self.model)
        with component_lock(spec.key, self.model.label, root=self.profile), \
                patch("mi_video_studio.models.urlopen",
                      side_effect=AssertionError("No debe descargar en paralelo")):
            with self.assertRaisesRegex(MediaError, "Otra instancia"):
                install_model(self.model, Event(), lambda _: None)
        self.assertEqual((local / "model.bin").read_bytes(), old)


class AIRuntimeInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-catalogo-ia-")
        self.addCleanup(temporary.cleanup)
        self.profile = Path(temporary.name).resolve()
        self.enterContext(patch("mi_video_studio.ai_runtime.components_root", return_value=self.profile))
        self.enterContext(patch("mi_video_studio.component_catalog.components_root", return_value=self.profile))

    def test_frozen_distribution_never_invokes_pip(self):
        from mi_video_studio.ai_runtime import install_ai

        with patch.object(sys, "frozen", True, create=True), \
                patch("mi_video_studio.ai_runtime.capture",
                      side_effect=AssertionError("No debe ejecutar pip en el paquete distribuido")):
            with self.assertRaisesRegex(MediaError, "entorno de IA externo"):
                install_ai(Event(), lambda _: None)

    def test_install_checks_space_and_lock_before_pip(self):
        from types import SimpleNamespace

        from mi_video_studio.ai_runtime import install_ai
        from mi_video_studio.component_catalog import component_lock

        with patch.object(sys, "frozen", False, create=True), \
                patch("mi_video_studio.ai_runtime.capture",
                      side_effect=AssertionError("No debe ejecutar pip sin espacio")), \
                patch("mi_video_studio.component_catalog.shutil.disk_usage",
                      return_value=SimpleNamespace(free=10)):
            with self.assertRaisesRegex(MediaError, "Espacio insuficiente"):
                install_ai(Event(), lambda _: None)
        with patch.object(sys, "frozen", False, create=True), \
                patch("mi_video_studio.ai_runtime.capture",
                      side_effect=AssertionError("No debe ejecutar pip en paralelo")), \
                component_lock("ia", "Motor de IA local", root=self.profile):
            with self.assertRaisesRegex(MediaError, "Otra instancia"):
                install_ai(Event(), lambda _: None)
