"""Ejecuta una tarea a la vez. El trabajo de medios nunca corre en el hilo de la UI."""

import logging
from threading import Event, Thread

from PySide6.QtCore import QObject, Qt, Signal, Slot

from ..media import Cancelled


class Jobs(QObject):
    progress = Signal(int)
    status = Signal(str)
    finished = Signal(object, object)
    _completed = Signal(object, object, object)
    _progress = Signal(object, int)
    _status = Signal(object, str)

    def __init__(self, parent, *, discard_cancelled=False):
        super().__init__(parent)
        self._cancel = None
        self._discard_cancelled = discard_cancelled
        self._completed.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._progress.connect(self._deliver_progress, Qt.ConnectionType.QueuedConnection)
        self._status.connect(self._deliver_status, Qt.ConnectionType.QueuedConnection)

    @property
    def cancel(self):
        return self._cancel

    def start(self, action):
        if self.cancel is not None:
            return False
        self._cancel = Event()
        try:
            Thread(target=self._run, args=(action, self.cancel), daemon=True).start()
        except RuntimeError as error:
            self._completed.emit(self.cancel, None, error)
        return True

    def report_status(self, cancel, message):
        self._status.emit(cancel, message)

    def _run(self, action, cancel):
        try:
            result = action(cancel, lambda value: self._progress.emit(cancel, value))
        except Cancelled as error:
            self._completed.emit(cancel, None, error)
        except Exception as error:
            logging.exception("Error en el trabajo de edición")
            self._completed.emit(cancel, None, error)
        else:
            self._completed.emit(cancel, result, None)

    @Slot(object, int)
    def _deliver_progress(self, cancel, value):
        if cancel is self.cancel and not cancel.is_set():
            self.progress.emit(value)

    @Slot(object, str)
    def _deliver_status(self, cancel, message):
        if cancel is self.cancel and not cancel.is_set():
            self.status.emit(message)

    @Slot(object, object, object)
    def _deliver(self, cancel, result, error):
        if cancel is self.cancel:
            self._cancel = None
            if self._discard_cancelled and cancel.is_set():
                error = Cancelled("Operación cancelada.")
            self.finished.emit(result, error)
