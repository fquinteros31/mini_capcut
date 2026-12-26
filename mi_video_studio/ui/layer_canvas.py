from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QBitmap, QColor, QImage, QPainter, QPen, QRegion
from PySide6.QtWidgets import QWidget

from ..media import Cancelled
from ..overlay_geometry import overlay_box, overlay_span, place_overlay
from ..render import frame_time, render_frame
from ..subtitles import MAX_CAPTION_HEIGHT, CaptionStyle, caption_margin
from .jobs import Jobs


class LayerCanvas(QWidget):
    selected = Signal(int)
    transformed = Signal(int, object)
    title_selected = Signal(int)
    title_transformed = Signal(int, object)
    title_edit_requested = Signal(int)
    caption_positioned = Signal(int)
    chroma_comparison_changed = Signal(bool, bool)
    idle = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(200, 175)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip("Arrastra para mover. Usa la esquina para cambiar el tamaño. Haz doble clic para editar un texto.")
        self.edit = None
        self.time = 0.0
        self.index = 0
        self.title_index = None
        self.title_planes = {}
        self.title_drag = self.title_draft = None
        self.guides = ()
        self.safe_area = False
        self.request = None
        self.processing = None
        self.loaded_request = None
        self.image = QImage()
        self.feedback = ""
        self.drag = None
        self.draft = None
        self.caption_mode = False
        self.compare_chroma = False
        self.caption_image = self.title_image = QImage()
        self.caption_bounds = QRectF()
        self.caption_drag = self.caption_draft = None
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._complete)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._start)

    def set_caption_mode(self, enabled):
        if self.caption_mode != enabled:
            self.stop()
            self.caption_mode = enabled
            self.setToolTip("Arrastra el subtítulo hacia arriba o abajo. Pulsa Esc para cancelar el arrastre." if enabled else
                            "Arrastra para mover. Usa la esquina para cambiar el tamaño. Haz doble clic para editar un texto.")

    def show_scene(self, tools, edit, position, selected, title=None):
        edit = replace(edit, sound=None)
        if selected != self.index:
            self.compare_chroma = False
        self.edit = edit
        self.time = frame_time(edit, position)
        self.index = selected
        self.title_index = title
        self._request_frame(tools)

    def set_chroma_comparison(self, enabled):
        if self.request is not None and enabled != self.compare_chroma:
            self.compare_chroma = enabled
            self._request_frame(self.request[0])

    def _request_frame(self, tools):
        edit = self.edit
        layers = edit.overlays
        selected = self.index if not self.caption_mode and self.index is not None and self.index < len(layers) else None
        available = selected is not None and layers[selected].chroma and self._visible(layers[selected])
        self.compare_chroma = bool(available and self.compare_chroma)
        self.chroma_comparison_changed.emit(available, self.compare_chroma)
        if self.compare_chroma:
            original = replace(layers[selected], chroma=False)
            edit = edit.with_overlays((*layers[:selected], original, *layers[selected + 1:]))
        has_slide = isinstance(edit.style, CaptionStyle) and edit.style.has_slide
        # El desplazamiento puede cruzar el borde del lienzo a la altura automática.
        frame_edit = replace(edit, caption_height=0) if self.caption_mode and not has_slide else edit
        request = (tools, frame_edit, self.time, self.caption_mode, bool(edit.titles) and not self.caption_mode)
        if request != self.request:
            self.caption_drag = self.caption_draft = None
            self.title_drag = self.title_draft = None
            self.guides = ()
            self.request = request
            self.feedback = "Actualizando fotograma…"
            if self.jobs.cancel is not None and request != self.processing:
                self.jobs.cancel.set()
            self.timer.start()
        self.update()

    def stop(self):
        self.timer.stop()
        self.request = self.edit = None
        self.loaded_request = None
        self.compare_chroma = False
        self.chroma_comparison_changed.emit(False, False)
        self.drag = self.draft = None
        self.title_drag = self.title_draft = None
        self.title_planes.clear()
        self.guides = ()
        self.caption_drag = self.caption_draft = None
        self.caption_image = self.title_image = QImage()
        self.caption_bounds = QRectF()
        self.unsetCursor()
        self.image = QImage()
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()

    def _start(self):
        if self.request is None or self.jobs.cancel is not None:
            return
        self.processing = self.request
        tools, edit, time, separate_text, editable_titles = self.processing
        self.jobs.start(lambda cancel, progress: render_frame(
            tools, edit, time, cancel, separate_text=separate_text, editable_titles=editable_titles))

    def _complete(self, result, error):
        if self.request is not None:
            if self.processing != self.request or isinstance(error, Cancelled):
                self.timer.start()
            elif error is not None:
                self.image = QImage()
                self.caption_image = self.title_image = QImage()
                self.caption_bounds = QRectF()
                self.title_planes.clear()
                self.feedback = str(error)
            else:
                self.loaded_request = self.processing
                self._load_frame(result)
            self.update()
        self.idle.emit()

    @staticmethod
    def _text_plane(raw):
        if not raw:
            return QImage()
        image = QImage.fromData(raw).convertToFormat(QImage.Format.Format_ARGB32)
        # FFmpeg mezcla ASS sobre negro transparente y entrega los colores premultiplicados.
        image.reinterpretAsFormat(QImage.Format.Format_ARGB32_Premultiplied)
        return image

    @staticmethod
    def _caption_alpha_bounds(image):
        if image.isNull():
            return QRectF()
        alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
        width, height, stride = alpha.width(), alpha.height(), alpha.bytesPerLine()
        pixels = alpha.constBits()
        left, top, right, bottom = width, height, 0, 0
        for y in range(height):
            row = bytes(pixels[y * stride:y * stride + width])
            first = width - len(row.lstrip(b"\x00"))
            if first < width:
                left, top = min(left, first), min(top, y)
                right, bottom = max(right, len(row.rstrip(b"\x00"))), y + 1
        return QRectF(left, top, right - left, bottom - top) if right > left else QRectF()

    def _load_frame(self, result):
        self.title_planes.clear()
        self.caption_image = self.title_image = QImage()
        self.image = QImage.fromData(result if isinstance(result, bytes) else result.background)
        if not isinstance(result, bytes):
            self.caption_image = self._text_plane(result.captions)
            self.title_image = self._text_plane(result.titles)
            self.caption_bounds = self._caption_alpha_bounds(self.caption_image)
            for index, data in result.title_planes:
                image = self._text_plane(data)
                bounds = QRegion(QBitmap.fromImage(image.createAlphaMask())).boundingRect()
                if not bounds.isEmpty():
                    self.title_planes[index] = (image.copy(bounds), bounds, image.width(), image.height())
        if self.image.isNull():
            self.feedback = "No se pudo mostrar el fotograma."
        elif self.caption_mode and self.caption_bounds.isEmpty():
            self.feedback = "Mueve el cabezal a un punto donde aparezca un subtítulo."
        else:
            self.feedback = ""

    def canvas_rect(self):
        w, h = self.edit.dimensions()
        scale = min(self.width() / w, self.height() / h)
        return QRectF((self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale)

    def _visible(self, layer):
        return layer.start <= self.time < layer.start + overlay_span(layer, self.edit.duration)

    def layer_rect(self, layer):
        frame = self.canvas_rect()
        size = self.edit.dimensions()
        x, y, w, h = overlay_box(layer, size)
        scale = frame.width() / size[0]
        return QRectF(frame.x() + x * scale, frame.y() + y * scale, w * scale, h * scale)

    @staticmethod
    def _handle(rect):
        return QRectF(rect.right() - 6, rect.bottom() - 6, 12, 12)

    def _caption_offset(self, frame):
        height = self.caption_image.height()
        if not height:
            return 0
        placement = self.edit.caption_height if self.caption_draft is None else self.caption_draft
        rendered_placement = self.loaded_request[1].caption_height if self.loaded_request else 0
        return (caption_margin(height, rendered_placement) - caption_margin(height, placement)) * frame.height() / height

    def caption_rect(self):
        if self.caption_bounds.isEmpty() or self.loaded_request != self.request or self.image.isNull():
            return QRectF()
        frame = self.canvas_rect()
        scale = frame.height() / self.caption_image.height()
        rect = self.caption_bounds
        return QRectF(frame.left() + rect.left() * scale, frame.top() + rect.top() * scale + self._caption_offset(frame),
                      rect.width() * scale, rect.height() * scale).intersected(frame)

    def _paint_caption(self, painter, frame):
        painter.save()
        painter.setClipRect(frame)
        if not self.caption_image.isNull():
            painter.drawImage(frame.translated(0, self._caption_offset(frame)), self.caption_image)
        if not self.title_image.isNull():
            painter.drawImage(frame, self.title_image)
        bounds = self.caption_rect()
        if not bounds.isEmpty():
            painter.setPen(QPen(QColor("#72e5df"), 1, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(bounds.adjusted(-6, -5, 6, 5), 4, 4)
        painter.restore()

    def title_rect(self, index, frame=None):
        if index not in self.title_planes or self.loaded_request != self.request:
            return QRectF()
        frame = self.canvas_rect() if frame is None else frame
        _, bounds, width, height = self.title_planes[index]
        title = self.edit.titles[index]
        draft = self.title_draft if self.title_index == index and self.title_draft else title
        ratio = draft.size / title.size
        center = QPointF(frame.left() + frame.width() * draft.x / 100,
                         frame.top() + frame.height() * draft.y / 100)
        return QRectF(center.x() + (bounds.x() / width - title.x / 100) * frame.width() * ratio,
                      center.y() + (bounds.y() / height - title.y / 100) * frame.height() * ratio,
                      bounds.width() / width * frame.width() * ratio,
                      bounds.height() / height * frame.height() * ratio)

    def _paint_editing(self, painter, frame):
        painter.save()
        painter.setClipRect(frame)
        if self.loaded_request == self.request:
            if not self.caption_image.isNull():
                painter.drawImage(frame, self.caption_image)
            for index, (image, *_rest) in self.title_planes.items():
                painter.drawImage(self.title_rect(index, frame), image)
        rect = self.title_rect(self.title_index, frame)
        if rect.isEmpty() and self.index is not None and self.index < len(self.edit.overlays):
            layer = self.draft or self.edit.overlays[self.index]
            if self._visible(layer):
                rect = self.layer_rect(layer)
        if not rect.isEmpty():
            painter.setPen(QPen(QColor("#ffbd94"), 2))
            painter.drawRect(rect)
            painter.fillRect(self._handle(rect), QColor("#ffbd94"))
        painter.setPen(QPen(QColor("#72e5df"), 1, Qt.PenStyle.DashLine))
        if "x" in self.guides:
            painter.drawLine(QPointF(frame.center().x(), frame.top()), QPointF(frame.center().x(), frame.bottom()))
        if "y" in self.guides:
            painter.drawLine(QPointF(frame.left(), frame.center().y()), QPointF(frame.right(), frame.center().y()))
        painter.restore()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#111219"))
            if self.edit is None:
                return
            frame = self.canvas_rect()
            if not self.image.isNull():
                painter.drawImage(frame, self.image)
            if self.caption_mode:
                self._paint_caption(painter, frame)
            else:
                self._paint_editing(painter, frame)
            if self.safe_area:
                painter.setPen(QPen(QColor("#f9fafc"), 1, Qt.PenStyle.DashLine))
                dx, dy = frame.width() * 0.1, frame.height() * 0.1
                painter.drawRect(frame.adjusted(dx, dy, -dx, -dy))
            if self.feedback:
                label = QRectF(8, 8, max(10, self.width() - 16), min(60, self.height() - 16))
                painter.fillRect(label, QColor(17, 18, 25, 218))
                painter.setPen(QColor("#fff4ee"))
                flags = int(Qt.AlignmentFlag.AlignVCenter) | int(Qt.TextFlag.TextWordWrap)
                painter.drawText(label.adjusted(8, 2, -8, -2), flags, self.feedback)
            if self.hasFocus():
                painter.setPen(QPen(QColor("#ffbe91"), 2))
                painter.drawRect(self.rect().adjusted(1, 1, -2, -2))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.edit is None:
            return
        point = event.position()
        if self.caption_mode:
            bounds = self.caption_rect()
            if not bounds.isEmpty() and bounds.adjusted(-8, -7, 8, 7).contains(point):
                height = self.caption_image.height()
                placement = self.edit.caption_height or 100 * caption_margin(height, 0) / height
                self.caption_drag = (point.y(), placement)
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            return
        title_rect = self.title_rect(self.title_index)
        if not title_rect.isEmpty() and self._handle(title_rect).contains(point):
            self.title_drag = (self.title_index, point, self.edit.titles[self.title_index], title_rect, True)
            return
        index = self._title_at(point)
        if index is not None:
            self.title_selected.emit(index)
            self.title_drag = (index, point, self.edit.titles[index], self.title_rect(index), False)
            return
        layers = self.edit.overlays
        if self.index is not None and self.index < len(layers):
            layer = layers[self.index]
            if self._visible(layer) and self._handle(self.layer_rect(layer)).contains(point):
                self.drag = (self.index, point, layer, True)
                return
        for index in range(len(layers) - 1, -1, -1):
            layer = layers[index]
            if self._visible(layer) and self.layer_rect(layer).contains(point):
                self.selected.emit(index)
                self.drag = (index, point, layer, False)
                return

    def _title_at(self, point):
        for index in reversed(self.title_planes):
            rect = self.title_rect(index)
            if not rect.isEmpty() and rect.adjusted(-2, -2, 2, 2).contains(point):
                return index
        return None

    def mouseDoubleClickEvent(self, event):
        if self.edit is not None and not self.caption_mode and event.button() == Qt.MouseButton.LeftButton:
            index = self._title_at(event.position())
            if index is not None:
                self.title_drag = self.title_draft = None
                self.title_edit_requested.emit(index)

    def _move_title(self, point, modifiers):
        _, anchor, title, rect, resizing = self.title_drag
        frame = self.canvas_rect()
        delta = point - anchor
        if resizing:
            width, height = rect.width(), rect.height()
            ratio = 1 + 2 * (delta.x() * width + delta.y() * height) / (width * width + height * height)
            self.title_draft = replace(title, size=max(2, min(30, round(title.size * ratio))))
        else:
            x = title.x + delta.x() * 100 / frame.width()
            y = title.y + delta.y() * 100 / frame.height()
            self.guides = ()
            if delta.manhattanLength() >= 2 and not modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.guides = tuple(axis for axis, value, length in
                                    (("x", x, frame.width()), ("y", y, frame.height()))
                                    if abs(value - 50) * length / 100 <= 6)
            self.title_draft = replace(title, x=50 if "x" in self.guides else max(0, min(100, round(x))),
                                       y=50 if "y" in self.guides else max(0, min(100, round(y))))
        self.update()

    def mouseMoveEvent(self, event):
        if self.caption_mode:
            if self.caption_drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self._move_caption(event.position().y())
            else:
                bounds = self.caption_rect()
                if not bounds.isEmpty() and bounds.adjusted(-8, -7, 8, 7).contains(event.position()):
                    self.setCursor(Qt.CursorShape.SizeVerCursor)
                else:
                    self.unsetCursor()
            return
        if self.title_drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._move_title(event.position(), event.modifiers())
            return
        if self.drag is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        _, anchor, layer, resizing = self.drag
        size = self.edit.dimensions()
        x, y, w, h = overlay_box(layer, size)
        factor = size[0] / self.canvas_rect().width()
        delta = QPointF(event.position() - anchor) * factor
        if resizing:
            scale = layer.scale * (1 + (delta.x() * w + delta.y() * h) / (w * w + h * h))
            self.draft = place_overlay(layer, size, x, y, scale=scale)
        else:
            dx, dy = x + delta.x(), y + delta.y()
            self.guides = ()
            if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                if abs(dx + w / 2 - size[0] / 2) <= 6 * factor:
                    dx = (size[0] - w) / 2
                    self.guides += ("x",)
                if abs(dy + h / 2 - size[1] / 2) <= 6 * factor:
                    dy = (size[1] - h) / 2
                    self.guides += ("y",)
            self.draft = place_overlay(layer, size, dx, dy)
        self.update()

    def _move_caption(self, y):
        anchor, placement = self.caption_drag
        delta = anchor - y
        self.caption_draft = None if abs(delta) < 2 else max(
            1, min(MAX_CAPTION_HEIGHT, round(placement + 100 * delta / self.canvas_rect().height())))
        self.update()

    def mouseReleaseEvent(self, event):
        if self.caption_mode:
            if event.button() == Qt.MouseButton.LeftButton and self.caption_drag is not None:
                self._move_caption(event.position().y())
                draft = self.caption_draft
                self.caption_drag = self.caption_draft = None
                if draft is not None and draft != self.edit.caption_height:
                    self.caption_positioned.emit(draft)
                self.update()
            return
        if self.title_drag is not None and event.button() == Qt.MouseButton.LeftButton:
            index, _, title, _, _ = self.title_drag
            self._move_title(event.position(), event.modifiers())
            draft = self.title_draft
            self.title_drag = self.title_draft = None
            self.guides = ()
            if draft != title:
                self.title_transformed.emit(index, draft)
            self.update()
            return
        drag, draft = self.drag, self.draft
        self.drag = self.draft = None
        self.guides = ()
        if event.button() == Qt.MouseButton.LeftButton and drag and draft is not None and draft != drag[2]:
            self.transformed.emit(drag[0], draft)
        self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and any((self.caption_drag, self.title_drag, self.drag)):
            self.caption_drag = self.caption_draft = None
            self.title_drag = self.title_draft = None
            self.drag = self.draft = None
            self.guides = ()
            self.unsetCursor()
            self.update()
            event.accept()
            return
        direction = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                     Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(event.key())
        if direction and self.edit is not None and not self.caption_mode and self.loaded_request == self.request:
            dx, dy = direction
            if not self.title_rect(self.title_index).isEmpty():
                title = self.edit.titles[self.title_index]
                moved = replace(title, x=max(0, min(100, title.x + dx)), y=max(0, min(100, title.y + dy)))
                if moved != title:
                    self.title_transformed.emit(self.title_index, moved)
                event.accept()
                return
            if self.index is not None and self.index < len(self.edit.overlays):
                layer = self.edit.overlays[self.index]
                moved = replace(layer, x=max(0, min(100, layer.x + dx)), y=max(0, min(100, layer.y + dy)))
                if moved != layer and self._visible(layer):
                    self.transformed.emit(self.index, moved)
                event.accept()
                return
        super().keyPressEvent(event)
