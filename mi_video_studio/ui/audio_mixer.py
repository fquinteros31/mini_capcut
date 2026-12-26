"""Ajuste manual de la mezcla con escucha del borrador."""

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from ..audio_tracks import audio_track_name
from ..export_review import active_audio
from ..sequence import clip_at, montage
from ..subtitles import format_time
from .caption_audio import CaptionAudioPreview
from .dialogs import apply_buttons
from .inspector import percent, seconds


class Level(QWidget):
    changed = Signal()

    def __init__(self, label, entries):
        super().__init__()
        self.entries = dict(entries)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 3, 0, 4)
        self.choice = QComboBox()
        self.choice.setAccessibleName(label)
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for index, (name, _) in self.entries.items():
            self.choice.addItem(name, index)
        layout.addWidget(QLabel(label), 0, 0)
        if len(self.entries) == 1:
            name = QLabel(self.choice.currentText())
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setWordWrap(True)
            name.setMinimumWidth(0)
            layout.addWidget(name, 0, 1, 1, 3)
        else:
            layout.addWidget(self.choice, 0, 1, 1, 3)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 200)
        self.slider.setAccessibleName(f"Volumen de {label}")
        self.volume = percent(100, maximum=200)
        self.volume.setAccessibleName(f"Porcentaje de {label}")
        self.mute = QCheckBox("Silenciar")
        self.mute.setAccessibleName(f"Silenciar {label}")
        self.reset = QPushButton("100 %")
        self.reset.setToolTip("Restablecer el volumen al 100 %")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(lambda: self.volume.setValue(100))
        layout.addWidget(self.mute, 1, 0)
        layout.addWidget(self.slider, 1, 1)
        layout.addWidget(self.volume, 1, 2)
        layout.addWidget(self.reset, 1, 3)
        layout.setColumnStretch(1, 1)
        self.slider.valueChanged.connect(self.volume.setValue)
        self.volume.valueChanged.connect(self.slider.setValue)
        self.volume.valueChanged.connect(self._change)
        self.mute.toggled.connect(self._change)
        self.choice.currentIndexChanged.connect(self._show)
        self._show()

    def _show(self):
        name, item = self.entries[self.choice.currentData()]
        self.choice.setToolTip(name)
        with QSignalBlocker(self.volume), QSignalBlocker(self.mute), QSignalBlocker(self.slider):
            self.volume.setValue(item.volume)
            self.slider.setValue(item.volume)
            self.mute.setChecked(getattr(item, "muted", False))
        self.mute.setVisible(hasattr(item, "muted"))
        self._enable(item)

    def _enable(self, item):
        locked = getattr(item, "locked", False)
        self.mute.setEnabled(not locked)
        for widget in (self.slider, self.volume, self.reset):
            widget.setEnabled(not locked and not self.mute.isChecked())

    def _change(self):
        key = self.choice.currentData()
        name, item = self.entries[key]
        changes = {"volume": self.volume.value()}
        if hasattr(item, "muted"):
            changes["muted"] = self.mute.isChecked()
        self.entries[key] = name, replace(item, **changes)
        self._enable(item)
        self.changed.emit()

    def apply_to(self, items):
        return tuple(self.entries[i][1] if i in self.entries else item for i, item in enumerate(items))


class AudioMixer(QDialog):
    def __init__(self, parent, tools, edit, position):
        super().__init__(parent)
        self.setWindowTitle("Mezclador de audio")
        self.resize(600, 510)
        self.original = self.edit = edit
        self.closing = None
        layout = QVBoxLayout(self)
        help_text = QLabel("Ajusta cada pista de audio completa y cada video por separado. "
                           "Escucha el resultado y pulsa Aplicar para cambiar el montaje.")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        rows = QVBoxLayout(panel)
        scroll.setWidget(panel)
        layout.addWidget(scroll, 1)

        def add(label, entries):
            if not entries:
                return None
            level = Level(label, entries)
            level.changed.connect(self._changed)
            rows.addWidget(level)
            return level

        self.tracks = []
        for i, track in enumerate(edit.audio_tracks):
            title = audio_track_name(track, i)
            if track.locked:
                title += " · Bloqueada"
            self.tracks.append(add(f"Pista {i + 1}", [(i, (f"{title} · {track.media.path.name}", track))]))
        self.video = add("Video principal", [(i, (f"Clip {i + 1} · {format_time(span.start / edit.fps)} · "
                                                f"{span.clip.media.path.name}", span.clip))
                                            for i, span in enumerate(montage(edit.clips, edit.fps))
                                            if span.clip.media.has_audio])
        self.overlays = add("Superposición", [(i, (f"Capa {i + 1} · {layer.media.path.name}", layer))
                                              for i, layer in enumerate(edit.overlays) if layer.media.has_audio])
        rows.addStretch()
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Escuchar 10 s desde"))
        self.start = seconds(position if position < edit.duration else max(0, edit.duration - 10))
        self.start.setMaximum(max(0, edit.duration - 1 / edit.fps))
        self.start.setAccessibleName("Inicio de la escucha")
        if self.video:
            current, _ = clip_at(edit.clips, self.start.value(), edit.fps)
            if current in self.video.entries:
                self.video.choice.setCurrentIndex(self.video.choice.findData(current))
        controls.addWidget(self.start)
        self.before = QCheckBox("Oír mezcla anterior")
        self.before.setToolTip("Escucha la mezcla que tenías al abrir el mezclador. No afecta a Aplicar.")
        controls.addWidget(self.before)
        layout.addLayout(controls)
        self.listen = CaptionAudioPreview(self, tools, edit, [("mix", "Mezcla")], mixer=True)
        self.listen.idle.connect(self._idle)
        self.start.valueChanged.connect(self._refresh)
        self.before.toggled.connect(self._refresh)
        layout.addWidget(self.listen)
        buttons = apply_buttons(self)
        self.apply = buttons.button(QDialogButtonBox.StandardButton.Ok)
        layout.addWidget(buttons)
        self._refresh()

    def _changed(self):
        with QSignalBlocker(self.before):
            self.before.setChecked(False)
        self._refresh()

    def _refresh(self):
        self.listen.stop()
        edit = self.original
        tracks = tuple(level.entries[i][1] for i, level in enumerate(self.tracks))
        clips = self.video.apply_to(edit.clips) if self.video else edit.clips
        layers = self.overlays.apply_to(edit.overlays) if self.overlays else edit.overlays
        self.edit = replace(edit.with_audio_tracks(tracks), volume=clips[0].volume, following_clips=clips[1:],
                            overlay=layers[0] if layers else None, extra_overlays=layers[1:])
        self.apply.setEnabled(self.edit != edit)
        self.listen.edit = edit if self.before.isChecked() else self.edit
        start = self.start.value()
        if any(active_audio(self.listen.edit)):
            self.listen.set_interval((start, min(start + 10, edit.duration)))
        else:
            self.listen.set_interval(None)
            self.listen._message("No hay audio activo en esta mezcla.")

    def done(self, result):
        self.listen.stop()
        if self.listen.jobs.cancel:
            self.closing = result
            self.setEnabled(False)
            return
        super().done(result)

    def _idle(self):
        if self.closing is not None:
            super().done(self.closing)
