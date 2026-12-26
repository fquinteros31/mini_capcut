from PySide6.QtCore import QEvent, QSize
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QSizePolicy, QWidget


class OverflowRow(QWidget):
    """Mueve controles secundarios al menú cuando su ancho real supera la fila."""

    def __init__(self, leading, optional, trailing=(), *, label="Más", extra=None):
        super().__init__()
        self.leading = tuple(leading)
        self.optional = tuple(optional)
        self.trailing = tuple(trailing)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for widget in (*self.leading, *self.optional):
            row.addWidget(widget)
        self.more = QPushButton(label)
        self.more.setAccessibleName(label)
        self.menu = QMenu(self.more)
        self.more.setMenu(self.menu)
        row.addWidget(self.more)
        row.addStretch(1)
        for widget in self.trailing:
            row.addWidget(widget)
        self.entries = []
        for control in self.optional:
            submenu = control.menu()
            if submenu is not None:
                submenu.setTitle(control.text())
                action = self.menu.addMenu(submenu)
            else:
                action = self.menu.addAction(control.text(), control.click)
            self.entries.append((control, action))
        self.extra = extra
        if extra is not None:
            self.menu.addAction(*extra)
        self.menu.aboutToShow.connect(self._sync_actions)
        self.compact = False

    def _required(self, widgets):
        return (sum(w.sizeHint().width() for w in widgets) + self.layout().spacing() * (len(widgets) - 1))

    def minimumSizeHint(self):
        controls = (*self.leading, self.more, *self.trailing)
        return QSize(self._required(controls), max(w.minimumSizeHint().height() for w in controls))

    def _fit(self):
        full = (*self.leading, *self.optional, *self.trailing)
        if self.extra is not None:
            full = (*full, self.more)
        self.compact = self.width() < self._required(full)
        for control, action in self.entries:
            control.setVisible(not self.compact)
            action.setVisible(self.compact)
        self.more.setVisible(self.compact or self.extra is not None)

    def _sync_actions(self):
        for control, action in self.entries:
            action.setEnabled(control.isEnabled())
            action.setText(control.text())
            action.setToolTip(control.toolTip())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, "entries") and hasattr(self, "extra"):
            self._fit()
        return super().event(event)
