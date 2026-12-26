"""Ajuste manual de la mezcla con escucha del borrador."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from ..audio_analysis import NORMALIZE_TARGET_LUFS, analyze_wav
from ..audio_tracks import audio_track_name
from ..export_review import active_audio
from ..media import Cancelled
from ..render import extract_edit_voice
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
        self.resize(620, 590)
        self.tools = tools
        self.original = self.edit = edit
        self.closing = None
        self._meter_pending = False
        self._meter_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mvs-medidor")
        self._meter_cancel = None
        self._meter_future = None
        self.meter_timer = QTimer(self, singleShot=True, interval=350)
        self.meter_timer.timeout.connect(self._measure)
        self.meter_poll = QTimer(self, interval=40)
        self.meter_poll.timeout.connect(self._poll_meter)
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
        processing = QHBoxLayout()
        self.normalize = QCheckBox(f"Normalizar mezcla a {NORMALIZE_TARGET_LUFS:g} LUFS")
        self.normalize.setToolTip("Mide la mezcla y aplica una ganancia lineal en dos pasadas con pico limitado.")
        self.normalize.setChecked(bool(getattr(edit, "normalize_audio", False)))
        processing.addWidget(self.normalize)
        processing.addWidget(QLabel("Reducción de ruido"))
        self.noise = percent(getattr(edit, "noise_reduction", 0))
        self.noise.setToolTip("Intensidad limitada; 0 % conserva el audio original.")
        processing.addWidget(self.noise)
        self.denoise_before = QCheckBox("Oír antes de la reducción de ruido")
        self.denoise_before.setToolTip("Alterna solo la escucha: el nivel mostrado y Aplicar conservan la reducción.")
        processing.addWidget(self.denoise_before)
        processing.addStretch()
        layout.addLayout(processing)
        self.meter_label = QLabel("Analizando niveles…")
        self.meter_label.setWordWrap(True)
        layout.addWidget(self.meter_label)
        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label)
        self.listen = CaptionAudioPreview(self, tools, edit, [("mix", "Mezcla")], mixer=True)
        self.listen.idle.connect(self._idle)
        self.start.valueChanged.connect(self._refresh)
        self.before.toggled.connect(self._refresh)
        self.denoise_before.toggled.connect(self._refresh)
        self.normalize.toggled.connect(self._changed)
        self.noise.valueChanged.connect(self._changed)
        layout.addWidget(self.listen)
        buttons = apply_buttons(self)
        self.apply = buttons.button(QDialogButtonBox.StandardButton.Ok)
        layout.addWidget(buttons)
        self._refresh()

    def _changed(self, *_):
        with QSignalBlocker(self.before):
            self.before.setChecked(False)
        self._refresh()

    def _refresh(self):
        self.listen.stop()
        edit = self.original
        tracks = tuple(level.entries[i][1] for i, level in enumerate(self.tracks))
        clips = self.video.apply_to(edit.clips) if self.video else edit.clips
        layers = self.overlays.apply_to(edit.overlays) if self.overlays else edit.overlays
        noise = self.noise.value()
        self.denoise_before.setEnabled(noise > 0)
        if not noise and self.denoise_before.isChecked():
            with QSignalBlocker(self.denoise_before):
                self.denoise_before.setChecked(False)
        self.edit = replace(edit.with_audio_tracks(tracks), volume=clips[0].volume, following_clips=clips[1:],
                            overlay=layers[0] if layers else None, extra_overlays=layers[1:],
                            normalize_audio=self.normalize.isChecked(), noise_reduction=noise)
        self.apply.setEnabled(self.edit != edit)
        listen_edit = edit if self.before.isChecked() else self.edit
        if not self.before.isChecked() and self.denoise_before.isChecked():
            listen_edit = replace(listen_edit, noise_reduction=0)
        self.listen.edit = listen_edit
        start = self.start.value()
        if any(active_audio(self.listen.edit)):
            self.listen.set_interval((start, min(start + 10, edit.duration)))
        else:
            self.listen.set_interval(None)
            self.listen._message("No hay audio activo en esta mezcla.")
        self._schedule_meter()

    def _schedule_meter(self):
        self._meter_pending = True
        self.meter_timer.stop()
        if self.tools is None:
            self.meter_label.setText("Sin análisis de niveles disponible.")
            self.warning_label.clear()
            self._meter_pending = False
            return
        if self._meter_executor is None:
            return
        if self._meter_future is not None:
            if self._meter_cancel is not None:
                self._meter_cancel.set()
            return
        self.meter_timer.start()

    def _measure(self):
        self.meter_timer.stop()
        if (not self._meter_pending or self._meter_future is not None or self.tools is None
                or self._meter_executor is None):
            return
        self._meter_pending = False
        edit = self.edit
        start = self.start.value()
        end = min(start + 10, edit.duration)
        if end <= start or not any(active_audio(edit)):
            self.meter_label.setText("Sin señal de audio en el fragmento.")
            self.warning_label.setText("Sin saturación.")
            return
        tools = self.tools
        cancel = Event()
        self._meter_cancel = cancel

        def work():
            with TemporaryDirectory(prefix="mvs-medidor-") as directory:
                target = Path(directory) / "fragmento.wav"
                extract_edit_voice(tools, edit, "mix", target, cancel, fragment=(start, end), stereo=True)
                return analyze_wav(tools, target, cancel)

        self.meter_label.setText("Analizando niveles…")
        self.warning_label.clear()
        self._meter_future = self._meter_executor.submit(work)
        self.meter_poll.start()

    def _show_analysis(self, result):
        if result.peak_db is None:
            self.meter_label.setText("Sin señal de audio en el fragmento.")
            self.warning_label.setText("Sin saturación.")
            return
        parts = [f"Pico {result.peak_db:.1f} dBFS"]
        if result.rms_db is not None:
            parts.append(f"RMS {result.rms_db:.1f} dB")
        if result.lufs is not None:
            parts.append(f"Sonoridad {result.lufs:.1f} LUFS")
        else:
            parts.append("Sonoridad no disponible")
        self.meter_label.setText(" · ".join(parts))
        if result.saturated:
            self.warning_label.setText("Posible saturación: el fragmento alcanza el máximo digital. Baja el volumen.")
        else:
            self.warning_label.setText("Sin saturación en el fragmento analizado.")

    def _poll_meter(self):
        if self._meter_future is None or not self._meter_future.done():
            return
        future, self._meter_future = self._meter_future, None
        self._meter_cancel = None
        self.meter_poll.stop()
        try:
            result = future.result()
        except Cancelled:
            result = None
        except Exception:
            self.meter_label.setText("No se pudo medir el fragmento.")
            self.warning_label.clear()
        else:
            if result is not None:
                self._show_analysis(result)
        if self._meter_pending and self.closing is None:
            self._meter_pending = False
            self.meter_timer.start()

    def _shutdown_meter(self):
        self.meter_timer.stop()
        self.meter_poll.stop()
        self._meter_pending = False
        if self._meter_cancel is not None:
            self._meter_cancel.set()
        if self._meter_executor is not None:
            self._meter_executor.shutdown(wait=False, cancel_futures=True)
            self._meter_executor = None

    def done(self, result):
        self.listen.stop()
        self._shutdown_meter()
        if self.listen.jobs.cancel:
            self.closing = result
            self.setEnabled(False)
            return
        super().done(result)

    def _idle(self):
        if self.closing is not None and self.listen.jobs.cancel is None:
            super().done(self.closing)
