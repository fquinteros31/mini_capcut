"""Base de pruebas Qt con perfil, configuración, biblioteca, recuperación y caché propios."""

import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class QtWindowTestCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self._qt_profile = TemporaryDirectory(prefix="mvs-qt-profile-")
        self.addCleanup(self._qt_profile.cleanup)
        root = Path(self._qt_profile.name).resolve()
        self.qt_root = root
        self.qt_components = root / ".components"
        self.qt_components.mkdir(parents=True)
        self.qt_settings = self.qt_components / "settings.ini"
        self.qt_library = root / ".library"
        self.qt_recovery = root / ".cache" / "recovery"
        self.qt_backgrounds = root / ".cache" / "backgrounds"
        self.qt_derived = root / ".derived"
        self.qt_brand = root / ".brand"
        stack = ExitStack()
        self.addCleanup(stack.close)
        for patcher in (
            patch("mi_video_studio.ui.main_window.components_root", return_value=self.qt_components),
            patch("mi_video_studio.ui.project_menu.components_root", return_value=self.qt_components),
            patch("mi_video_studio.ui.project_menu.background_cache", return_value=self.qt_backgrounds),
            patch("mi_video_studio.component_catalog.components_root", return_value=self.qt_components),
            patch("mi_video_studio.diagnostics.components_root", return_value=self.qt_components),
            patch("mi_video_studio.local_updates.components_root", return_value=self.qt_components),
            patch("mi_video_studio.preferences_transfer.components_root", return_value=self.qt_components),
            patch("mi_video_studio.ui.transfer_dialog.components_root", return_value=self.qt_components),
            patch("mi_video_studio.ui.model_folders.components_root", return_value=self.qt_components),
            patch("mi_video_studio.storage_maintenance.components_root", return_value=self.qt_components),
            patch("mi_video_studio.storage_maintenance.default_temp_root", return_value=root / "temp"),
            patch("mi_video_studio.models.components_root", return_value=self.qt_components),
            patch("mi_video_studio.ai_runtime.components_root", return_value=self.qt_components),
            patch("mi_video_studio.library.library_root", return_value=self.qt_library),
            patch("mi_video_studio.ai_runtime.background_cache", return_value=self.qt_backgrounds),
            patch("mi_video_studio.ai_runtime.derived_media_root", return_value=self.qt_derived),
            patch("mi_video_studio.brand_profiles.brand_root", return_value=self.qt_brand),
        ):
            stack.enter_context(patcher)

    def fake_tools(self, folder="herramientas"):
        from mi_video_studio.media import Tools

        path = self.qt_root / folder
        path.mkdir(parents=True, exist_ok=True)
        ffmpeg, ffprobe = path / "ffmpeg.exe", path / "ffprobe.exe"
        if not ffmpeg.exists():
            ffmpeg.write_bytes(b"ffmpeg de prueba")
        if not ffprobe.exists():
            ffprobe.write_bytes(b"ffprobe de prueba")
        return Tools(ffmpeg, ffprobe)
