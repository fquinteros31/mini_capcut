from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QPushButton

from ..projects import MAX_MARKER_LABEL, Marker
from ..subtitles import format_time


class TimelineMarkers(QPushButton):
    def __init__(self, window):
        super().__init__("Marcadores")
        self.window = window
        self.timeline = window.timeline
        self.setToolTip("Guarda puntos de la línea de tiempo. Pulsa M con la línea de tiempo activa.")
        self.entries = QMenu(self)
        self.entries.aboutToShow.connect(self._populate)
        self.setMenu(self.entries)

    def _populate(self):
        self.entries.clear()
        self.entries.addAction("Añadir en el cabezal…", lambda: self.add_at(self.timeline.time))
        if self.timeline.markers:
            self.entries.addSeparator()
        for marker in self.timeline.markers:
            text = f"{format_time(marker.seconds)} · {marker.label}"
            if not self._within_montage(marker):
                text += " · Fuera del montaje"
            self._marker_actions(self.entries.addMenu(text.replace("&", "&&")), marker)

    def open_at(self, marker, position, anchor):
        menu = QMenu(self)
        if marker is None:
            menu.addAction("Añadir marcador aquí…", lambda: self.add_at(position))
        else:
            menu.addSection(marker.label.replace("&", "&&"))
            self._marker_actions(menu, marker)
        menu.exec(anchor)
        menu.deleteLater()

    def _marker_actions(self, menu, marker):
        go = menu.addAction("Ir al marcador", lambda: self.go_to(marker))
        go.setEnabled(self._within_montage(marker))
        menu.addAction("Cambiar nombre…", lambda: self._rename(marker))
        menu.addAction("Quitar marcador", lambda: self._remove(marker))

    def _within_montage(self, marker):
        return marker.time_ms <= round(self.timeline.duration * 1000)

    def go_to(self, marker):
        if self.timeline.can_edit and self._within_montage(marker):
            self.window.seek_timeline(min(marker.seconds, self.timeline.duration))

    def add_at(self, position):
        if not self.timeline.can_edit or not self.timeline.duration:
            return
        time_ms = round(max(0, min(position, self.timeline.duration)) * 1000)
        previous = next((marker for marker in self.timeline.markers if marker.time_ms == time_ms), None)
        if previous is not None:
            self._rename(previous)
            return
        marker = self._ask(time_ms, f"Marcador {len(self.timeline.markers) + 1}")
        if marker is not None:
            self._commit((*self.timeline.markers, marker))

    def _rename(self, marker):
        revised = self._ask(marker.time_ms, marker.label)
        if revised is not None and revised != marker:
            self._commit(tuple(revised if item == marker else item for item in self.timeline.markers))

    def _remove(self, marker):
        self._commit(tuple(item for item in self.timeline.markers if item != marker))

    def _ask(self, time_ms, default):
        text, accepted = QInputDialog.getText(
            self.window, "Marcador de tiempo", f"Nombre para {format_time(time_ms / 1000)}",
            text=default)
        if not accepted:
            return None
        try:
            return Marker(time_ms, text.strip())
        except ValueError:
            QMessageBox.warning(self.window, "Marcador de tiempo",
                                f"Escribe un nombre de hasta {MAX_MARKER_LABEL} caracteres en una línea.")
            return None

    def _commit(self, markers):
        if not self.timeline.can_edit or markers == self.timeline.markers:
            return
        self.window.project_menu.record_history()
        self.timeline.set_markers(sorted(markers, key=lambda marker: marker.time_ms))
        self.window.project_menu.changed()
