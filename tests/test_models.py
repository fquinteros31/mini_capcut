import hashlib
import io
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
