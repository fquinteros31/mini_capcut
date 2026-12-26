"""Carpetas temporales de sesión con retiro verificable."""

import logging
import shutil
from pathlib import Path
from tempfile import mkdtemp

LOG = logging.getLogger(__name__)
RETRY_SECONDS = 2.0
RETRY_INTERVAL_MS = 40


class TemporarySession:
    """Directorio temporal cuya limpieza no oculta errores de Windows."""

    def __init__(self, prefix):
        self.path = Path(mkdtemp(prefix=prefix))

    @property
    def name(self):
        return str(self.path)

    def cleanup(self):
        try:
            shutil.rmtree(self.path)
        except FileNotFoundError:
            return None
        except OSError as error:
            return error
        return None if not self.path.exists() else OSError("La carpeta temporal sigue presente.")


def log_cleanup_failure(path, error):
    LOG.warning("No se pudo retirar la carpeta temporal %s: %s", path, error)
