import sys

from . import APP_NAME


def main():
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
    except ModuleNotFoundError as error:
        if error.name == "PySide6":
            raise SystemExit("Falta PySide6. Instala requirements.txt en el entorno del proyecto.") from error
        raise

    from .ui.main_window import MainWindow
    from .ui.setup_dialog import SetupDialog, component_status
    from .ui.theme import STYLESHEET

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    window = MainWindow()
    if not all(component_status(window.tools).values()):
        if not SetupDialog(window).exec():
            return 0
        window._controls()
        window.statusBar().showMessage("Listo")
    window.show()
    QTimer.singleShot(0, window.project_menu.offer_recovery)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
