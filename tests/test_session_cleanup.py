import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from mi_video_studio.session_cleanup import TemporarySession, log_cleanup_failure


class SessionCleanupTests(unittest.TestCase):
    def test_locked_session_reports_error_and_removes_after_release(self):
        session = TemporarySession(prefix="mvs-limpieza-")
        path = session.path
        try:
            with patch("mi_video_studio.session_cleanup.shutil.rmtree",
                       side_effect=PermissionError("El archivo está en uso")):
                error = session.cleanup()
            self.assertIsInstance(error, PermissionError)
            self.assertTrue(path.exists())
            self.assertIsNone(session.cleanup())
            self.assertFalse(path.exists())
            self.assertIsNone(session.cleanup())
        finally:
            if path.exists():
                shutil.rmtree(path)

    def test_cleanup_failure_is_logged_with_path_and_error(self):
        path = Path("carpeta-temporal-de-prueba")
        with self.assertLogs("mi_video_studio.session_cleanup", level="WARNING") as logs:
            log_cleanup_failure(path, PermissionError("archivo retenido"))
        self.assertIn("No se pudo retirar la carpeta temporal", logs.output[0])
        self.assertIn(str(path), logs.output[0])
        self.assertIn("archivo retenido", logs.output[0])


if __name__ == "__main__":
    unittest.main()
