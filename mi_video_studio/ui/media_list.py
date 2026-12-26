from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QDrag, QIcon, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem

from ..audio_tracks import audio_track_name
from ..subtitles import format_time
from .search import search_key
from .timeline_thumbnails import TimelineThumbnails


MEDIA_DRAG = "application/x-mi-video-studio-media"
NAME_ROLE = Qt.ItemDataRole.UserRole + 1
SEARCH_ROLE = Qt.ItemDataRole.UserRole + 2
THUMBNAIL_ROLE = Qt.ItemDataRole.UserRole + 3


def media_kind(media):
    return "Imagen" if media.still else "Video" if media.has_video else "Audio"


def media_usages(edit):
    locations = {}
    if edit is not None:
        for index, clip in enumerate(edit.clips, 1):
            locations.setdefault(clip.media.path, []).append(f"Video principal · Clip {index}")
        for index, layer in enumerate(edit.overlays, 1):
            locations.setdefault(layer.media.path, []).append(f"Superposición {index}")
        for lane, track in enumerate(edit.audio_tracks):
            name = audio_track_name(track, lane)
            for part, clip in enumerate(track.clips, 1):
                locations.setdefault(clip.media.path, []).append(f"{name} · Clip {part}")
    return locations


def media_tracks(media):
    if media is None:
        return ()
    tracks = []
    if media.has_video:
        tracks.extend(("video", "overlay"))
    if media.has_audio:
        tracks.append("audio")
    return tuple(tracks)


class MediaList(QListWidget):
    def __init__(self):
        super().__init__()
        self.dragged_media = None
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setIconSize(QSize(52, 30))
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._terms = ()
        self._kind = ""
        self._locations = {}
        self._tools = None
        self.thumbnails = TimelineThumbnails(self)
        self.thumbnails.changed.connect(self._show_thumbnails)
        self._thumbnail_timer = QTimer(self, singleShot=True, interval=70)
        self._thumbnail_timer.timeout.connect(self._request_thumbnails)
        self.verticalScrollBar().valueChanged.connect(self.queue_thumbnails)

    def entries(self):
        return (self.item(row) for row in range(self.count()))

    def add_media(self, media):
        entry = QListWidgetItem()
        entry.setData(Qt.ItemDataRole.UserRole, media)
        self.set_media_name(entry, media.path.name)
        self.addItem(entry)
        self._filter_entry(entry)
        return entry

    def set_media_name(self, entry, name):
        entry.setData(NAME_ROLE, name)
        media = entry.data(Qt.ItemDataRole.UserRole)
        entry.setData(SEARCH_ROLE, search_key(f"{name} {media.path}"))
        self._describe(entry, self._locations.get(media.path, ()))

    def set_usages(self, locations):
        if locations == self._locations:
            return
        old, self._locations = self._locations, locations
        for entry in self.entries():
            path = entry.data(Qt.ItemDataRole.UserRole).path
            usages = locations.get(path, ())
            if usages != old.get(path, ()):
                self._describe(entry, usages)

    @staticmethod
    def _describe(entry, usages):
        media = entry.data(Qt.ItemDataRole.UserRole)
        kind = media_kind(media)
        if media.alpha:
            kind += " transparente"
        dimensions = f" · {media.width} × {media.height}" if media.has_video else ""
        duration = "" if media.still else f"{format_time(media.duration, precision=1)} · "
        count = f"{len(usages)} {'uso' if len(usages) == 1 else 'usos'}"
        entry.setText(f"{entry.data(NAME_ROLE)}\n{kind}{dimensions}\n{duration}{count}")
        lines = [str(media.path), f"{kind}{dimensions} · {duration}{count}", *usages[:8]]
        if len(usages) > 8:
            lines.append(f"Otros usos: {len(usages) - 8}")
        entry.setToolTip("\n".join(lines))

    def set_filter(self, text, kind):
        self._terms, self._kind = search_key(text).split(), kind
        current = self.currentItem()
        for entry in self.entries():
            self._filter_entry(entry)
        if current is not None and current.isHidden():
            self.setCurrentRow(-1)
        self.queue_thumbnails()

    def _filter_entry(self, entry):
        media = entry.data(Qt.ItemDataRole.UserRole)
        matches = (not self._kind or media_kind(media) == self._kind)
        entry.setHidden(not matches or any(term not in entry.data(SEARCH_ROLE) for term in self._terms))

    def set_thumbnail_tools(self, tools):
        if self._tools != tools:
            self._tools = tools
            self.queue_thumbnails()

    def queue_thumbnails(self):
        if not self.thumbnails.stopping:
            self._thumbnail_timer.start()

    def stop_thumbnails(self):
        self._thumbnail_timer.stop()
        self.thumbnails.stop()

    def _visible_entries(self):
        area = self.viewport().visibleRegion().boundingRect()
        if area.isEmpty():
            return
        first = self.itemAt(QPoint(area.center().x(), area.top()))
        if first is None:
            first = self.itemAt(QPoint(area.center().x(), area.top() + 2))
        if first is None:
            return
        for row in range(self.row(first), self.count()):
            item = self.item(row)
            if item.isHidden():
                continue
            box = self.visualItemRect(item)
            if box.top() > area.bottom():
                break
            if box.intersects(area):
                yield item

    def _request_thumbnails(self):
        self.thumbnails.prepare_media(self._tools, (entry.data(Qt.ItemDataRole.UserRole) for entry in self._visible_entries()))
        self._show_thumbnails()

    def _show_thumbnails(self):
        if self._tools is None or self.thumbnails.stopping:
            return
        for entry in self._visible_entries():
            image = self.thumbnails.get_media(self._tools, entry.data(Qt.ItemDataRole.UserRole))
            key = image.cacheKey() if image is not None else None
            if key != entry.data(THUMBNAIL_ROLE):
                entry.setData(THUMBNAIL_ROLE, key)
                entry.setIcon(QIcon(QPixmap.fromImage(image)) if image is not None else QIcon())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.queue_thumbnails()

    def showEvent(self, event):
        super().showEvent(event)
        self.queue_thumbnails()

    def startDrag(self, supported_actions):
        item = self.currentItem()
        media = item.data(Qt.ItemDataRole.UserRole) if item and not item.isHidden() else None
        if not media_tracks(media):
            return
        self.dragged_media = media
        mime = QMimeData()
        mime.setData(MEDIA_DRAG, b"media")
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.dragged_media = None
            drag.deleteLater()
