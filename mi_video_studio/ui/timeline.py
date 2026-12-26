import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QEvent, QLine, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QKeySequence, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QToolButton, QToolTip, QWidget

from ..audio_tracks import audio_items, audio_track_name, available_start
from ..groups import groups, inside_video_group
from ..media import MediaError
from ..overlay_geometry import overlay_span
from ..subtitles import format_time
from ..trim import move_blocks
from .media_list import MEDIA_DRAG, media_tracks


@dataclass(frozen=True)
class Block:
    track: str
    index: int
    start: float
    end: float
    label: str

    @property
    def selection(self):
        return self.track, self.index


@dataclass(frozen=True)
class Drag:
    block: Block
    side: str | None
    x: float
    targets: tuple[float, ...]
    group: tuple[Block, ...] = ()


@dataclass(frozen=True)
class MediaPlacement:
    row: int
    track: str
    index: int
    start: float
    replace_clip: bool = False


class Timeline(QWidget):
    seek = Signal(float)
    frame_seek = Signal(float)
    moved = Signal(str, int, float)
    group_moved = Signal(object, float)
    group_reordered = Signal(object, int)
    move_blocked = Signal(str)
    trimmed = Signal(str, int, bool, float)
    selected = Signal(str, int)
    open_requested = Signal(str, int)
    clip_selected = Signal(int)
    context_requested = Signal(object, float, QPoint)
    copy_requested = Signal()
    paste_requested = Signal()
    group_requested = Signal(bool)
    remove_requested = Signal()
    selection_changed = Signal()
    media_dropped = Signal(object, object)
    audio_control = Signal(int, str)
    audio_menu_requested = Signal(int, QPoint)
    overlay_menu_requested = Signal(int, float, QPoint)
    marker_menu_requested = Signal(object, float, QPoint)
    view_changed = Signal()
    label_width = 208
    row_height = 32
    ruler_height = 31
    snap_pixels = 8
    thumbnail_min_width = 112
    resizable_tracks = ("video", "audio", "title")
    navigation = (
        (Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier, "←", "Fotograma anterior", "previous"),
        (Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier, "→", "Fotograma siguiente", "next"),
        (Qt.Key.Key_Home, Qt.KeyboardModifier.NoModifier, "Inicio", "Primer fotograma", "first"),
        (Qt.Key.Key_End, Qt.KeyboardModifier.NoModifier, "Fin", "Último fotograma", "last"),
        (Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier, "Ctrl+←", "Corte anterior", "previous_cut"),
        (Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier, "Ctrl+→", "Corte siguiente", "next_cut"),
    )

    def __init__(self):
        super().__init__()
        self.setToolTip("Arrastra un medio desde la biblioteca a una pista. "
                        "Alt + arrastrar sobre un clip de Video principal reemplaza su medio. "
                        "Ctrl + clic selecciona varios bloques. Ctrl+G agrupa. Ctrl+Mayús+G desagrupa. "
                        "Ctrl+C copia. Ctrl+V pega en el cabezal. Supr quita la selección. Esc vuelve a un solo bloque. "
                        "Clic derecho muestra las opciones. "
                        "Arrastra los bordes de un texto para ajustar su duración. Ctrl + rueda cambia el zoom temporal.")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Línea de tiempo del montaje")
        self.setAccessibleDescription("Flechas para avanzar por fotogramas. Inicio y Fin para ir a los extremos. "
                                      "Control y flecha para ir a un corte.")
        self.setMouseTracking(True)
        self.edit = None
        self.duration = 0.0
        self.spans = ()
        self.cut_frames = ()
        self.clip_starts = ()
        self.blocks = {}
        self.item_selection = None
        self.group_selection = frozenset()
        self.groups = {}
        self.group_numbers = {}
        self.markers = ()
        self.time = 0.0
        self.selection = 0
        self.can_edit = True
        self.setAcceptDrops(True)
        self.media_source = None
        self.media_placement = None
        self.media_scroll_area = None
        self.media_pointer = None
        self.media_scroll = QTimer(self, interval=45)
        self.media_scroll.timeout.connect(self._scroll_for_media)
        self.waveforms = None
        self.thumbnail_for = None
        self.audio_buttons = []
        self.audio_clips = ()
        self.audio_blocks = {}
        self.zoom = 1.0
        self.view_start = 0.0
        self.snap_enabled = True
        self.drag = None
        self.scrubbing = False
        self.proposed_time = None
        self.insertion = None
        self.drag_conflict = None
        self.guide = None
        self._background = None
        self._background_key = None
        self.setMinimumHeight(self.track_height)

    def _rows(self):
        overlays = self.edit.overlays if self.edit else ()
        yield "video", 0, "Video principal", "#b76d4d"
        for index in range(max(1, len(overlays))):
            name = f"Capa {index + 1}" if len(overlays) > 1 else "Superposición"
            yield "overlay", index, name, "#9664af"
        sounds = self.edit.audio_tracks if self.edit else ()
        for index, sound in enumerate(sounds):
            title = audio_track_name(sound, index)
            yield "audio", index, title, "#425050" if sound.muted else "#427b6c"
        yield "audio", len(sounds), "Nueva pista de audio" if sounds else "Audio", "#427b6c"
        yield "subtitle", 0, "Subtítulos", "#a27947"
        yield "title", 0, "Textos", "#8b617c"

    @property
    def track_height(self):
        return self.ruler_height + self.row_height * sum(1 for _ in self._rows()) + 3

    @property
    def track_width(self):
        return max(1, self.width() - self.label_width - 8)

    @property
    def max_zoom(self):
        return max(1.0, self.duration / 0.5)

    @property
    def visible_duration(self):
        return min(self.duration, max(0.5, self.duration / self.zoom))

    @property
    def max_view_start(self):
        return max(0.0, self.duration - self.visible_duration)

    @property
    def pixels_per_second(self):
        return self.track_width / max(0.001, self.visible_duration)

    def _x(self, seconds):
        return self.label_width + (seconds - self.view_start) * self.pixels_per_second

    def _time(self, x):
        seconds = self.view_start + (x - self.label_width) / self.pixels_per_second
        return max(0.0, min(self.duration, seconds))

    def set_view_start(self, seconds):
        start = max(0.0, min(self.max_view_start, seconds))
        if start != self.view_start:
            self.view_start = start
            self.view_changed.emit()
            self.update()

    def set_zoom(self, factor, anchor=None):
        if not self.duration:
            return
        zoom = max(1.0, min(self.max_zoom, factor))
        if self.drag or self.zoom == zoom:
            return
        if anchor is None:
            anchor = (self.time if self.view_start <= self.time <= self.view_start + self.visible_duration
                      else self.view_start + self.visible_duration / 2)
        fraction = (anchor - self.view_start) / self.visible_duration
        self.zoom = zoom
        self.view_start = max(0.0, min(self.max_view_start, anchor - fraction * self.visible_duration))
        self.view_changed.emit()
        self.update()

    def _blocks(self, kind, lane):
        edit = self.edit
        if kind == "video":
            return (Block(kind, index, span.start / edit.fps, (span.start + span.frames) / edit.fps,
                          span.clip.media.path.name) for index, span in enumerate(self.spans))
        if kind == "overlay" and edit.overlays:
            layer = edit.overlays[lane]
            length = overlay_span(layer, layer.start + layer.duration)
            return (Block(kind, lane, layer.start, layer.start + length, layer.media.path.name),)
        if kind == "audio" and lane < len(edit.audio_tracks):
            return self.audio_blocks.get(lane, ())
        if kind in ("subtitle", "title"):
            items = edit.cues if kind == "subtitle" else edit.titles
            return (Block(kind, index, item.start, item.end, item.text.replace("\n", " "))
                    for index, item in enumerate(items))
        return ()

    def set_edit(self, edit, *, reset_view=False):
        previous = self.edit
        old_groups, old_selection = self.groups, self.group_selection
        previous_view = self.zoom, self.view_start, self.duration
        if edit != previous:
            if self.drag:
                self._cancel_drag()
            self.group_selection = frozenset()
            self.groups = groups(edit) if edit else {}
            self.group_numbers = {key: number for number, members in self.groups.items() for key in members}
        audio_changed = (edit.audio_tracks if edit else ()) != (previous.audio_tracks if previous else ())
        if audio_changed:
            self.audio_clips = audio_items(edit.audio_tracks) if edit else ()
            self.audio_blocks = {}
            for index, (lane, _, clip) in enumerate(self.audio_clips):
                self.audio_blocks.setdefault(lane, []).append(
                    Block("audio", index, clip.start, clip.end, clip.media.path.name))
        self.edit = edit
        if reset_view:
            self.zoom, self.view_start = 1.0, 0.0
        old_spans = self.spans
        if edit is None or previous is None or edit.fps != previous.fps or edit.clips != previous.clips:
            self.spans = edit.spans if edit else ()
            self.clip_starts = tuple(span.start / edit.fps for span in self.spans)
            self.cut_frames = tuple(dict.fromkeys(span.start for span in self.spans if span.frames))
        video_changed = self.spans is not old_spans and (
            edit is None or previous is None or edit.fps != previous.fps
            or len(self.spans) != len(old_spans)
            or any((a.start, a.frames, a.overlap, a.clip.media, a.clip.start) !=
                   (b.start, b.frames, b.overlap, b.clip.media, b.clip.start) for a, b in zip(self.spans, old_spans)))
        self.duration = edit.duration if edit else 0.0
        old_blocks = self.blocks
        if edit is None:
            self.item_selection = None
            self.blocks = {}
            self._cancel_drag()
        else:
            self.zoom = min(self.zoom, self.max_zoom)
            self.view_start = min(self.view_start, self.max_view_start)
            changed = {"video": video_changed, "audio": audio_changed,
                       "overlay": previous is None or previous.overlays != edit.overlays,
                       "subtitle": previous is None or previous.cues != edit.cues,
                       "title": previous is None or previous.titles != edit.titles}
            self.blocks = {(kind, lane): (old_blocks[kind, lane] if not changed[kind] and (kind, lane) in old_blocks
                                         else tuple(self._blocks(kind, lane))) for kind, lane, *_ in self._rows()}
        height_changed = self.minimumHeight() != self.track_height
        self.setMinimumHeight(self.track_height)
        if height_changed or audio_changed:
            self.update_audio_controls()
        view_changed = previous_view != (self.zoom, self.view_start, self.duration)
        if reset_view or view_changed or video_changed:
            self.view_changed.emit()
        if (reset_view or view_changed or video_changed or audio_changed or self.blocks != old_blocks
                or self.groups != old_groups or old_selection != self.group_selection):
            self.refresh_tracks()

    def clip_at(self, position):
        index = max(0, bisect_right(self.clip_starts, position) - 1)
        return index, self.clip_starts[index]

    def refresh_tracks(self):
        self._background = None
        self.update()

    def set_position(self, time, *, follow=False):
        previous = round(self._x(self.time))
        self.time = time
        if follow and not self.drag and self.zoom > 1:
            if not self.view_start <= time <= self.view_start + self.visible_duration:
                self.set_view_start(time - self.visible_duration / 4)
        current = round(self._x(time))
        if previous != current:
            for x in (previous, current):
                self.update(x - 2, self.ruler_height - 3, 5, self.height())

    def set_markers(self, markers):
        self.markers = tuple(markers)
        self.refresh_tracks()

    def _visible_markers(self):
        end = self.view_start + self.visible_duration
        for marker in self.markers:
            position = min(marker.seconds, self.duration)
            if marker.time_ms <= round(self.duration * 1000) and self.view_start <= position <= end:
                yield marker, self._x(position)

    def _in_ruler(self, point):
        return (bool(self.duration) and 0 <= point.y() < self.ruler_height
                and self.label_width <= point.x() <= self.label_width + self.track_width)

    def _marker_at(self, point):
        if not self._in_ruler(point) or point.y() < 16:
            return None
        nearest = min(self._visible_markers(), default=None, key=lambda item: abs(item[1] - point.x()))
        return nearest[0] if nearest is not None and abs(nearest[1] - point.x()) <= 7 else None

    def event(self, event):
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.update()
        if event.type() == QEvent.Type.ToolTip:
            marker = self._marker_at(event.pos())
            if marker is not None:
                QToolTip.showText(event.globalPos(), f"<b>{escape(marker.label)}</b><br>"
                                                    f"{format_time(marker.seconds)}", self)
                return True
            block, _ = self._hit(event.pos())
            if block and block.selection in self.group_numbers:
                number = self.group_numbers[block.selection]
                QToolTip.showText(event.globalPos(), f"<b>Grupo G{number} · {len(self.groups[number])} bloques</b>"
                                                    f"<br>{escape(block.label)}<br>Arrastra para mover el grupo."
                                                    "<br>Clic derecho para desagrupar.", self)
                return True
        return super().event(event)

    def thumbnail_clips(self):
        return tuple(self.spans[block.index].clip for block in self.blocks.get(("video", 0), ())
                     if self._visible_width(block) >= self.thumbnail_min_width)

    def _visible_width(self, block):
        start = max(block.start, self.view_start)
        end = min(block.end, self.view_start + self.visible_duration)
        return (end - start) * self.pixels_per_second - 2

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.view_changed.emit()

    def set_selection(self, index):
        self.selection = index
        self.update()

    def select_item(self, item):
        self.group_selection = frozenset()
        self.item_selection = item
        self.update()

    @property
    def active_selection(self):
        return self.item_selection or ("video", self.selection)

    def _selected(self, block):
        return block.selection in self.group_selection or block.selection == self.active_selection

    def select_group(self, group):
        self.group_selection = frozenset(group)
        self.selection_changed.emit()
        self.update()

    def _toggle_block(self, block):
        active = self.active_selection
        if not self.group_selection and not any(candidate.selection == active for row in self.blocks.values()
                                                for candidate in row):
            self._select_block(block)
            return
        group = self.group_selection or frozenset((active,))
        members = self.groups.get(self.group_numbers.get(block.selection), {block.selection})
        changed = group - members if members <= group else group | members
        if not changed:
            return
        if active not in changed:
            replacement = next(candidate for row in self.blocks.values() for candidate in row
                               if candidate.selection in changed)
            self._select_block(replacement)
        self.select_group(changed if len(changed) > 1 else ())

    def _ticks(self):
        interval = self.visible_duration / max(2, self.track_width // 96)
        decade = 10 ** math.floor(math.log10(interval))
        step = next(n * decade for n in (1, 2, 5, 10) if n * decade >= interval)
        first = math.ceil(self.view_start / step - 1e-9)
        last = math.floor((self.view_start + self.visible_duration) / step + 1e-9)
        precision = max(1, min(3, -math.floor(math.log10(step))))
        return ((index * step, format_time(index * step, precision=precision)) for index in range(first, last + 1))

    def _paint_ruler(self, painter):
        painter.setPen(QColor("#afb3c2"))
        label_limit = self.label_width
        right = self.label_width + self.track_width
        for seconds, label in self._ticks():
            x = self._x(seconds)
            width = painter.fontMetrics().horizontalAdvance(label)
            painter.drawLine(round(x), self.ruler_height - 4, round(x), self.ruler_height)
            label_x = max(self.label_width, min(right - width, x - width / 2))
            if label_x >= label_limit:
                painter.drawText(QRectF(label_x, 0, width + 1, 17), Qt.AlignmentFlag.AlignVCenter, label)
                label_limit = label_x + width + 8
        painter.save()
        painter.setClipRect(QRectF(self.label_width, 16, self.track_width + 1, self.ruler_height - 16))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#75ded1"))
        for _, x in self._visible_markers():
            painter.drawPolygon(QPolygonF([QPointF(x - 5, 18), QPointF(x + 5, 18),
                                           QPointF(x + 5, 23), QPointF(x, 28), QPointF(x - 5, 23)]))
        painter.restore()

    def _paint_block(self, painter, block, y, color):
        right_edge = self.view_start + self.visible_duration
        start, end = max(self.view_start, block.start), min(right_edge, block.end)
        if end <= start:
            return
        width = max(1.0, self._x(end) - self._x(start) - 2)
        rect = QRectF(self._x(start), y + 2, width, self.row_height - 5)
        selected = self._selected(block)
        painter.setPen(QPen(QColor("#ffd4af"), 1) if selected else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(rect, 4, 4)
        padding = 5
        if block.track == "audio":
            self._paint_waveform(painter, block, rect, start, end)
        if (selected and not self.group_selection and self.can_edit and block.track in self.resizable_tracks
                and self._can_drag(block) and width >= 16):
            painter.setPen(QPen(QColor("#ffe5cf"), 2))
            for seconds, offset in ((block.start, 4), (min(block.end, self.duration), -6)):
                if self.view_start <= seconds <= right_edge:
                    handle = round(self._x(seconds) + offset)
                    painter.drawLine(handle, y + 7, handle, y + self.row_height - 9)
            padding = 9
        left_padding = padding
        if block.track == "video" and width >= self.thumbnail_min_width and self.thumbnail_for is not None:
            image = self.thumbnail_for(self.spans[block.index].clip)
            if image is not None and not image.isNull():
                box = QRectF(rect.left() + 9, rect.top() + 2, 50, rect.height() - 4)
                scale = min(box.width() / image.width(), box.height() / image.height())
                inset = QRectF(0, 0, image.width() * scale, image.height() * scale)
                inset.moveCenter(box.center())
                painter.fillRect(box, QColor("#25252e"))
                painter.drawImage(inset, image)
                left_padding = 64
        if width > left_padding + padding + 10:
            painter.setPen(QColor("#fff6ee"))
            number = self.group_numbers.get(block.selection)
            label = f"G{number} · {block.label}" if number else block.label
            painter.drawText(rect.adjusted(left_padding, 0, -padding, 0), Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight,
                                                              int(width - left_padding - padding)))

    def paintEvent(self, event):
        # El cabezal se pinta aparte. Guarda solo la zona visible, incluso con muchas pistas.
        area = self.visibleRegion().boundingRect().united(event.rect())
        ratio = self.devicePixelRatioF()
        key = (area, self.size(), ratio, self.font(), self.view_start, self.zoom,
               self.active_selection, self.group_selection, self.can_edit)
        cacheable = (self.media_placement is None and not self.drag
                     and area.width() * area.height() * ratio ** 2 <= 4_000_000)
        if not cacheable:
            self._paint_tracks(self)
        with QPainter(self) as painter:
            if cacheable:
                if self._background is None or key != self._background_key:
                    self._background = QPixmap(math.ceil(area.width() * ratio), math.ceil(area.height() * ratio))
                    self._background.setDevicePixelRatio(ratio)
                    self._paint_tracks(self._background, area.topLeft())
                    self._background_key = key
                painter.drawPixmap(area.topLeft(), self._background)
            if self.hasFocus():
                painter.setPen(QPen(QColor("#ffbe91"), 2))
                painter.drawLine(2, 2, 2, self.height() - 2)
            if self.duration:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setClipRect(QRectF(self.label_width, 0, self.track_width + 1, self.height()))
                self._paint_guide(painter, self.time, "#ffcea9")
                if self.guide is not None:
                    self._paint_guide(painter, self.guide, "#72e5df")

    def _paint_tracks(self, device, origin=None):
        with QPainter(device) as painter:
            painter.setFont(self.font())
            if origin is not None:
                painter.translate(-origin)
            painter.fillRect(self.rect(), QColor("#15171e"))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.duration:
                self._paint_ruler(painter)
            for row, (kind, lane, name, color) in enumerate(self._rows()):
                y = self.ruler_height + row * self.row_height
                if origin is not None and (y + self.row_height < origin.y()
                                           or y > origin.y() + device.height() / device.devicePixelRatioF()):
                    continue
                highlighted = self.media_placement is not None and self.media_placement.row == row
                painter.fillRect(QRectF(0, y, self.width(), self.row_height - 1),
                                 QColor("#37534f" if highlighted else "#1f212b"))
                self._paint_track_label(painter, kind, lane, name, y)
                painter.save()
                painter.setClipRect(QRectF(self.label_width, y, self.track_width + 1, self.row_height))
                blocks = self.blocks.get((kind, lane), ())
                active = next((block for block in blocks if block.selection == self.active_selection), None)
                for block in blocks:
                    if block is not active:
                        self._paint_block(painter, block, y, color)
                if active:
                    self._paint_block(painter, active, y, color)
                if self.drag and self.proposed_time is not None:
                    for block in blocks:
                        moving = block.selection in self.group_selection if self.drag.group else block == self.drag.block
                        if moving:
                            self._paint_drag(painter, block, y)
                if highlighted:
                    placement = self.media_placement
                    x = self._x(placement.start)
                    painter.setPen(QPen(QColor("#72e5df"), 2))
                    if placement.replace_clip:
                        span = self.spans[placement.index]
                        end = self._x((span.start + span.frames) / self.edit.fps)
                        painter.drawRect(QRectF(x, y + 2, end - x, self.row_height - 5))
                    else:
                        painter.drawLine(round(x), y + 1, round(x), y + self.row_height - 2)
                painter.restore()
            if self.duration:
                painter.setClipRect(QRectF(self.label_width, 0, self.track_width + 1, self.height()))
                for span in self.spans:
                    if span.overlap:
                        start = self._x((span.start + span.frames - span.overlap) / self.edit.fps)
                        end = self._x((span.start + span.frames) / self.edit.fps)
                        painter.fillRect(QRectF(start, self.ruler_height + self.row_height - 7, end - start, 4),
                                         QColor("#ffe1a0"))

    @staticmethod
    def audio_status(sound):
        labels = [f"{sound.volume} %"]
        if sound.muted:
            labels.append("Silenciada")
        if sound.locked:
            labels.append("Bloqueada")
        return " · ".join(labels)

    def _paint_track_label(self, painter, kind, lane, name, y):
        audio = kind == "audio" and lane < len(self.audio_buttons)
        width = self.label_width - (55 if audio else 9)
        painter.setPen(QColor("#c7c9d5"))
        painter.drawText(QRectF(7, y, width, 17 if audio else self.row_height), Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, width))
        if audio:
            painter.save()
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            painter.setPen(QColor("#afb3c2"))
            state = self.audio_status(self.edit.audio_tracks[lane])
            painter.drawText(QRectF(7, y + 16, width, self.row_height - 17), Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(state, Qt.TextElideMode.ElideRight, width))
            painter.restore()

    def _paint_waveform(self, painter, block, rect, start, end):
        lane, _, sound = self.audio_clips[block.index]
        waveform = (self.waveforms.get(sound.media.path, sound.media.audio_index)
                    if self.waveforms is not None else None)
        if waveform is None:
            return
        first = max(0, math.floor((sound.source_start + start - block.start) / waveform.period))
        last = min(len(waveform.peaks), math.ceil((sound.source_start + end - block.start) / waveform.period))
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.setPen(QPen(QColor("#75817d" if self.edit.audio_tracks[lane].muted else "#7da899"), 1))
        middle = round(rect.center().y())
        # A escala reducida varios picos comparten una columna. Conserva el más alto.
        origin = self._x(block.start - sound.source_start)
        step = self.pixels_per_second * waveform.period
        peaks = {}
        for index in range(first, last):
            x = round(origin + index * step)
            peaks[x] = max(peaks.get(x, 0), waveform.peaks[index])
        lines = []
        scale = rect.height() / 2 - 1
        for x, peak in peaks.items():
            amplitude = max(1, round(peak ** 0.55 * scale))
            lines.append(QLine(x, middle - amplitude, x, middle + amplitude))
        if lines:
            painter.drawLines(lines)
        painter.restore()

    def update_audio_controls(self):
        tracks = self.edit.audio_tracks if self.edit else ()
        while len(self.audio_buttons) > len(tracks):
            for button in self.audio_buttons.pop():
                button.hide()
                button.deleteLater()
        for row, (kind, lane, *_) in enumerate(self._rows()):
            if kind != "audio" or lane >= len(tracks):
                continue
            sound = tracks[lane]
            if lane == len(self.audio_buttons):
                controls = []
                for action in ("mute", "lock"):
                    button = QToolButton(self)
                    button.clicked.connect(lambda checked=False, index=lane, name=action:
                                           self.audio_control.emit(index, name))
                    controls.append(button)
                self.audio_buttons.append(controls)
            buttons = self.audio_buttons[lane]
            labels = (("♪" if not sound.muted else "×", "Silenciar pista" if not sound.muted else "Activar sonido"),
                      ("🔓" if not sound.locked else "🔒", "Bloquear pista" if not sound.locked else "Desbloquear pista"))
            for column, (button, (icon, hint)) in enumerate(zip(buttons, labels)):
                x = self.label_width - 47 + column * 22
                button.setGeometry(x, self.ruler_height + row * self.row_height + 1, 21, self.row_height - 3)
                button.setText(icon)
                name = audio_track_name(sound, lane)
                button.setToolTip(f"{hint} · {name} · {self.audio_status(sound)}")
                button.setAccessibleName(f"{hint} · {name}")
                button.setEnabled(self.can_edit)
                button.show()

    def _can_drag(self, block):
        return block.track != "audio" or not self.edit.audio_tracks[self.audio_clips[block.index][0]].locked

    def _paint_guide(self, painter, seconds, color):
        x = round(self._x(seconds))
        painter.setPen(QPen(QColor(color), 1))
        painter.drawLine(x, self.ruler_height - 2, x, self.height())

    def _paint_drag(self, painter, block, y):
        drag = self.drag
        start, end = block.start, block.end
        if drag.side is None:
            delta = self.proposed_time - drag.block.start
            start, end = start + delta, end + delta
        elif drag.side == "left":
            start = self.proposed_time
        else:
            end = self.proposed_time
        rect = QRectF(self._x(start), y + 2, self._x(end) - self._x(start), self.row_height - 5)
        painter.setPen(QPen(QColor("#ff9186" if self.drag_conflict else "#f9fafc"), 1, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(255, 244, 230, 58))
        painter.drawRoundedRect(rect, 4, 4)

    def _hit(self, position):
        x, y = position.x(), position.y()
        row = int((y - self.ruler_height) // self.row_height)
        rows = tuple(self._rows())
        if not self.can_edit or not 0 <= row < len(rows) or not self.label_width <= x <= self.label_width + self.track_width:
            return None, None
        kind, lane = rows[row][:2]
        blocks = reversed(self.blocks.get((kind, lane), ()))
        if kind in self.resizable_tracks:
            blocks = sorted(blocks, key=self._selected, reverse=True)
        for block in blocks:
            start, end = self._x(block.start), self._x(min(self.duration, block.end))
            if block.track in self.resizable_tracks and self._can_drag(block) and end - start >= 16:
                if start - 2 <= x <= start + 7 and start >= self.label_width:
                    return block, "left"
                if end - 7 <= x <= end + 2 and end <= self.label_width + self.track_width:
                    return block, "right"
            if start <= x < end:
                return block, None
        return None, None

    def _drag_targets(self, moving):
        moving = moving or ()
        ends = (edge for row in self.blocks.values() for other in row if other.selection not in moving
                for edge in (other.start, other.end) if 0 <= edge <= self.duration)
        markers = (min(marker.seconds, self.duration) for marker in self.markers
                   if marker.time_ms <= round(self.duration * 1000))
        return tuple(dict.fromkeys((self.time, 0.0, self.duration, *markers, *ends)))

    def _start_group_drag(self, block, x):
        group = tuple(item for row in self.blocks.values() for item in row if item.selection in self.group_selection)
        videos = tuple(item.index for item in group if item.track == "video")
        if videos:
            if len(videos) != len(group):
                self.move_blocked.emit("Selecciona solo clips de Video principal para cambiar su orden.")
                return
            if len(videos) != videos[-1] - videos[0] + 1:
                self.move_blocked.emit("Selecciona clips consecutivos de Video principal para moverlos juntos.")
                return
        locked = next((item for item in group if not self._can_drag(item)), None)
        if locked is not None:
            lane, _, _ = self.audio_clips[locked.index]
            name = audio_track_name(self.edit.audio_tracks[lane], lane)
            self.move_blocked.emit(f"Desbloquea «{name}» para mover el grupo.")
            return
        self.drag = Drag(block, None, x, self._drag_targets(self.group_selection), group)

    def _drag_group(self, x, modifiers):
        drag = self.drag
        if drag.block.track == "video":
            first, last = drag.group[0].index, drag.group[-1].index
            clips = self.edit.clips
            slots = ((block.index, block.start) for block in self.blocks["video", 0]
                     if (block.index <= first or block.index > last) and not inside_video_group(clips, block.index))
            slot, boundary = min((*slots, (len(self.spans), self.duration)),
                                 key=lambda item: abs(self._x(item[1]) - x))
            if slot not in (first, last + 1):
                self.insertion, self.guide = slot, boundary
            return

        start = drag.block.start
        lower = start - min(item.start for item in drag.group)
        upper = start + max(0.0, self.duration - max(item.end for item in drag.group))
        position = max(lower, min(upper, start + (x - drag.x) / self.pixels_per_second))
        if self.snap_enabled and not modifiers & Qt.KeyboardModifier.ShiftModifier:
            choices = ((target - offset, target) for target in drag.targets
                       for offset in (0, drag.block.end - start) if lower <= target - offset <= upper)
            candidate = min(choices, key=lambda pair: abs(pair[0] - position), default=None)
            if candidate is not None and abs(candidate[0] - position) <= self.snap_pixels / self.pixels_per_second:
                position, self.guide = candidate
        if self.guide is None:
            position = max(lower, min(upper, start + round(position - start, 3)))
        try:
            move_blocks(self.edit, self.group_selection, position - start)
        except MediaError as error:
            self.drag_conflict = str(error)
        self.proposed_time = position

    def _drag_to(self, x, modifiers):
        drag = self.drag
        delta = x - drag.x
        self.guide = self.proposed_time = self.insertion = self.drag_conflict = None
        if abs(delta) < 3:
            self.update()
            return
        if drag.group:
            self._drag_group(x, modifiers)
            self.update()
            return
        block, side = drag.block, drag.side
        length = block.end - block.start
        frame = 1 / self.edit.fps
        offsets = (0.0,)
        if side is None:
            required = length if block.track in ("subtitle", "title") else frame
            value, lower, upper = block.start, 0.0, max(0.0, self.duration - required)
            offsets = (0.0, length)
        elif block.track == "title":
            minimum = min(frame, length)
            if side == "left":
                value, lower, upper = block.start, 0.0, min(block.end, self.duration) - minimum
            else:
                value, lower, upper = min(block.end, self.duration), block.start + minimum, self.duration
        elif side == "left":
            value, lower, upper = block.start, block.start, min(block.end, self.duration) - frame
        else:
            value, lower, upper = min(block.end, self.duration), block.start + frame, min(block.end, self.duration)
        if upper < lower:
            self.update()
            return
        value = max(lower, min(upper, value + delta / self.pixels_per_second))
        if self.snap_enabled and not modifiers & Qt.KeyboardModifier.ShiftModifier:
            close = ((target - offset, target) for target in drag.targets for offset in offsets
                     if lower <= target - offset <= upper)
            limit = self.snap_pixels / self.pixels_per_second
            candidate = min(close, key=lambda pair: abs(pair[0] - value), default=None)
            if candidate is not None and abs(candidate[0] - value) <= limit:
                value, self.guide = candidate
        if side is not None and block.track == "title":
            value = max(lower, min(upper, round(value * self.edit.fps) / self.edit.fps))
        elif side is not None:
            value = round(value * self.edit.fps) / self.edit.fps
            if not block.start < value < block.end:
                self.guide = None
                self.update()
                return
        self.proposed_time = value
        self.update()

    def _cancel_drag(self):
        self.drag = self.proposed_time = self.guide = self.insertion = self.drag_conflict = None
        self.unsetCursor()
        self.update()

    def _select_block(self, block):
        if block.track == "video":
            self.select_item(None)
            self.clip_selected.emit(block.index)
        else:
            self.selected.emit(*block.selection)
        number = self.group_numbers.get(block.selection)
        if number:
            self.select_group(self.groups[number])

    def _dragged_media(self, event):
        if (self.can_edit and self.media_source is not None and event.source() is self.media_source
                and event.mimeData().hasFormat(MEDIA_DRAG)):
            return self.media_source.dragged_media
        return None

    def _placement(self, media, position, modifiers):
        if media is None or not 0 <= position.x() <= self.label_width + self.track_width:
            return None
        row = int((position.y() - self.ruler_height) // self.row_height)
        rows = tuple(self._rows())
        if not 0 <= row < len(rows):
            return None
        track, lane = rows[row][:2]
        if track not in media_tracks(media) or (track != "video" and not self.duration):
            return None
        on_rail = position.x() >= self.label_width
        time = self._time(position.x()) if on_rail else self.time
        if track == "video":
            if not self.spans:
                return MediaPlacement(row, track, 0, 0)
            boundaries = (*(span.start / self.edit.fps for span in self.spans), self.duration)
            if modifiers & Qt.KeyboardModifier.AltModifier:
                block, _ = self._hit(position)
                if block is None:
                    return None
                return MediaPlacement(row, track, block.index, boundaries[block.index], replace_clip=True)
            index = len(self.spans)
            if on_rail:
                clips = self.edit.clips
                index = min((i for i in range(len(boundaries)) if not inside_video_group(clips, i)),
                            key=lambda index: abs(boundaries[index] - time))
            return MediaPlacement(row, track, index, boundaries[index])
        if on_rail and self.snap_enabled and not modifiers & Qt.KeyboardModifier.ShiftModifier:
            nearest = min(self._drag_targets(None), key=lambda target: abs(target - time))
            if abs(nearest - time) * self.pixels_per_second <= self.snap_pixels:
                time = nearest
        start = max(0, min(time, self.duration - 1 / self.edit.fps))
        if track == "audio":
            tracks = self.edit.audio_tracks
            if lane < len(tracks):
                if tracks[lane].locked:
                    return None
                start = available_start(tracks[lane].clips, media.duration, round(start, 3),
                                        round(self.duration - 1 / self.edit.fps, 3))
                if start is None:
                    return None
            index = lane
        else:
            index = min(lane + 1, len(self.edit.overlays))
        return MediaPlacement(row, track, index, start)

    def dragEnterEvent(self, event):
        if self._dragged_media(event) is not None:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        media = self._dragged_media(event)
        self.media_placement = self._placement(media, event.position(), event.modifiers())
        if media is not None and self.media_scroll_area is not None:
            self.media_pointer = self.mapToGlobal(event.position().toPoint()), event.modifiers()
            if not self.media_scroll.isActive():
                self.media_scroll.start()
        else:
            self.media_scroll.stop()
        self.update()
        if self.media_placement is not None:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._clear_media_placement()
        event.accept()

    def dropEvent(self, event):
        media = self._dragged_media(event)
        placement = self._placement(media, event.position(), event.modifiers())
        self._clear_media_placement()
        if placement is None:
            event.ignore()
            return
        self.media_dropped.emit(media, placement)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def _clear_media_placement(self):
        self.media_placement = self.media_pointer = None
        self.media_scroll.stop()
        self.update()

    def _scroll_for_media(self):
        media = self.media_source.dragged_media if self.media_source is not None else None
        if not self.can_edit or media is None or self.media_pointer is None:
            self._clear_media_placement()
            return
        point, modifiers = self.media_pointer
        viewport = self.media_scroll_area.viewport()
        cursor = viewport.mapFromGlobal(point)
        if not viewport.rect().contains(cursor):
            return
        bar = self.media_scroll_area.verticalScrollBar()
        step = self.row_height // 3
        if cursor.y() < 18:
            bar.setValue(bar.value() - step)
        elif cursor.y() >= viewport.height() - 18:
            bar.setValue(bar.value() + step)
        else:
            return
        self.media_placement = self._placement(media, self.mapFromGlobal(point), modifiers)
        self.update()

    def contextMenuEvent(self, event):
        if not self.can_edit or self.drag:
            event.ignore()
            return
        if event.reason() != QContextMenuEvent.Reason.Keyboard and self._in_ruler(event.pos()):
            self.marker_menu_requested.emit(self._marker_at(event.pos()), self._time(event.pos().x()), event.globalPos())
            event.accept()
            return
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            block = next((block for row in self.blocks.values() for block in row
                          if block.selection == self.active_selection), None)
            position = self.time
            anchor = self.mapToGlobal(self.visibleRegion().boundingRect().center())
        else:
            block, _ = self._hit(event.pos())
            row = (event.pos().y() - self.ruler_height) // self.row_height
            if block is None and self.edit is not None and row > 0 and row <= len(self.edit.overlays):
                self.setFocus(Qt.FocusReason.PopupFocusReason)
                self.overlay_menu_requested.emit(row - 1, self._time(event.pos().x()), event.globalPos())
                event.accept()
                return
            if self.edit is not None and event.pos().x() < self.label_width:
                rows = tuple(self._rows())
                if 0 <= row < len(rows):
                    kind, lane = rows[row][:2]
                    if kind == "audio" and lane < len(self.edit.audio_tracks):
                        self.audio_menu_requested.emit(lane, event.globalPos())
                        event.accept()
                        return
            position = self._time(event.pos().x())
            anchor = event.globalPos()
        if block is not None and block.selection not in self.group_selection:
            self._select_block(block)
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self.context_requested.emit(block, position, anchor)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.duration:
            return
        x = event.position().x()
        marker = self._marker_at(event.position()) if self.can_edit else None
        if marker is not None:
            self.seek.emit(min(self.duration, marker.seconds))
            event.accept()
            return
        block, side = self._hit(event.position())
        if block is not None:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._toggle_block(block)
                event.accept()
                return
            if block.selection in self.group_numbers and block.selection not in self.group_selection:
                self._select_block(block)
            if block.selection in self.group_selection:
                self._start_group_drag(block, x)
                return
            if (side is not None or block.track != "video") and self._can_drag(block):
                self.drag = Drag(block, side, x, self._drag_targets((block.selection,)))
            self._select_block(block)
            if self.drag is not None:
                return
        elif self.can_edit and self.ruler_height <= event.position().y() < self.ruler_height + self.row_height:
            if x >= self.label_width:
                index, _ = self.clip_at(self._time(x))
                self.select_item(None)
                self.clip_selected.emit(index)
        if block is None and self.group_selection:
            self.select_item(self.item_selection)
            self.selection_changed.emit()
        if x >= self.label_width:
            self.scrubbing = True
            self.seek.emit(self._time(x))

    def mouseDoubleClickEvent(self, event):
        block, _ = self._hit(event.position())
        if self.can_edit and block and event.button() == Qt.MouseButton.LeftButton:
            self._cancel_drag()
            self.scrubbing = False
            self._select_block(block)
            self.open_requested.emit(*block.selection)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if not self.duration:
            return
        if event.buttons() & Qt.MouseButton.LeftButton:
            if self.drag and self.can_edit:
                self._drag_to(event.position().x(), event.modifiers())
            elif self.scrubbing:
                self.seek.emit(self._time(event.position().x()))
        else:
            block, side = self._hit(event.position())
            if block is not None and block.selection in self.group_selection:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            elif side is not None:
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            elif block is not None and block.track != "video" and self._can_drag(block):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.unsetCursor()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.scrubbing = False
        if self.drag is None:
            return
        drag = self.drag
        if self.can_edit:
            self._drag_to(event.position().x(), event.modifiers())
        position, insertion, conflict = self.proposed_time, self.insertion, self.drag_conflict
        self._cancel_drag()
        if not self.can_edit:
            return
        if drag.group:
            if conflict:
                self.move_blocked.emit(conflict)
            elif insertion is not None:
                self.group_reordered.emit(self.group_selection, insertion)
            elif position is not None and abs(position - drag.block.start) >= 0.0005:
                self.group_moved.emit(self.group_selection, position - drag.block.start)
        elif position is not None:
            if drag.side is None:
                if abs(position - drag.block.start) >= 0.0005:
                    self.moved.emit(*drag.block.selection, position)
            else:
                self.trimmed.emit(*drag.block.selection, drag.side == "left", position)
        elif drag.block.track in ("video", "subtitle", "title") and abs(event.position().x() - drag.x) < 3:
            self.seek.emit(self._time(event.position().x()))

    def navigate(self, action):
        if not self.duration or self.drag or self.scrubbing:
            return
        fps = self.edit.fps
        last = self.spans[-1].start + self.spans[-1].frames - 1
        scaled = max(0, self.time * fps)
        # El reproductor redondea a milisegundos. Reconoce un límite dentro de ese margen.
        nearest = round(scaled)
        if abs(scaled - nearest) <= fps * 0.0005 + 1e-7:
            scaled = nearest
        current = math.floor(scaled)
        if action == "first":
            target = 0
        elif action == "last":
            target = last
        elif action == "previous_cut":
            index = bisect_left(self.cut_frames, scaled)
            target = self.cut_frames[index - 1] if index else 0
        elif action == "next_cut":
            index = bisect_right(self.cut_frames, current)
            target = self.cut_frames[index] if index < len(self.cut_frames) else last
        else:
            target = current + (1 if action == "next" else -1)
        self.frame_seek.emit(max(0, min(last, target)) / fps)

    def keyPressEvent(self, event):
        for key, modifiers, _, _, action in self.navigation:
            if event.key() == key and event.modifiers() == modifiers:
                self.navigate(action)
                event.accept()
                return
        if self.drag and event.key() == Qt.Key.Key_Escape:
            self._cancel_drag()
            event.accept()
        elif self.group_selection and event.key() == Qt.Key.Key_Escape:
            self.select_item(self.item_selection)
            self.selection_changed.emit()
            event.accept()
        elif (self.can_edit and not self.drag and event.key() == Qt.Key.Key_G
              and event.modifiers() in (Qt.KeyboardModifier.ControlModifier,
                                        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            self.group_requested.emit(bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
        elif self.can_edit and not self.drag and event.matches(QKeySequence.StandardKey.Copy):
            self.copy_requested.emit()
            event.accept()
        elif self.can_edit and not self.drag and event.matches(QKeySequence.StandardKey.Paste):
            self.paste_requested.emit()
            event.accept()
        elif self.can_edit and not self.drag and event.key() == Qt.Key.Key_Delete:
            self.remove_requested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        if self.duration and event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.angleDelta().y():
            x = max(self.label_width, min(self.label_width + self.track_width, event.position().x()))
            self.set_zoom(self.zoom * (2 if event.angleDelta().y() > 0 else 0.5), anchor=self._time(x))
            event.accept()
        else:
            super().wheelEvent(event)
