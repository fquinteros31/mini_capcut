import sys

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
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
    except ModuleNotFoundError as error:
        if error.name == "PySide6":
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
        return 0
    window.show()
    QTimer.singleShot(0, window.project_menu.offer_recovery)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
