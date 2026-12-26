import contextlib
import hashlib
import io
import json
import sys
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QSettings

from mi_video_studio import models
from mi_video_studio.brand_dictionary import Rule, write_profiles
from mi_video_studio.edit_settings import ExportProfile, H264Encoder
from mi_video_studio.media import Cancelled, MediaError
from mi_video_studio.models import (MODEL_BUNDLE_FORMAT, MODEL_BUNDLE_MANIFEST, Model, ModelFile,
                                    check_model, export_models, import_models, plan_model_import)
from mi_video_studio.preferences_transfer import (EXCLUDED_PREFERENCES, PREFERENCES_FORMAT,
                                                  PREFERENCES_MANIFEST, export_preferences,
                                                  import_preferences, plan_preferences_import)
from mi_video_studio.subtitles import CaptionStyle


class ModelsOfflineTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-modelos-offline-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.good_profile = self.root / "perfil"
        self.receiver = self.root / "receptora"
        self.good_profile.mkdir()
        self.receiver.mkdir()
        self.current_profile = self.good_profile
        self.config = b'{"model": "prueba-offline"}'
        self.content = b"pesos validos del modelo"
        self.model = Model("Modelo offline", "MIT", "prueba/offline", "revision-1", (
            ModelFile("config.json", len(self.config), hashlib.sha256(self.config).hexdigest()),
            ModelFile("model.bin", len(self.content), hashlib.sha256(self.content).hexdigest()),
        ))
        self.enterContext(patch("mi_video_studio.models.components_root", side_effect=lambda: self.current_profile))
        self.enterContext(patch("mi_video_studio.component_catalog.components_root",
                                side_effect=lambda: self.current_profile))
        self.enterContext(patch.object(models, "MODEL_CATALOG", (self.model,)))

    def write_local(self, root=None, *, config=None, model=None):
        directory = (root or self.current_profile) / "models" / "offline" / "revision-1"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "config.json").write_bytes(self.config if config is None else config)
        (directory / "model.bin").write_bytes(self.content if model is None else model)
        return directory

    def export_bundle(self, name="paquete"):
        self.write_local()
        bundle = self.root / name
        export_models(bundle, (self.model,), Event(), lambda _: None)
        return bundle

    def test_export_manifest_has_no_personal_paths_and_import_verifies_roundtrip(self):
        local = self.write_local()
        (local / "sobrante.txt").write_bytes(b"no debe viajar")
        bundle = self.root / "modelos-para-llevar"
        export_models(bundle, (self.model,), Event(), lambda _: None)
        manifest_path = bundle / MODEL_BUNDLE_MANIFEST
        record = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual((record["format"], record["version"]), (MODEL_BUNDLE_FORMAT, 1))
        self.assertEqual(len(record["models"]), 1)
        entry = record["models"][0]
        self.assertEqual((entry["repo"], entry["revision"], entry["label"]),
                         (self.model.repo, self.model.revision, self.model.label))
        self.assertEqual({item["name"] for item in entry["files"]}, {"config.json", "model.bin"})
        self.assertEqual(sum(item["size"] for item in entry["files"]), len(self.config) + len(self.content))
        text = manifest_path.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("sobrante", text)
        self.assertNotIn(str(local), text)
        self.assertEqual((bundle / "archivos/offline/revision-1/model.bin").read_bytes(), self.content)

        self.current_profile = self.receiver
        plan = plan_model_import(bundle, Event(), lambda _: None)
        self.assertEqual(plan.bundle, bundle.resolve())
        self.assertEqual(len(plan.packages), 1)
        self.assertEqual(plan.install, (self.model,))
        self.assertEqual(plan.skipped, ())
        self.assertEqual(plan.total_bytes, len(self.config) + len(self.content))
        progress = []
        result = import_models(plan, Event(), progress.append)
        self.assertEqual(result.installed, (self.model.label,))
        self.assertEqual(result.skipped, ())
        self.assertEqual(progress[-1], 100)
        target = self.receiver / "models" / "offline" / "revision-1"
        self.assertEqual(check_model(self.model, Event()), target)
        self.assertEqual((target / "model.bin").read_bytes(), self.content)
        self.assertEqual(list((self.receiver / "models").glob(".mvs-importar-*")), [])
        self.assertEqual(list(target.parent.glob(".*.respaldo-*")), [])

        repeated = plan_model_import(bundle, Event(), lambda _: None)
        self.assertEqual(repeated.install, ())
        self.assertEqual(repeated.skipped, (self.model,))
        result = import_models(repeated, Event(), lambda _: None)
        self.assertEqual((result.installed, result.skipped), ((), (self.model.label,)))

    def test_tampered_manifest_or_files_are_rejected_before_touching_local_models(self):
        bundle = self.export_bundle()
        self.current_profile = self.receiver
        old = self.write_local(self.receiver, config=b"config anterior", model=b"!" * len(self.content))
        old_bytes = ((old / "config.json").read_bytes(), (old / "model.bin").read_bytes())
        model_file = bundle / "archivos/offline/revision-1/model.bin"
        original_bytes = model_file.read_bytes()
        model_file.write_bytes(b"X" * len(original_bytes))
        with self.assertRaisesRegex(MediaError, "huella"):
            plan_model_import(bundle, Event(), lambda _: None)
        model_file.write_bytes(original_bytes)

        (bundle / "extra.bin").write_bytes(b"no declarado")
        with self.assertRaisesRegex(MediaError, "no declarados"):
            plan_model_import(bundle, Event(), lambda _: None)
        (bundle / "extra.bin").unlink()

        manifest_path = bundle / MODEL_BUNDLE_MANIFEST
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["models"][0]["files"][1]["digest"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "catálogo confiable local"):
            plan_model_import(bundle, Event(), lambda _: None)

        manifest = json.loads((bundle / MODEL_BUNDLE_MANIFEST).read_text(encoding="utf-8"))
        manifest["models"][0]["files"][1]["digest"] = hashlib.sha256(self.content).hexdigest()
        manifest["models"][0]["files"][1]["path"] = "../model.bin"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "catálogo confiable local"):
            plan_model_import(bundle, Event(), lambda _: None)

        manifest = json.loads((bundle / MODEL_BUNDLE_MANIFEST).read_text(encoding="utf-8"))
        manifest["models"][0]["files"][1]["path"] = "archivos/offline/revision-1/model.bin"
        manifest["models"][0]["repo"] = "ajeno/modelo"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "catálogo local"):
            plan_model_import(bundle, Event(), lambda _: None)

        manifest["version"] = 2
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión incompatible"):
            plan_model_import(bundle, Event(), lambda _: None)
        self.assertEqual(((old / "config.json").read_bytes(), (old / "model.bin").read_bytes()), old_bytes)

    def test_failed_activation_restores_previous_local_model_and_cancel_export_cleans_up(self):
        bundle = self.export_bundle("paquete-rollback")
        self.current_profile = self.receiver
        old = self.write_local(self.receiver, config=self.config, model=b"!" * len(self.content))
        old_bytes = ((old / "config.json").read_bytes(), (old / "model.bin").read_bytes())
        plan = plan_model_import(bundle, Event(), lambda _: None)
        self.assertEqual(plan.install, (self.model,))
        rename = Path.rename

        def fail_activation(source, target):
            if source.parent.name.startswith(".mvs-importar-") and target.name == "revision-1":
                raise PermissionError("activación bloqueada en la prueba")
            return rename(source, target)

        with patch.object(Path, "rename", fail_activation):
            with self.assertRaises(PermissionError):
                import_models(plan, Event(), lambda _: None)
        self.assertEqual(((old / "config.json").read_bytes(), (old / "model.bin").read_bytes()), old_bytes)
        self.assertEqual(list(old.parent.glob(".*.respaldo-*")), [])
        self.assertEqual(list((self.receiver / "models").glob(".mvs-importar-*")), [])

        self.current_profile = self.good_profile
        cancel = Event()
        with self.assertRaises(Cancelled):
            export_models(self.root / "cancelado", (self.model,), cancel, lambda _: cancel.set())
        self.assertFalse((self.root / "cancelado").exists())
        self.assertEqual(list(self.root.glob(".mvs-modelos-export-*")), [])

    def test_import_checks_space_before_copying(self):
        bundle = self.export_bundle("paquete-espacio")
        self.current_profile = self.receiver
        plan = plan_model_import(bundle, Event(), lambda _: None)
        with patch("mi_video_studio.component_catalog.shutil.disk_usage",
                   return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(MediaError, "Espacio insuficiente"):
                import_models(plan, Event(), lambda _: None)
        self.assertFalse((self.receiver / "models").exists())


class PreferencesOfflineTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="mvs-preferencias-offline-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.sender = self.root / "emisor" / ".components" / "settings.ini"
        self.sender.parent.mkdir(parents=True)
        self.settings = QSettings(str(self.sender), QSettings.Format.IniFormat)
        self.style = CaptionStyle("Mi estilo", "Clásico", "Arial", 6.5, "#FFFFFF", 2, 2)
        self.brand = write_profiles({"Estudio": (Rule("Café", "Kafe"),)}, "Estudio")
        self.profiles = json.dumps({
            "Redes": asdict(ExportProfile("9:16", 720, 30, H264Encoder.QUICK_SYNC.value, 360, 640)),
            "Horizontal": asdict(ExportProfile("16:9", 1080, 25)),
        }, ensure_ascii=False)
        self.settings.setValue("captions/styles", json.dumps([self.style.to_record()], ensure_ascii=False))
        self.settings.setValue("captions/brandDictionaries", self.brand)
        self.settings.setValue("export/profiles", self.profiles)
        self.settings.setValue("assistant/enabled", True)
        self.settings.setValue("assistant/engine", "Ollama")
        self.settings.setValue("assistant/model", "qwen3:4b")
        self.settings.setValue("ffmpeg_folder", str(self.root / "Carpeta privada"))
        self.settings.setValue("projects/recent", [str(self.root / "proyecto.mvs")])
        self.settings.setValue("storage/exports", [str(self.root / "salida.mp4")])
        self.settings.setValue("library/recent_use", ["a" * 32])
        self.settings.setValue("library/favorites", ["b" * 32])
        self.settings.setValue("export_encoder", H264Encoder.QUICK_SYNC.value)
        self.settings.setValue("assistant/executable", str(self.root / "ollama.exe"))
        self.settings.setValue("workspace/timeline_sizes", [500, 300])
        self.settings.sync()

    def test_export_is_selective_hashed_and_roundtrips_without_touching_local_only_settings(self):
        bundle = self.root / "preferencias-mvs.json"
        self.assertEqual(export_preferences(self.settings, bundle, Event(), lambda _: None), bundle)
        raw = bundle.read_text(encoding="utf-8")
        manifest = json.loads(raw)
        self.assertEqual((manifest["format"], manifest["version"]), (PREFERENCES_FORMAT, 1))
        keys = [entry["key"] for entry in manifest["entries"]]
        self.assertEqual(set(keys), {"assistant/enabled", "assistant/engine", "assistant/model",
                                     "captions/brandDictionaries", "captions/styles", "export/profiles"})
        for excluded in EXCLUDED_PREFERENCES:
            self.assertNotIn(excluded, keys)
        self.assertNotIn(str(self.root), raw)
        self.assertNotIn("Carpeta privada", raw)
        self.assertNotIn("proyecto.mvs", raw)
        self.assertNotIn(H264Encoder.QUICK_SYNC.value, raw)
        for entry in manifest["entries"]:
            value = entry["value"]
            encoded = (b"true" if value else b"false") if entry["type"] == "bool" else value.encode("utf-8")
            self.assertEqual(entry["size"], len(encoded))
            self.assertEqual(entry["sha256"], hashlib.sha256(encoded).hexdigest())
        profiles_entry = next(entry for entry in manifest["entries"] if entry["key"] == "export/profiles")
        exported_profiles = json.loads(profiles_entry["value"])
        self.assertNotIn("encoder", exported_profiles["Redes"])
        self.assertEqual(exported_profiles["Redes"]["custom_width"], 360)

        receiver_path = self.root / "receptor" / ".components" / "settings.ini"
        receiver_path.parent.mkdir(parents=True)
        receiver = QSettings(str(receiver_path), QSettings.Format.IniFormat)
        receiver.setValue("captions/styles", json.dumps([CaptionStyle.from_base("Clásico").to_record()]))
        receiver.setValue("ffmpeg_folder", str(self.root / "Origen local"))
        receiver.setValue("projects/recent", [str(self.root / "otro.mvs")])
        receiver.setValue("storage/exports", [str(self.root / "otro.mp4")])
        receiver.setValue("export_encoder", H264Encoder.QUICK_SYNC.value)
        receiver.setValue("assistant/executable", str(self.root / "local" / "ollama.exe"))
        receiver.setValue("workspace/timeline_sizes", [450, 250])
        receiver.sync()
        original = receiver_path.read_bytes()

        plan = plan_preferences_import(bundle, Event(), lambda _: None)
        self.assertEqual(set(plan.keys), set(keys))
        self.assertGreater(plan.total_bytes, 0)
        result = import_preferences(plan, receiver, cancel=Event(), progress=lambda _: None)
        self.assertEqual(set(result.applied), set(keys))
        self.assertIsNotNone(result.backup)
        self.assertEqual(result.backup.read_bytes(), original)
        self.assertEqual(result.backup.parent, self.root / "receptor" / ".cache" / "preferences-backups")

        imported = QSettings(str(receiver_path), QSettings.Format.IniFormat)
        self.assertEqual(imported.value("captions/styles"), self.settings.value("captions/styles"))
        self.assertEqual(imported.value("captions/brandDictionaries"), self.brand)
        self.assertEqual(imported.value("assistant/enabled", False, bool), True)
        self.assertEqual(imported.value("assistant/engine"), "Ollama")
        self.assertEqual(imported.value("assistant/model"), "qwen3:4b")
        imported_profiles = json.loads(imported.value("export/profiles"))
        self.assertNotIn("encoder", imported_profiles["Redes"])
        self.assertEqual(imported_profiles["Horizontal"]["edge"], 1080)
        self.assertEqual(imported.value("ffmpeg_folder"), str(self.root / "Origen local"))
        self.assertEqual(imported.value("projects/recent"), [str(self.root / "otro.mvs")])
        self.assertEqual(imported.value("export_encoder"), H264Encoder.QUICK_SYNC.value)
        self.assertEqual(imported.value("assistant/executable"), str(self.root / "local" / "ollama.exe"))
        self.assertEqual(imported.value("workspace/timeline_sizes"), [450, 250])

    def test_tampered_preferences_and_backup_failure_leave_receiver_untouched(self):
        bundle = self.root / "preferencias.json"
        export_preferences(self.settings, bundle, Event(), lambda _: None)
        manifest = json.loads(bundle.read_text(encoding="utf-8"))
        receiver_path = self.root / "receptor2" / ".components" / "settings.ini"
        receiver_path.parent.mkdir(parents=True)
        receiver = QSettings(str(receiver_path), QSettings.Format.IniFormat)
        receiver.setValue("ffmpeg_folder", str(self.root / "local"))
        receiver.sync()
        original = receiver_path.read_bytes()

        tampered = json.loads(json.dumps(manifest))
        next(entry for entry in tampered["entries"] if entry["key"] == "assistant/model")["value"] = "otro"
        bundle.write_text(json.dumps(tampered), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "huellas"):
            plan_preferences_import(bundle, Event(), lambda _: None)

        tampered = json.loads(json.dumps(manifest))
        target_entry = next(entry for entry in tampered["entries"] if entry["key"] == "assistant/model")
        target_entry["value"] = "C:/Users/Ana/modelo"
        encoded = target_entry["value"].encode("utf-8")
        target_entry["size"], target_entry["sha256"] = len(encoded), hashlib.sha256(encoded).hexdigest()
        bundle.write_text(json.dumps(tampered), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "inválidas"):
            plan_preferences_import(bundle, Event(), lambda _: None)

        tampered = json.loads(json.dumps(manifest))
        tampered["entries"].append({"key": "ffmpeg_folder", "type": "string", "value": "x", "size": 1,
                                    "sha256": hashlib.sha256(b"x").hexdigest()})
        bundle.write_text(json.dumps(tampered), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "inválidas"):
            plan_preferences_import(bundle, Event(), lambda _: None)

        bundle.write_text(json.dumps(manifest), encoding="utf-8")
        plan = plan_preferences_import(bundle, Event(), lambda _: None)
        with patch("mi_video_studio.diagnostics.backup_preferences", side_effect=OSError("sin respaldo")):
            with self.assertRaisesRegex(MediaError, "respaldar"):
                import_preferences(plan, receiver, cancel=Event(), progress=lambda _: None)
        self.assertEqual(receiver_path.read_bytes(), original)
        self.assertFalse((self.root / "receptor2" / ".cache").exists())

    def test_maintenance_cli_exports_and_imports_preferences_with_confirmation(self):
        from scripts import maintenance

        bundle = self.root / "cli-preferencias.json"
        receiver_path = self.root / "cli-receptor" / "settings.ini"
        receiver_path.parent.mkdir(parents=True)
        receiver = QSettings(str(receiver_path), QSettings.Format.IniFormat)
        receiver.setValue("ffmpeg_folder", str(self.root / "ruta local"))
        receiver.sync()
        original = receiver_path.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(sys, "argv", ["maintenance.py", "exportar-preferencias", str(bundle),
                                            "--configuracion", str(self.sender)]):
                self.assertEqual(maintenance.main(), 0)
        self.assertTrue(bundle.is_file())
        self.assertIn("exportadas", output.getvalue())

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(sys, "argv", ["maintenance.py", "importar-preferencias", str(bundle),
                                            "--configuracion", str(receiver_path)]):
                self.assertEqual(maintenance.main(), 0)
        self.assertIn("--confirmar", output.getvalue())
        self.assertEqual(receiver_path.read_bytes(), original)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(sys, "argv", ["maintenance.py", "importar-preferencias", str(bundle),
                                            "--configuracion", str(receiver_path), "--confirmar"]):
                self.assertEqual(maintenance.main(), 0)
        self.assertIn("Aplicadas:", output.getvalue())
        self.assertIn("respaldo:", output.getvalue())
        self.assertEqual(QSettings(str(receiver_path), QSettings.Format.IniFormat).value("assistant/model"),
                         "qwen3:4b")


if __name__ == "__main__":
    unittest.main()
