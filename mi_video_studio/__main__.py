import sys
from time import monotonic

from . import APP_NAME


def startup(window):
    from .ui.setup_dialog import SetupDialog, component_status

    if all(component_status(window.tools).values()):
        return True
    setup = SetupDialog(window)
    if not setup.exec():
        return False
    window._controls()
    if setup.basic_mode:
        window.statusBar().showMessage("Editor abierto sin funciones de IA. Prepara los componentes cuando las necesites.")
    else:
        window.statusBar().showMessage("Listo")
    return True


def main():
    from .diagnostics import close_logging, configure_logging, record_event

    started = monotonic()
    configure_logging()
    try:
        from .local_updates import recover_pending_update
        from .media import components_root

        recovered = recover_pending_update(components_root().parent)
        if recovered:
            record_event("actualización", 0.0, "ok",
                         "Se restauró la versión anterior tras interrumpir una actualización.")
    except Exception as recovery_error:
        record_event("actualización", 0.0, "error",
                     f"No se pudo recuperar una actualización pendiente: {recovery_error}")

    def failed(error):
        record_event("arranque", monotonic() - started, "error", f"{type(error).__name__}: {error}")
        close_logging()

    try:
        try:
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QApplication
        except ModuleNotFoundError as error:
            if error.name == "PySide6":
                failed(error)
                raise SystemExit("Falta PySide6. Instala requirements.txt en el entorno del proyecto.") from error
            raise
        from .ui.main_window import MainWindow
        from .ui.theme import STYLESHEET

        app = QApplication(sys.argv)
        app.setApplicationName(APP_NAME)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        window = MainWindow()
        if not startup(window):
            record_event("arranque", monotonic() - started, "cancelado",
                         "Preparación inicial cancelada por el usuario.")
            close_logging()
            return 0
        window.show()
        QTimer.singleShot(0, window.project_menu.offer_recovery)
        record_event("arranque", monotonic() - started, "ok", "Ventana principal lista.")
        app.aboutToQuit.connect(
            lambda: (record_event("cierre", monotonic() - started, "ok"), close_logging()))
        return app.exec()
    except Exception as error:
        failed(error)
        raise


if __name__ == "__main__":
    sys.exit(main())
