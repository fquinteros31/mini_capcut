import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from mi_video_studio.media import Tools, capture
try:
    from tests.qt_test_support import QtWindowTestCase
except ModuleNotFoundError:
    from qt_test_support import QtWindowTestCase


def wait_until(condition, *, timeout=5):
    from PySide6.QtTest import QTest

    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    if not condition():
        raise AssertionError("La operación de prueba no terminó.")


def discard_and_close(window):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    with patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard):
        if not window.close_complete:
            window.close()
        wait_until(lambda: window.close_complete, timeout=8)
    QTest.qWait(0)
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def drive_library(window, action, wait):
    from PySide6.QtCore import QTimer
    from mi_video_studio.ui.library_dialog import LibraryDialog

    execute = LibraryDialog.exec

    def open_dialog(dialog):
        QTimer.singleShot(0, action)
        return execute(dialog)

    with patch.object(LibraryDialog, "exec", open_dialog):
        window.library_button.click()
        wait()


@unittest.skipUnless(os.getenv("MVS_TEST_UI") == "1", "Prueba gráfica opcional con MVS_TEST_UI=1")
class InterfaceTests(QtWindowTestCase):
    def test_caption_canvas_renders_slide_at_project_height_and_accepts_drag(self):
        from dataclasses import replace
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import CaptionStyle, Cue
        from mi_video_studio.ui.layer_canvas import LayerCanvas

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-arrastre-desplazamiento-") as directory:
            source = Path(directory).resolve() / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=1",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            style = replace(CaptionStyle.from_base("Clásico"), slide_in_ms=700, slide_offset=28)
            edit = Edit(media, 0, 1, edge=0, style=style, caption_height=40, cues=(Cue(0, 1, "Prueba"),))
            canvas = LayerCanvas()
            canvas.resize(480, 280)
            canvas.set_caption_mode(True)
            canvas.show()
            moved = []

            def update(height):
                moved.append(height)
                canvas.show_scene(tools, replace(edit, caption_height=height), 0, 0)

            canvas.caption_positioned.connect(update)
            try:
                canvas.show_scene(tools, edit, 0, 0)
                wait_until(lambda: not canvas.caption_rect().isEmpty())
                self.assertEqual(canvas.loaded_request[1].caption_height, 40)
                start = canvas.caption_rect().center().toPoint()
                target = start + QPoint(0, -28)
                button = Qt.MouseButton.LeftButton
                QTest.mousePress(canvas, button, pos=start)
                QTest.mouseMove(canvas, target)
                QTest.mouseRelease(canvas, button, pos=target)
                self.assertEqual(len(moved), 1)
                self.assertGreater(moved[0], 40)
                wait_until(lambda: not canvas.caption_rect().isEmpty() and canvas.loaded_request[1].caption_height == moved[0])
                self.assertLess(canvas.caption_rect().center().y(), start.y() - 20)
            finally:
                canvas.stop()
                wait_until(lambda: canvas.jobs.cancel is None)
                canvas.close()
                app.processEvents()

    def test_caption_style_can_switch_between_progressive_and_current_word(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.caption_style import CaptionStyleDialog

        app = QApplication.instance() or QApplication([])
        media = Media(Path("sin-abrir.mp4"), 2, 320, 180, 30, False)
        cue = Cue(0, 1, "Hola mundo", (Word(0, 0.5, "Hola"), Word(0.6, 1, "mundo")))
        edit = Edit(media, 0, 2, cues=(cue,))
        picker = CaptionStyleDialog(None, None, edit, cue)
        picker.mode.setCurrentText("Resaltado progresivo")
        self.assertEqual(picker.selected_style.base, "Resaltado")
        self.assertTrue(picker.selected_style.progressive_highlight)
        self.assertTrue(picker.colors["highlight"].isEnabled())
        self.assertFalse(picker.animation_controls.isHidden())
        picker.mode.setCurrentText("Resaltado")
        self.assertFalse(picker.selected_style.progressive_highlight)
        self.assertTrue(picker.animation_controls.isHidden())
        picker.zoom_in_ms.setValue(420)
        picker.zoom_start.setValue(65)
        self.assertEqual((picker.selected_style.zoom_in_ms, picker.selected_style.zoom_start), (420, 65))
        self.assertTrue(picker.zoom_start.isEnabled())
        self.assertFalse(picker.animation_controls.isHidden())
        picker.zoom_in_ms.setValue(0)
        self.assertFalse(picker.zoom_start.isEnabled())
        self.assertTrue(picker.animation_controls.isHidden())
        picker.bounce_in_ms.setValue(420)
        picker.bounce_peak.setValue(128)
        self.assertEqual((picker.selected_style.bounce_in_ms, picker.selected_style.bounce_peak), (420, 128))
        self.assertTrue(picker.bounce_peak.isEnabled())
        self.assertFalse(picker.animation_controls.isHidden())
        picker.bounce_in_ms.setValue(0)
        self.assertFalse(picker.bounce_peak.isEnabled())
        self.assertTrue(picker.animation_controls.isHidden())
        picker.slide_in_ms.setValue(460)
        picker.slide_offset.setValue(-17)
        self.assertTrue(picker.selected_style.has_slide)
        self.assertEqual(picker.selected_style.slide_offset, -17)
        self.assertFalse(picker.animation_controls.isHidden())
        picker.slide_in_ms.setValue(0)
        self.assertFalse(picker.slide_offset.isEnabled())
        self.assertTrue(picker.animation_controls.isHidden())
        picker.reject()
        app.processEvents()

    def test_caption_style_preview_warns_about_missing_font_and_keeps_it_selected(self):
        from dataclasses import replace

        from PySide6.QtWidgets import QApplication

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import CaptionStyle, Cue
        from mi_video_studio.ui.caption_style import CaptionStyleDialog

        app = QApplication.instance() or QApplication([])
        media = Media(Path("sin-abrir.mp4"), 2, 320, 180, 30, False)
        cue = Cue(0, 1, "Hola mundo")
        style = replace(CaptionStyle.from_base("Clásico"), font="Impact", type_on_ms=600)
        edit = Edit(media, 0, 2, style=style, cues=(cue,))
        with patch("mi_video_studio.ui.caption_style.QFontDatabase") as fonts, \
                patch.object(CaptionStyleDialog, "_start"):
            fonts.families.return_value = ["ARIAL"]
            picker = CaptionStyleDialog(None, object(), edit, cue)
            self.assertFalse(picker.font_notice.isHidden())
            self.assertIn("Impact", picker.font_notice.text())
            self.assertEqual(picker.request[0].style, style)
            self.assertEqual(picker.type_on_ms.value(), 600)
            self.assertFalse(picker.animation_controls.isHidden())
            picker.animation_position.setValue(0)
            self.assertEqual(picker.request[1], 0)
            picker.type_on_ms.setValue(0)
            self.assertTrue(picker.animation_controls.isHidden())
            self.assertEqual(picker.selected_style.font, "Impact")
            picker.font_choice.setCurrentText("Arial")
            self.assertTrue(picker.font_notice.isHidden())
            picker.reject()
        app.processEvents()

    def test_caption_word_color_is_editable_without_touching_text_or_timing(self):
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QApplication, QColorDialog

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.dialogs import CaptionDialog, WordTimingDialog

        app = QApplication.instance() or QApplication([])
        media = Media(Path("sin-abrir.mp4"), 2, 320, 180, 30, False)
        cue = Cue(0, 1.5, "Hola tú", (Word(0.1004, 0.5, "Hola"), Word(0.7004, 1.2004, "tú")))
        edit = Edit(media, 0, 2, cues=(cue,))
        editor = CaptionDialog(None, (cue,), edit, selected=0)

        def choose(dialog):
            dialog.table.setCurrentCell(1, 3)
            with patch.object(QColorDialog, "getColor", return_value=QColor("#44AACC")):
                dialog._choose_color()
            dialog.accept()
            return dialog.result()

        with patch.object(WordTimingDialog, "exec", choose):
            editor._edit_words()
        editor.accept()
        (updated,) = editor.cues
        self.assertEqual(updated.text, cue.text)
        self.assertEqual(updated.words, (cue.words[0], Word(0.7004, 1.2004, "tú", "#44AACC")))

        reset = WordTimingDialog(None, updated)
        reset.table.setCurrentCell(1, 3)
        reset._reset_color()
        reset.accept()
        self.assertEqual(reset.cue, cue)
        app.processEvents()

    def test_brand_dictionary_profiles_review_rejection_and_undo(self):
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

        from mi_video_studio.brand_dictionary import Rule, read_profiles
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.brand_dictionary import SETTINGS_KEY, DictionaryDialog, DictionaryReviewDialog
        from mi_video_studio.ui.dialogs import CaptionDialog, SpeechDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-diccionario-ventana-") as directory:
            root = Path(directory).resolve()
            path = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=64x36:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac", path])
            media = tools.probe(path)
            original = Project((media,), Edit(media, 0, 2, edge=0, cues=(Cue(0, 1, "Anterior"),)))
            recognized = Cue(0, 1.2, "Sol, consola y sol.", (Word(0, 0.2, "Sol,"), Word(0.2, 0.55, "consola"),
                                                               Word(0.55, 0.7, "y"), Word(0.7, 1.2, "sol.")))
            window = MainWindow()
            ini = str(root / "settings.ini")
            window.settings = QSettings(ini, QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            entered = []

            def configure(dialog, profile, heard, desired):
                with patch.object(QInputDialog, "getText", return_value=(profile, True)):
                    dialog._create()
                dialog._add_rule()
                dialog.rules.item(0, 0).setText(heard)
                dialog.rules.item(0, 1).setText(desired)

            def review(dialog):
                self.assertEqual([change.heard for change in dialog.found], ["Sol", "sol"])
                self.assertFalse(dialog.apply.isEnabled())
                self.assertEqual(window.project_snapshot(), original)
                entered.append(True)
                dialog.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
                if len(entered) == 1:
                    dialog._keep()
                elif len(entered) == 2:
                    dialog.accept()
                else:
                    dialog.reject()
                return dialog.result()

            try:
                window.project_menu._show(original, None, False)
                dictionary = DictionaryDialog(window, window.settings)
                stale = DictionaryDialog(window, QSettings(ini, QSettings.Format.IniFormat))
                configure(dictionary, "Estudio", "sol", "SolPro")
                configure(dictionary, "Evento", "sol", "OtraMarca")
                dictionary.profile.setCurrentText("Estudio")
                dictionary.accept()
                self.assertEqual(dictionary.result(), dictionary.DialogCode.Accepted)
                configure(stale, "Borrador", "sol", "Borrador")
                with patch.object(QMessageBox, "warning") as conflict:
                    stale.accept()
                self.assertIn("cambió en otra ventana", conflict.call_args.args[2])
                stale.reject()
                reopened = QSettings(ini, QSettings.Format.IniFormat)
                profiles, active = read_profiles(reopened.value(SETTINGS_KEY, "", str))
                self.assertEqual(active, "Estudio")
                self.assertEqual(profiles, {"Estudio": (Rule("sol", "SolPro"),), "Evento": (Rule("sol", "OtraMarca"),)})
                self.assertEqual(window.project_snapshot(), original)

                with (patch.object(SpeechDialog, "exec", return_value=1),
                      patch.object(DictionaryReviewDialog, "exec", review),
                      patch.object(window, "_ready_for_ai", return_value=True),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
                      patch("mi_video_studio.ui.main_window.subtitles_from_audio", return_value=((recognized,), ""))):
                    window.transcribe_action.trigger()
                    wait_until(lambda: window.cues == (recognized,))
                    window.project_menu.undo()
                    self.assertEqual(window.project_snapshot(), original)
                    window.transcribe_action.trigger()
                    wait_until(lambda: window.cues[0].text == "Sol, consola y SolPro.")
                    self.assertEqual(window.cues[0].words[:3], recognized.words[:3])
                    self.assertEqual(window.cues[0].words[3], Word(0.7, 1.2, "SolPro."))
                    window.project_menu.undo()
                    self.assertEqual(window.project_snapshot(), original)
                    window.transcribe_action.trigger()
                    wait_until(lambda: len(entered) == 3)
                    self.assertEqual(window.project_snapshot(), original)

                editor = CaptionDialog(window, (recognized,), window.snapshot_edit())

                def review_editor(dialog):
                    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
                    dialog.accept()
                    return dialog.result()

                with patch.object(DictionaryReviewDialog, "exec", review_editor):
                    editor.brand_suggestions.click()
                self.assertEqual(editor._row_cue(0).text, "SolPro, consola y sol.")
                self.assertEqual(editor._row_cue(0).words[0], Word(0, 0.2, "SolPro,"))
                editor.reject()
                self.assertEqual(window.project_snapshot(), original)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_align_transcript_between_markers_reviews_crossings_and_undoes_once(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QPushButton

        from mi_video_studio.projects import Marker, Project
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.dialogs import AlignmentReviewDialog, SpeechDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-alinear-ventana-") as directory:
            root = Path(directory).resolve()
            path = root / "audio.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=64x36:r=30:d=32",
                     "-f", "lavfi", "-i", "sine=d=32", "-c:v", "libx264", "-c:a", "aac", path])
            media = tools.probe(path)
            before = Cue(0, 1, "Antes.", (Word(0, 1, "Antes."),))
            crossing = Cue(1.5, 2.5, "Cruza el inicio.")
            inside = Cue(3, 4, "Reemplazar.")
            after = Cue(6, 7, "Después.", (Word(6, 7, "Después."),))
            aligned = Cue(2.25, 5, "¡Texto exacto!", (Word(2.25, 3, "¡Texto"), Word(3, 5, "exacto!")))
            project = Project((media,), Edit(media, 0, 32, edge=0, cues=(before, crossing, inside, after)),
                              markers=(Marker(2000, "Entrada"), Marker(6000, "Salida")))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            reviews = []

            def choose_range(dialog):
                dialog.first.setValue(1)
                dialog.last.setValue(30.6)
                self.assertFalse(dialog.continue_button.isEnabled())
                markers = [button for button in dialog.findChildren(QPushButton) if button.menu()]
                markers[0].menu().actions()[0].trigger()
                markers[1].menu().actions()[1].trigger()
                self.assertEqual(dialog.fragment, (2, 6))
                dialog.transcript.setPlainText(aligned.text)
                dialog.accept()
                return dialog.result()

            def review(dialog):
                self.assertEqual(window.cues, project.edit.cues)
                self.assertFalse(dialog.apply.isEnabled())
                dialog.crossing_action.setCurrentIndex(1)
                self.assertFalse(dialog.apply.isEnabled())
                dialog.crossing_action.setCurrentIndex(2)
                self.assertTrue(dialog.apply.isEnabled())
                reviews.append(dialog.replacement())
                if len(reviews) == 2:
                    dialog.accept()
                return dialog.result()

            try:
                window.project_menu._show(project, None, False)
                with (patch.object(SpeechDialog, "exec", choose_range),
                      patch.object(AlignmentReviewDialog, "exec", review),
                      patch.object(window, "_ready_for_ai", return_value=True),
                      patch("mi_video_studio.ui.main_window.subtitles_from_audio", return_value=((aligned,), "")) as work):
                    window.align_action.trigger()
                    wait_until(lambda: len(reviews) == 1)
                    self.assertEqual(window.project_snapshot(), project)
                    window.align_action.trigger()
                    wait_until(lambda: window.cues == (before, aligned, after))
                    self.assertEqual(work.call_count, 2)
                    self.assertEqual(work.call_args.kwargs["fragment"], (2, 6))
                    self.assertEqual(work.call_args.kwargs["transcript"], aligned.text)
                self.assertEqual(window.snapshot_edit().style, project.edit.style)
                window.project_menu.undo()
                self.assertEqual(window.project_snapshot(), project)
                window.project_menu.redo()
                self.assertEqual(window.cues, (before, aligned, after))
                confirmed = window.project_snapshot()
                reopened = []

                def long_settings(dialog):
                    if dialog.long_alignment.isChecked():
                        self.assertEqual(dialog.fragment, (0, 31))
                        self.assertEqual(dialog.transcript.toPlainText(), aligned.text)
                        reopened.append(dialog.fragment)
                        return 0
                    dialog.first.setValue(0)
                    dialog.last.setValue(31)
                    self.assertFalse(dialog.continue_button.isEnabled())
                    dialog.long_alignment.setChecked(True)
                    self.assertTrue(dialog.continue_button.isEnabled())
                    dialog.transcript.setPlainText(aligned.text)
                    dialog.accept()
                    return dialog.result()

                def retry(dialog):
                    self.assertFalse(dialog.apply.isEnabled())
                    dialog.retry.click()
                    return dialog.result()

                with (patch.object(SpeechDialog, "exec", long_settings),
                      patch.object(AlignmentReviewDialog, "exec", retry),
                      patch.object(window, "_ready_for_ai", return_value=True),
                      patch("mi_video_studio.ui.main_window.subtitles_from_audio",
                            return_value=((), "Hay varias ubicaciones posibles.")) as work):
                    window.align_action.trigger()
                    wait_until(lambda: bool(reopened))
                    self.assertEqual(work.call_count, 1)
                    self.assertTrue(work.call_args.kwargs["long_alignment"])
                self.assertEqual(window.project_snapshot(), confirmed)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_transparent_video_menu_exports_png_sequence_with_selected_options(self):
        import json

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.projects import Project
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.png_sequence_dialog import PngSequenceDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-menu-secuencia-") as directory:
            root = Path(directory).resolve()
            source = root / "recorte.webm"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "color=red@0.5:s=96x54:r=30:d=0.5,format=yuva420p", "-f", "lavfi", "-i",
                     "sine=duration=0.5", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
                     "-auto-alt-ref", "0", "-c:a", "libopus", source])
            media = tools.probe(source)
            original = Project((media,))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            chosen = root / "Para animación"

            def settings(dialog):
                self.assertFalse(dialog.confirm.isEnabled())
                dialog.directory = root
                dialog.name.setText(chosen.name)
                dialog.fps.setCurrentText("24 FPS")
                dialog.audio.setChecked(False)
                self.assertTrue(dialog.confirm.isEnabled())
                self.assertIn("Espacio libre", dialog.status.text())
                with patch("mi_video_studio.ui.png_sequence_dialog.shutil.disk_usage", return_value=Mock(free=1)):
                    dialog._refresh()
                self.assertIn("menor que la estimación", dialog.status.text())
                return 1

            try:
                self.assertFalse(window.png_sequence_action.isEnabled())
                window.project_menu._show(original, None, False)
                window.library.setCurrentRow(0)
                self.assertTrue(window.png_sequence_action.isEnabled())
                with patch.object(PngSequenceDialog, "exec", settings):
                    window.png_sequence_action.trigger()
                wait_until(lambda: window.jobs.cancel is None and chosen.is_dir(), timeout=20)
                record = json.loads((chosen / "secuencia.json").read_text(encoding="utf-8"))
                self.assertEqual(record["fps"], {"numerador": 24, "denominador": 1})
                self.assertIsNone(record["audio"])
                self.assertEqual(len(tuple(chosen.glob("*.png"))), record["fotogramas"])
                self.assertEqual(window.project_snapshot(), original)
            finally:
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    discard_and_close(window)
                app.processEvents()

    def test_person_matte_review_changes_background_and_publishes_only_after_confirmation(self):
        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.matte_review_dialog import MatteReviewDialog
        from mi_video_studio.ui.matte_settings_dialog import MatteSettingsDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-revisar-recorte-") as directory:
            root = Path(directory).resolve()
            base_path, source_path, matte_path = root / "base.mp4", root / "fuente.mp4", root / "recorte.webm"
            for color, target in (("blue", base_path), ("red", source_path)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=2",
                         "-c:v", "libx264", target])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "color=red@0.5:s=160x90:r=30:d=1,format=yuva420p",
                     "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0", matte_path])
            base, original, matte = map(tools.probe, (base_path, source_path, matte_path))
            project = Project((base, original), Edit(base, 0, 2, edge=0))
            destination = root / "derivados"
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            opened, errors = [], []
            execute = MatteReviewDialog.exec

            def visit(dialog):
                opened.append(dialog)

                def interact():
                    try:
                        wait_until(dialog.confirm.isEnabled, timeout=15)
                        self.assertEqual(window.project_snapshot(), project)
                        self.assertFalse(destination.exists())
                        self.assertEqual(dialog.matte_view.background, "Damero")
                        self.assertLess(dialog.matte_view.image.pixelColor(80, 45).alpha(), 240)
                        colors = []
                        for name in ("Claro", "Oscuro", "Damero"):
                            dialog.background.setCurrentText(name)
                            self.assertEqual(dialog.matte_view.background, name)
                            self.assertIsNone(dialog.jobs.cancel)
                            painted = dialog.matte_view.grab().toImage()
                            colors.append(painted.pixelColor(painted.width() // 2, painted.height() // 2).blue())
                        self.assertGreater(colors[0], colors[1] + 60)
                        dialog.seek.setValue(300)
                        dialog.background.setCurrentText("Video de destino")
                        wait_until(dialog.confirm.isEnabled, timeout=15)
                        self.assertEqual(dialog.loaded, (300, True))
                        frame = dialog.matte_view.image
                        self.assertGreater(frame.pixelColor(1, 1).blue(), 200)
                        self.assertEqual(window.project_snapshot(), project)
                        if len(opened) == 1:
                            dialog.seek.setValue(500)
                            dialog._start()
                            dialog.reject()
                        else:
                            dialog.confirm.click()
                    except Exception as error:
                        errors.append(error)
                        dialog.reject()

                QTimer.singleShot(0, interact)
                return execute(dialog)

            try:
                window.project_menu._show(project, None, False)
                window.seek_timeline(0.4, exact=True)
                with (patch.object(MatteSettingsDialog, "exec", return_value=1),
                      patch.object(window, "_ready_for_ai", return_value=True),
                      patch("mi_video_studio.ui.main_window.remove_background", return_value=matte) as process,
                      patch("mi_video_studio.ai_runtime.derived_media_root", return_value=destination),
                      patch.object(MatteReviewDialog, "exec", visit)):
                    window._remove_background(original)
                    wait_until(lambda: bool(errors) or (len(opened) == 1 and window.jobs.cancel is None), timeout=20)
                    if errors:
                        raise errors[0]
                    self.assertEqual(window.project_snapshot(), project)
                    self.assertFalse(destination.exists())
                    window._remove_background(original)
                    wait_until(lambda: bool(errors) or (len(window.inspector.layers) == 1 and window.jobs.cancel is None),
                               timeout=20)
                    if errors:
                        raise errors[0]
                    self.assertEqual(process.call_count, 2)
                layer, = window.snapshot_edit().overlays
                self.assertEqual(layer.start, 0.4)
                self.assertEqual(layer.media.path.parent, destination)
                self.assertEqual(layer.media.path.read_bytes(), matte_path.read_bytes())
                window.project_menu.undo()
                self.assertEqual(window.project_snapshot(), project)
            finally:
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    discard_and_close(window)
                app.processEvents()

    def test_person_matte_trial_reviews_selected_time_and_restores_defaults(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.matte_settings import DEFAULT_MATTE_SETTINGS, MatteSettings
        from mi_video_studio.media import Media
        from mi_video_studio.ui.matte_settings_dialog import MatteReviewDialog, MatteSettingsDialog

        app = QApplication.instance() or QApplication([])
        media = Media(Path("original.mp4"), 7, 160, 90, 30, True)
        tools = object()
        dialog = MatteSettingsDialog(None, tools, media)
        reviewed = []

        def preview(engine, original, mode, settings, start, target, cancel, progress):
            target.write_bytes(b"temporal")
            return Media(target, 3, 160, 90, 30, True, alpha=True)

        def review(child):
            reviewed.append((child.original_start, child.matte.path, child.confirm))
            return 0

        try:
            dialog.show()
            dialog.edge_smoothing.setValue(60)
            dialog.stabilization.setValue(45)
            dialog.start.setValue(2.2)
            with (patch("mi_video_studio.ui.matte_settings_dialog.preview_background", side_effect=preview) as process,
                  patch.object(MatteReviewDialog, "exec", review)):
                dialog.preview.click()
                self.assertFalse(dialog.confirm.isEnabled())
                wait_until(lambda: bool(reviewed) and dialog.jobs.cancel is None)
            self.assertEqual(process.call_args.args[:5], (tools, media, "Equilibrado", MatteSettings(60, 45), 2.2))
            start, sample, confirmation = reviewed[0]
            self.assertEqual(start, 2.2)
            self.assertIsNone(confirmation)
            self.assertFalse(sample.exists())
            self.assertTrue(dialog.confirm.isEnabled())
            dialog.reset.click()
            self.assertEqual(dialog.settings(), DEFAULT_MATTE_SETTINGS)
            self.assertEqual(dialog.start.value(), 2.2)
        finally:
            dialog.reject()
            app.processEvents()

    def test_overlay_loop_controls_adjust_cycle_separately_from_layer_duration(self):
        from dataclasses import replace

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.overlay_geometry import OverlayLoop
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import Edit, Overlay
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-controles-bucle-") as directory:
            root = Path(directory).resolve()
            source, still_path = root / "base.mp4", root / "capa.png"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-c:v", "libx264", source])
            capture([tools.ffmpeg, "-v", "error", "-i", source, "-frames:v", "1", "-threads", "1", still_path])
            base, still = tools.probe(source), tools.probe(still_path)
            layer = Overlay(base, 0.2, 0.8)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            try:
                project = Project((base, still), Edit(base, 0, 2, edge=0, overlay=layer,
                                                       extra_overlays=(replace(layer, media=still),)))
                window.project_menu._show(project, None, False)
                window.select_layer(1)
                inspector = window.inspector
                self.assertFalse(inspector.layer_loop.isEnabled())
                window.select_layer(0)
                self.assertFalse(inspector.layer_loop.isChecked())
                inspector.layer_loop.click()
                inspector.loop_origin.setValue(0.3)
                inspector.loop_cycle.setValue(0.4)
                inspector.layer_duration.setValue(1.7)
                edited = window.project_snapshot()
                self.assertEqual(edited.edit.overlay, replace(layer, source_start=0.3, duration=1.7, loop=OverlayLoop(0.4)))
                block = window.timeline.blocks["overlay", 0][0]
                self.assertAlmostEqual(block.end, 1.9)
                saved = save_project(root / "bucle.mvs", edited)
                self.assertEqual(load_project(saved, tools, Event(), lambda _: None), edited)
                wait_until(lambda: not window.project_menu.history_timer.isActive())
                inspector.layer_loop.click()
                self.assertIsNone(window.snapshot_edit().overlay.loop)
                window.project_menu.undo()
                self.assertEqual(window.project_snapshot(), edited)
            finally:
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    discard_and_close(window)
                app.processEvents()

    def test_media_context_background_actions_and_removal_at_end_of_timeline(self):
        from PySide6.QtCore import QPoint, QSettings, QTimer
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-menu-medios-") as directory:
            root = Path(directory).resolve()
            base, source = root / "base.mp4", root / "capa.mp4"
            for path, color, duration in ((base, "blue", 3), (source, "lime", 1)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d={duration}",
                         "-c:v", "libx264", path])
            files = {path: path.read_bytes() for path in (base, source)}
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.show()

            def choose(label, open_menu):
                found = []

                def pick():
                    menu = app.activePopupWidget()
                    if isinstance(menu, QMenu):
                        action = next((item for item in menu.actions() if item.text() == label), None)
                        menu.close()
                        if action is not None and action.isEnabled():
                            found.append(action.text())
                            action.trigger()

                QTimer.singleShot(0, pick)
                open_menu()
                self.assertEqual(found, [label])

            def menu_for(row):
                item = window.library.item(row)
                window.library.scrollToItem(item)
                window.media_menu(window.library.visualItemRect(item).center())

            try:
                window.import_media([base, source])
                wait_until(lambda: window.jobs.cancel is None and window.library.count() == 2)
                with patch.object(window, "_remove_background") as matte:
                    choose("Quitar fondo de una persona…", lambda: menu_for(1))
                    self.assertEqual(matte.call_args.args[0].path, source)
                window.seek_timeline(window.timeline.duration, exact=True)
                choose("Quitar fondo verde como superposición", lambda: menu_for(1))
                layer, = window.snapshot_edit().overlays
                self.assertTrue(layer.chroma)
                self.assertEqual(layer.start, 2)
                self.assertEqual(window.timeline.time, 2)
                timeline = window.timeline
                lane = QPoint(20, timeline.ruler_height + timeline.row_height + 12)
                choose("Quitar capa", lambda: QApplication.sendEvent(timeline, QContextMenuEvent(
                    QContextMenuEvent.Reason.Mouse, lane, timeline.mapToGlobal(lane))))
                self.assertEqual(window.snapshot_edit().overlays, ())
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().overlays, (layer,))
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
                    choose("Quitar del proyecto…", lambda: menu_for(1))
                self.assertEqual(window.snapshot_edit().overlays, (layer,))
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    choose("Quitar del proyecto…", lambda: menu_for(1))
                    self.assertEqual(window.snapshot_edit().overlays, ())
                    self.assertEqual(window.library.count(), 1)
                    choose("Quitar del proyecto…", lambda: menu_for(0))
                self.assertIsNone(window.project_snapshot().edit)
                self.assertEqual(window.library.count(), 0)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().base.path, base)
                self.assertEqual({path: path.read_bytes() for path in files}, files)
            finally:
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    discard_and_close(window)
                app.processEvents()

    def test_leaving_canvas_refreshes_the_edit_and_timeline_plays_from_its_head(self):
        from dataclasses import replace

        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, Overlay
        from mi_video_studio.ui.main_window import MainWindow
        from test_export import raw_video

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-reproducir-edicion-") as directory:
            root = Path(directory).resolve()
            source, overlay = root / "base.mp4", root / "capa.mp4"
            for path, color in ((source, "blue"), (overlay, "red")):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=3",
                         "-c:v", "libx264", path])
            base, media = tools.probe(source), tools.probe(overlay)
            layer = Overlay(media, 0, 3, scale=100, opacity=0)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.preview.audio.setMuted(True)
            window.show()
            try:
                window.restore_project(Project((base, media), Edit(base, 0, 3, edge=0, overlay=layer)))
                window.seek_timeline(1, exact=True)
                wait_until(lambda: window.preview.segment is not None, timeout=25)
                old = window.preview.player.source()
                window.toggle_layer_canvas(True)
                window.transform_layer(0, replace(layer, opacity=100))
                window.toggle_layer_canvas(False)
                wait_until(lambda: window.preview.segment is not None and window.preview.player.source() != old,
                           timeout=25)
                edited = Path(window.preview.player.source().toLocalFile())
                self.assertGreater(raw_video(tools, edited, 0.15)[0], 220)
                self.assertAlmostEqual(window.timeline.time, 1)
                window.preview.play.click()
                self.assertEqual(Path(window.preview.player.source().toLocalFile()), source)
                self.assertFalse(window.preview.edition)
                window.seek_timeline(1.5, exact=True)
                window.timeline_play.click()
                wait_until(lambda: window.preview.edition and window.preview.player.isPlaying(), timeout=25)
                self.assertGreaterEqual(window.preview.player.position(), 1490)
                self.assertLess(window.preview.player.position(), 2300)
                window.timeline.setFocus()
                QTest.keyClick(window.timeline, Qt.Key.Key_Space)
                self.assertFalse(window.preview.player.isPlaying())
                self.assertGreaterEqual(window.timeline.time, 1.5)
            finally:
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    discard_and_close(window)
                app.processEvents()

    def test_chroma_controls_compare_without_editing_and_reset_the_selected_layer(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QApplication, QColorDialog, QMessageBox

        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import ChromaSettings, DEFAULT_CHROMA, Edit, Overlay
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-controles-chroma-") as directory:
            root = Path(directory).resolve()
            base_path, layer_path = root / "base.mp4", root / "capa.mp4"
            for color, path in (("blue", base_path), ("0xFF00FF", layer_path)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=1",
                         "-c:v", "libx264", path])
            base, foreground = tools.probe(base_path), tools.probe(layer_path)
            layer = Overlay(foreground, 0, 0.8, scale=100)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.preview.audio.setMuted(True)
            window.show()
            try:
                window.project_menu._show(Project((base, foreground), Edit(base, 0, 1, edge=0, overlay=layer)),
                                          None, False)
                window.select_layer(0)
                inspector = window.inspector
                self.assertFalse(inspector.chroma_color.isEnabled())
                inspector.chroma.click()
                self.assertEqual(inspector.chroma_color.text(), DEFAULT_CHROMA.color)
                with patch.object(QColorDialog, "getColor", return_value=QColor("#ff00ff")):
                    inspector.chroma_color.click()
                inspector.chroma_similarity.setValue(9)
                inspector.chroma_blend.setValue(4)
                applied = window.project_snapshot()
                expected = ChromaSettings("#FF00FF", 9, 4)
                self.assertEqual(applied.edit.overlay.chroma_settings, expected)
                window.preview.layers.click()
                canvas = window.preview.canvas

                def center():
                    wait_until(lambda: not canvas.image.isNull() and canvas.loaded_request == canvas.request, timeout=15)
                    return canvas.image.pixelColor(canvas.image.width() // 2, canvas.image.height() // 2)

                self.assertLess(center().red(), 25)
                button = window.preview.chroma_comparison
                self.assertTrue(button.isVisible())
                button.click()
                self.assertGreater(center().red(), 220)
                self.assertEqual(window.project_snapshot(), applied)
                button.click()
                self.assertLess(center().red(), 25)
                saved = save_project(root / "guardado.mvs", window.project_snapshot())
                self.assertEqual(load_project(saved, tools, Event(), lambda _: None).edit.overlay.chroma_settings, expected)
                inspector.chroma_reset.click()
                self.assertTrue(window.snapshot_edit().overlay.chroma)
                self.assertIsNone(window.snapshot_edit().overlay.chroma_settings)
                self.assertEqual(inspector.chroma_color.text(), DEFAULT_CHROMA.color)
                self.assertGreater(center().red(), 220)
            finally:
                with (patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    window.close()
                    wait_until(lambda: window.close_complete, timeout=20)
                app.processEvents()

    def test_library_transfer_actions_choose_cards_and_confirm_before_writing(self):
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.library import list_entries, save_asset
        from mi_video_studio.ui.library_dialog import LibraryExportDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-dialogo-transferir-") as directory:
            root = Path(directory).resolve()
            source = root / "original.png"
            bundle = root / "Para compartir"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=48x32",
                     "-frames:v", "1", "-threads", "1", source])
            media = tools.probe(source)
            location = root / "emisora"
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            errors = []

            def visit(action, ready):
                def interact():
                    dialog = app.activeModalWidget()
                    try:
                        action(dialog)
                    except Exception as error:
                        errors.append(error)
                        dialog.reject()

                drive_library(window, interact, lambda: wait_until(
                    lambda: bool(errors) or (window.jobs.cancel is None and ready()), timeout=20))
                if errors:
                    raise errors[0]

            def setup_export(dialog):
                dialog.directory = root
                dialog.name.setText(bundle.name)
                for index in range(dialog.items.count()):
                    item = dialog.items.item(index)
                    item.setCheckState(Qt.CheckState.Checked if item.text() == "Segunda" else Qt.CheckState.Unchecked)
                self.assertTrue(dialog.confirm.isEnabled())
                self.assertEqual([entry.name for entry in dialog.selected()], ["Segunda"])
                return True

            confirmations = []

            def review(_, title, summary, *_buttons):
                self.assertEqual(title, "Importar biblioteca")
                self.assertIn("Fichas que se añadirán    1", summary)
                self.assertEqual(list_entries(), ())
                confirmations.append(summary)
                return (QMessageBox.StandardButton.Cancel if len(confirmations) == 1
                        else QMessageBox.StandardButton.Yes)

            try:
                with patch("mi_video_studio.library.library_root", side_effect=lambda: location):
                    save_asset(media, "Primera", "", "", Event(), lambda _: None)
                    shared = save_asset(media, "Segunda", "", "", Event(), lambda _: None)
                    with patch.object(LibraryExportDialog, "exec", setup_export):
                        visit(lambda dialog: dialog.export_button.click(), bundle.is_dir)
                    location = root / "receptora"
                    with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(bundle)),
                          patch.object(QMessageBox, "question", review)):
                        visit(lambda dialog: dialog.import_button.click(), lambda: len(confirmations) == 1)
                        self.assertFalse(location.exists())
                        visit(lambda dialog: dialog.import_button.click(), lambda: list_entries() == (shared,))
                    self.assertEqual(len(confirmations), 2)
            finally:
                with (patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    window.close()
                    wait_until(lambda: window.close_complete, timeout=20)
                app.processEvents()

    def test_save_grouped_layer_as_meme_and_reuse_after_reopening_the_library(self):
        from dataclasses import replace

        from PySide6.QtCore import QPoint, QSettings, QTimer
        from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

        from mi_video_studio.library import MemeSettings, asset_path, list_entries
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import Edit, Overlay, export_mp4
        from mi_video_studio.ui.library_dialog import LibraryMetadataDialog
        from mi_video_studio.ui.main_window import MainWindow
        from test_export import raw_video

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-guardar-capa-") as directory:
            root = Path(directory).resolve()
            base_path, source = root / "base.mp4", root / "reaccion.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=3",
                     "-c:v", "libx264", base_path])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "color=lime:s=160x90:r=30:d=2,drawbox=40:20:80:50:red:fill:enable='gte(t,0.5)'",
                     "-f", "lavfi", "-i", "sine=frequency=880:duration=2", "-c:v", "libx264",
                     "-c:a", "aac", source])
            original_bytes = source.read_bytes()
            base, media = tools.probe(base_path), tools.probe(source)
            layer = Overlay(media, 0.4, 0.8, scale=60, x=25, y=70, volume=65, chroma=True, opacity=72,
                            source_start=0.6, group_id=7)
            other = replace(layer, start=2.8, duration=0.2, opacity=0, volume=0)
            edit = Edit(base, 0, 3, edge=0, overlay=layer, extra_overlays=(other,))
            original = Project((base, media), edit)
            target = save_project(root / "original.mvs", original)
            before = export_mp4(tools, edit, root / "antes.mp4", Event(), lambda _: None)

            def audio(path):
                return capture([tools.ffmpeg, "-v", "error", "-i", path, "-vn", "-f", "s16le", "-"],
                               binary=True)

            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.preview.audio.setMuted(True)
            window.show()

            def visit(action, ready=lambda: True):
                finished, errors = [], []

                def interact():
                    dialog = app.activeModalWidget()
                    try:
                        action(dialog)
                    except Exception as error:
                        errors.append(error)
                        dialog.reject()
                    finally:
                        finished.append(True)

                drive_library(window, interact, lambda: wait_until(
                    lambda: bool(errors) or (bool(finished) and window.jobs.cancel is None and ready()), timeout=25))
                if errors:
                    raise errors[0]

            def metadata(dialog):
                dialog.name.setText("Reacción guardada")
                dialog.category.setText("Reacciones")
                dialog.tags.setText("rápida")
                self.assertTrue(dialog.chroma.isChecked())
                return True

            def select_save():
                menu = app.activePopupWidget()
                if isinstance(menu, QMenu):
                    action = next((item for item in menu.actions() if item.text() == "Guardar capa como meme…"), None)
                    menu.close()
                    if action is not None:
                        action.trigger()

            try:
                with patch("mi_video_studio.library.library_root", return_value=root / "biblioteca"):
                    window.project_menu._show(original, target, False)
                    block = window.timeline.blocks["overlay", 0][0]
                    window.timeline._select_block(block)
                    self.assertIn(block.selection, window.timeline.group_selection)
                    with patch.object(LibraryMetadataDialog, "exec", metadata):
                        QTimer.singleShot(0, select_save)
                        window.timeline_menu(block, block.start, window.timeline.mapToGlobal(QPoint(250, 30)))
                    wait_until(lambda: window.jobs.cancel is None, timeout=20)
                    entry, = list_entries()
                    settings = MemeSettings.from_overlay(layer)
                    self.assertEqual(entry.settings, settings)
                    self.assertTrue(entry.chroma)
                    self.assertEqual(window.snapshot_edit(), edit)

                    def edit_card(dialog):
                        dialog.search.setText("rapida")
                        self.assertEqual(dialog.items.count(), 1)

                        def rename(fields):
                            fields.name.setText("Reacción editada")
                            return True

                        with patch.object(LibraryMetadataDialog, "exec", rename):
                            dialog.edit.click()
                        dialog.reject()

                    visit(edit_card)
                    updated, = list_entries()
                    self.assertEqual(updated, replace(entry, name="Reacción editada"))
                    stored = asset_path(updated)
                    self.assertEqual(stored.read_bytes(), original_bytes)

                    window.project_menu._show(Project((base,), Edit(base, 0, 3, edge=0)), None, False)
                    window.seek_timeline(0.5, exact=True)

                    def quick_insert(dialog):
                        self.assertIsNone(dialog.preview.media)
                        dialog.use.click()

                    visit(quick_insert, lambda: len(window.inspector.layers) == 1)
                    first = window.inspector.layers[0]
                    self.assertEqual((first.start, first.group_id, first.media.path), (0.5, 0, stored))
                    self.assertEqual(MemeSettings.from_overlay(first), settings)
                    self.assertTrue(first.chroma)
                    window.seek_timeline(1.8, exact=True)

                    def preview_insert(dialog):
                        panel = dialog.preview
                        wait_until(lambda: panel.media is not None, timeout=15)
                        self.assertAlmostEqual(panel.source_start.value(), 0.6)
                        self.assertAlmostEqual(panel.source_end.value(), 1.4)
                        self.assertEqual((panel.opacity.value(), panel.volume.value()), (72, 65))
                        self.assertTrue(panel.chroma.isChecked())
                        dialog.use.click()

                    visit(preview_insert, lambda: len(window.inspector.layers) == 2)
                    self.assertEqual(window.inspector.layers, (first, replace(first, start=1.8)))
                    window.project_menu.undo()
                    self.assertEqual(window.inspector.layers, (first,))

                    def remove_card(dialog):
                        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                            dialog.remove.click()
                        self.assertEqual(dialog.items.count(), 0)
                        dialog.reject()

                    visit(remove_card)
                    self.assertEqual(list_entries(), ())
                    self.assertTrue(stored.is_file())
                    reused = export_mp4(tools, window.snapshot_edit(), root / "reutilizado.mp4", Event(), lambda _: None)
                    self.assertTrue(tools.probe(reused).has_audio)
                    reopened = load_project(target, tools, Event(), lambda _: None)
                    after = export_mp4(tools, reopened.edit, root / "despues.mp4", Event(), lambda _: None)
                    self.assertEqual(raw_video(tools, after, 0.7), raw_video(tools, before, 0.7))
                    self.assertEqual(audio(after), audio(before))
                    self.assertEqual(source.read_bytes(), original_bytes)
            finally:
                with (patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    window.close()
                    wait_until(lambda: window.close_complete, timeout=20)
                app.processEvents()

    def test_meme_preview_matches_the_layer_inserted_with_trim_volume_and_chroma(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.library import save_asset
        from mi_video_studio.overlay_geometry import overlay_box
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import Edit, export_mp4
        from mi_video_studio.ui.library_dialog import LibraryPreferences
        from mi_video_studio.ui.main_window import MainWindow
        from test_export import raw_video

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-meme-vista-edicion-") as directory:
            root = Path(directory).resolve()
            backdrop, source = root / "base.mp4", root / "meme.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=3",
                     "-c:v", "libx264", backdrop])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=0x00FF00:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=duration=2", "-vf",
                     "drawbox=x=40:y=20:w=80:h=50:color=red:t=fill:enable='gte(t,1)'", "-c:v", "libx264",
                     "-c:a", "aac", source])
            base, media = tools.probe(backdrop), tools.probe(source)
            original = Project((base,), Edit(base, 0, 3, edge=0))
            original_bytes = source.read_bytes()
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            window.preview.audio.setMuted(True)
            window.show()
            errors, folders = [], []

            def adjust_and_insert():
                dialog = app.activeModalWidget()
                try:
                    panel = dialog.preview
                    panel.audio.setMuted(True)
                    wait_until(lambda: panel.media is not None, timeout=15)
                    panel.source_start.setValue(1)
                    panel.duration.setValue(0.6)
                    self.assertAlmostEqual(panel.source_end.value(), 1.6)
                    panel.opacity.setValue(60)
                    panel.volume.setValue(35)
                    panel.chroma.setChecked(True)
                    self.assertEqual(window.project_snapshot(), original)
                    panel.play.click()
                    wait_until(lambda: panel.path is not None, timeout=15)
                    sink = panel.video.videoSink()
                    wait_until(lambda: sink.videoFrame().isValid(), timeout=10)
                    sample = panel.path
                    folders.append(sample.parent)
                    probe = tools.probe(sample)
                    self.assertTrue(probe.has_audio)
                    self.assertAlmostEqual(probe.duration, 0.6, delta=0.05)
                    frame = raw_video(tools, sample, 0.2)
                    center = (probe.height // 2 * probe.width + probe.width // 2) * 3
                    self.assertGreater(frame[center], 125)
                    self.assertLess(frame[center + 1], 60)
                    self.assertLess(max(frame[:3]) - min(frame[:3]), 20)
                    dialog.use.click()
                except Exception as error:
                    errors.append(error)
                    dialog.reject()

            try:
                window.project_menu._show(original, root / "proyecto.mvs", False)
                window.seek_timeline(0.5, exact=True)
                with patch("mi_video_studio.library.library_root", return_value=root / "biblioteca"):
                    entry = save_asset(media, "Meme recortable", "", "", Event(), lambda _: None)
                    drive_library(window, adjust_and_insert, lambda: wait_until(
                        lambda: bool(errors) or (len(window.inspector.layers) == 1 and window.jobs.cancel is None),
                        timeout=25))
                    if errors:
                        raise errors[0]
                    self.assertEqual(LibraryPreferences(window.settings).recent_use(), (entry.identifier,))
                    self.assertFalse(folders[0].exists())
                    edit = window.snapshot_edit()
                    layer = edit.overlays[0]
                    self.assertAlmostEqual(layer.start, 0.5)
                    self.assertAlmostEqual(layer.source_start, 1)
                    self.assertAlmostEqual(layer.duration, 0.6)
                    self.assertEqual((layer.opacity, layer.volume, layer.chroma), (60, 35, True))
                    saved = save_project(root / "guardado.mvs", window.project_snapshot())
                    self.assertEqual(load_project(saved, tools, Event(), lambda _: None).edit, edit)
                    target = export_mp4(tools, edit, root / "salida.mp4", Event(), lambda _: None)
                    frame = raw_video(tools, target, 0.7)
                    width, height = edit.dimensions()
                    x, y, w, h = overlay_box(layer, (width, height))
                    center = ((y + h // 2) * width + x + w // 2) * 3
                    corner = ((y + 2) * width + x + 2) * 3
                    self.assertGreater(frame[center], 130)
                    self.assertGreater(frame[center + 2], 50)
                    self.assertGreater(frame[corner + 2], 175)
                    self.assertTrue(tools.probe(target).has_audio)
                    self.assertEqual(source.read_bytes(), original_bytes)

                    def adjust_primary():
                        dialog = app.activeModalWidget()
                        try:
                            panel = dialog.preview
                            wait_until(lambda: panel.media is not None, timeout=15)
                            self.assertFalse(panel.opacity.isEnabled())
                            panel.source_start.setValue(0.5)
                            panel.source_end.setValue(1.5)
                            panel.volume.setValue(45)
                            dialog.use.click()
                        except Exception as error:
                            errors.append(error)
                            dialog.reject()

                    window.project_menu._show(Project(), None, False)
                    drive_library(window, adjust_primary, lambda: wait_until(
                        lambda: bool(errors) or (window.inspector.base is not None and window.jobs.cancel is None),
                        timeout=25))
                    if errors:
                        raise errors[0]
                    first = window.snapshot_edit().clips[0]
                    self.assertEqual((first.start, first.end, first.volume), (0.5, 1.5, 45))
            finally:
                with (patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    window.close()
                    wait_until(lambda: window.close_complete, timeout=20)
                app.processEvents()

    def test_meme_preview_ignores_cancelled_selection_and_recognizes_image_alpha(self):
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.library import inspect_library, save_asset
        from mi_video_studio.ui.meme_preview import MemePreview

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-meme-alfa-") as directory:
            root = Path(directory).resolve()
            opaque, translucent = root / "opaco.png", root / "alfa.png"
            image = QImage(80, 60, QImage.Format.Format_RGB32)
            image.fill(QColor("orange"))
            self.assertTrue(image.save(str(opaque)))
            image = QImage(80, 60, QImage.Format.Format_ARGB32)
            image.fill(QColor(255, 0, 0, 128))
            self.assertTrue(image.save(str(translucent)))
            with patch("mi_video_studio.library.library_root", return_value=root / "biblioteca"):
                first = save_asset(tools.probe(opaque), "Primero", "", "", Event(), lambda _: None)
                second = save_asset(tools.probe(translucent), "Segundo", "", "", Event(), lambda _: None, chroma=True)
                cards = {card.entry.identifier: card for card in inspect_library().cards}
                started, release = Event(), Event()
                cancellations = []
                actual_probe = Tools.probe

                def staged_probe(_tools, path, cancel=None, **kwargs):
                    result = actual_probe(_tools, path, cancel, **kwargs)
                    if Path(path).name == first.asset:
                        started.set()
                        release.wait(6)
                        cancellations.append(cancel.is_set())
                    return result

                panel = MemePreview(tools, 30, True)
                panel.audio.setMuted(True)
                try:
                    with patch.object(Tools, "probe", staged_probe):
                        panel.select(cards[first.identifier])
                        wait_until(started.is_set, timeout=15)
                        panel.select(cards[second.identifier])
                        release.set()
                        wait_until(lambda: panel.media is not None and panel.jobs.cancel is None, timeout=15)
                    self.assertEqual(cancellations, [True])
                    self.assertEqual(panel.media.path.name, second.asset)
                    self.assertTrue(panel.media.alpha)
                    self.assertFalse(panel.chroma.isChecked())
                    self.assertFalse(panel.chroma.isEnabled())
                    self.assertIn("transparencia", panel.status.text())
                    self.assertFalse(panel.source_start.isEnabled())
                    self.assertFalse(panel.source_end.isEnabled())
                    panel.duration.setValue(0.5)
                    self.assertEqual(panel.draft().duration, 0.5)
                    started.clear()
                    release.clear()
                    discarded = []

                    def staged_render(_tools, _layer, _fps, target, cancel, _progress):
                        started.set()
                        release.wait(6)
                        cancellations.append(cancel.is_set())
                        target.write_bytes(b"resultado descartado")
                        discarded.append(target)
                        return target

                    with patch("mi_video_studio.ui.meme_preview.render_meme_preview", staged_render):
                        panel.play.click()
                        wait_until(started.is_set, timeout=15)
                        panel.select(cards[first.identifier])
                        release.set()
                        wait_until(lambda: panel.media is not None and panel.jobs.cancel is None, timeout=15)
                    self.assertEqual(cancellations, [True, True])
                    self.assertEqual(panel.media.path.name, first.asset)
                    self.assertIsNone(panel.path)
                    self.assertFalse(discarded[0].exists())
                finally:
                    release.set()
                    wait_until(panel.stop, timeout=15)
                    app.processEvents()

    def test_meme_library_filters_favorites_and_records_only_inserted_cards(self):
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.library import asset_path, save_asset
        from mi_video_studio.ui.library_dialog import LibraryPreferences
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-memes-favoritos-") as directory:
            root = Path(directory).resolve()
            library = root / "biblioteca"
            first_file, damaged_file = root / "primero.png", root / "segundo.png"
            image = QImage(80, 60, QImage.Format.Format_RGB32)
            image.fill(0xFF227744)
            self.assertTrue(image.save(str(first_file)))
            image.fill(0xFF552299)
            self.assertTrue(image.save(str(damaged_file)))
            original = first_file.read_bytes()
            media, varied = tools.probe(first_file), tools.probe(damaged_file)
            settings_file = root / "ajustes.ini"
            window = MainWindow()
            window.settings = QSettings(str(settings_file), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            preferences = LibraryPreferences(window.settings)
            window.show()

            def names(dialog):
                return [dialog.items.item(i).data(Qt.ItemDataRole.UserRole).entry.name
                        for i in range(dialog.items.count())]

            def visit(action, ready=lambda: True):
                finished, errors = [], []

                def interact():
                    dialog = app.activeModalWidget()
                    try:
                        action(dialog)
                    except Exception as error:
                        errors.append(error)
                        dialog.reject()
                    finally:
                        finished.append(True)

                drive_library(window, interact, lambda: wait_until(
                    lambda: bool(errors) or (bool(finished) and window.jobs.cancel is None and ready()), timeout=15))
                if errors:
                    raise errors[0]

            try:
                with patch("mi_video_studio.library.library_root", return_value=library):
                    alfa = save_asset(media, "Alfa", "reaccion", "sorpresa", Event(), lambda _: None)
                    animo = save_asset(media, "Ánimo", "Reacción", "rápido", Event(), lambda _: None)
                    zeta = save_asset(varied, "Zeta", "", "", Event(), lambda _: None)
                    records = {path: path.read_bytes() for path in library.glob("*.json")}

                    def filters(dialog):
                        self.assertEqual(names(dialog), ["Alfa", "Ánimo", "Zeta"])
                        self.assertEqual(dialog.category.count(), 3)
                        dialog.category.setCurrentIndex(dialog.category.findData("reaccion"))
                        self.assertEqual(names(dialog), ["Alfa", "Ánimo"])
                        dialog.search.setText("rapido")
                        self.assertEqual(names(dialog), ["Ánimo"])
                        dialog.favorite.click()
                        self.assertTrue(dialog.favorite.isChecked())
                        dialog.search.clear()
                        dialog.favorites_only.setChecked(True)
                        self.assertEqual(names(dialog), ["Ánimo"])
                        self.assertTrue(dialog.items.item(0).text().startswith("★ "))
                        dialog.reject()

                    visit(filters)
                    self.assertEqual(preferences.favorites(), {animo.identifier})
                    self.assertEqual(preferences.recent_use(), ())

                    def insert(name):
                        def pick(dialog):
                            dialog.search.setText(name)
                            self.assertEqual(dialog.items.count(), 1)
                            dialog.use.click()
                        return pick

                    visit(insert("animo"), lambda: preferences.recent_use() == (animo.identifier,))
                    visit(insert("alfa"), lambda: preferences.recent_use() == (alfa.identifier, animo.identifier))
                    visit(insert("animo"), lambda: preferences.recent_use() == (animo.identifier, alfa.identifier))
                    self.assertEqual(len(window.inspector.layers), 2)
                    self.assertEqual(alfa.asset, animo.asset)

                    # Un archivo manipulado después de guardarlo conserva su ficha, pero no puede insertarse.
                    stored = asset_path(zeta)
                    data = stored.read_bytes()
                    stored.write_bytes(data[:-1] + bytes((data[-1] ^ 1,)))
                    with patch.object(QMessageBox, "warning") as warning:
                        visit(insert("zeta"), lambda: warning.called)
                        self.assertIn("dañado", warning.call_args.args[2])
                    self.assertEqual(len(window.inspector.layers), 2)

                    window.settings.sync()
                    window.settings = QSettings(str(settings_file), QSettings.Format.IniFormat)
                    self.assertEqual(LibraryPreferences(window.settings).favorites(), {animo.identifier})
                    self.assertEqual(LibraryPreferences(window.settings).recent_use(), (animo.identifier, alfa.identifier))

                    def check_reopened(dialog):
                        dialog.order.setCurrentIndex(dialog.order.findData(True))
                        self.assertEqual(names(dialog), ["Ánimo", "Alfa", "Zeta"])
                        dialog.category.setCurrentIndex(dialog.category.findData(""))
                        self.assertEqual(names(dialog), ["Zeta"])
                        dialog.category.setCurrentIndex(0)
                        dialog.favorites_only.setChecked(True)
                        self.assertEqual(names(dialog), ["Ánimo"])
                        self.assertTrue(dialog.favorite.isChecked())
                        dialog.favorite.click()
                        self.assertEqual(dialog.items.count(), 0)
                        dialog.reject()

                    visit(check_reopened)
                    self.assertEqual(LibraryPreferences(window.settings).favorites(), set())
                    self.assertEqual({path: path.read_bytes() for path in records}, records)
                    self.assertEqual(first_file.read_bytes(), original)
            finally:
                with (patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    window.close()
                    wait_until(lambda: window.close_complete, timeout=20)
                app.processEvents()

    def test_project_manifest_management_and_recent_status(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-gestion-manifiestos-") as directory:
            root = Path(directory).resolve()
            path, unavailable = root / "montaje.mvs", root / "unidad desconectada" / "otro.mvs"
            source = root / "original.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x90:r=30:d=1",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            project = Project((media,), Edit(media, 0, 1, edge=0))
            save_project(path, project)
            manifest, video = path.read_bytes(), source.read_bytes()
            copies = root / "copias"
            copies.mkdir()
            copy = copies / "duplicado.mvs"
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            try:
                menu._show(project, path, False)
                window.settings.setValue("projects/recent", [str(path), str(root / "x" / ".." / path.name),
                                                             str(unavailable)])
                menu._populate_recents()
                wait_until(lambda: menu.recent_jobs.cancel is None)
                self.assertEqual(menu._recents(), (path, unavailable))
                self.assertEqual(menu.recent_entries[path][0].text(), "Disponible")
                self.assertEqual(menu.recent_entries[unavailable][0].text(), "No disponible")
                self.assertFalse(menu.recent_entries[unavailable][1].isEnabled())
                window.inspector.volume.setValue(55)
                changed = window.project_snapshot()
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(copy), "")):
                    menu.duplicate()
                    wait_until(lambda: window.jobs.cancel is None)
                self.assertEqual(load_project(copy, tools, Event(), lambda _: None), changed)
                self.assertEqual(menu.path, path)
                self.assertTrue(menu.dirty)
                self.assertEqual(path.read_bytes(), manifest)

                with patch.object(QInputDialog, "getText") as ask:
                    menu.rename_project()
                    ask.assert_not_called()
                menu.undo()
                self.assertEqual(window.project_snapshot(), project)
                self.assertFalse(menu.dirty)

                collision = save_project(root / "ocupado.mvs", Project())
                collision_bytes = collision.read_bytes()
                with (patch.object(QInputDialog, "getText", return_value=("ocupado", True)),
                      patch.object(QMessageBox, "warning") as warning):
                    menu.rename_project()
                    warning.assert_called_once()
                self.assertEqual(collision.read_bytes(), collision_bytes)
                with patch.object(QInputDialog, "getText", return_value=("Montaje con otro nombre", True)):
                    menu.rename_project()
                renamed = root / "Montaje con otro nombre.mvs"
                self.assertEqual(menu.path, renamed)
                self.assertEqual(renamed.read_bytes(), manifest)
                self.assertFalse(path.exists())
                menu._populate_recents()
                remove_copy = next(action for item in menu.recent.actions() if item.menu() and copy.name in item.text()
                                   for action in item.menu().actions() if action.text() == "Quitar de recientes")
                remove_copy.trigger()
                self.assertNotIn(copy, menu._recents())
                self.assertTrue(copy.is_file())

                buttons = QMessageBox.StandardButton
                with (patch.object(QMessageBox, "question", return_value=buttons.Cancel),
                      patch("mi_video_studio.ui.project_menu._move_manifest_to_trash") as move):
                    menu.trash_project()
                    move.assert_not_called()
                with (patch.object(QMessageBox, "question", return_value=buttons.Yes),
                      patch("mi_video_studio.ui.project_menu._move_manifest_to_trash", return_value=False),
                      patch.object(QMessageBox, "warning") as warning):
                    menu.trash_project()
                    warning.assert_called_once()
                self.assertEqual(menu.path, renamed)
                self.assertEqual(renamed.read_bytes(), manifest)

                def recycle(target):
                    self.assertEqual(target, renamed)
                    target.rename(root / "papelera simulada.mvs")
                    return True

                with (patch.object(QMessageBox, "question", return_value=buttons.Yes),
                      patch("mi_video_studio.ui.project_menu._move_manifest_to_trash", side_effect=recycle)):
                    menu.trash_project()
                self.assertIsNone(menu.path)
                self.assertNotIn(renamed, menu._recents())
                self.assertEqual((root / "papelera simulada.mvs").read_bytes(), manifest)
                self.assertEqual(source.read_bytes(), video)
                self.assertTrue(copy.is_file())
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_relink_by_folder_requires_confirmation_and_uses_compatible_homonyms(self):
        from dataclasses import replace

        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

        from mi_video_studio.projects import Project, find_relinked_media, save_project
        from mi_video_studio.render import Edit
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-buscar-origen-") as directory:
            root = Path(directory).resolve()
            folder = root / "ubicación nueva"
            files = []
            for name, color, duration in (("Corta", "blue", 1), ("Larga", "red", 2)):
                sub = folder / name
                sub.mkdir(parents=True)
                media_path = sub / "Toma.mp4"
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d={duration}",
                         "-c:v", "libx264", media_path])
                files.append(tools.probe(media_path))
            short, long = files
            audio_folder = folder / "Solo audio"
            audio_folder.mkdir()
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", "-c:a", "aac",
                     audio_folder / "Toma.mp4"])
            missing_short = root / "unidad desconectada" / "Corta" / "Toma.mp4"
            missing_long = root / "unidad desconectada" / "Larga" / "Toma.mp4"
            optional_subtitle = root / "unidad desconectada" / "subtitulos.srt"
            absent = replace(short, path=missing_short), replace(long, path=missing_long)
            incoming = Project(absent, Edit(absent[0], 0, 0.8, edge=0,
                                           following_clips=(VideoClip(absent[1], 0, 1.5),)), (optional_subtitle,))
            target = save_project(root / "movido.mvs", incoming)
            original = Project((short,), Edit(short, 0, 1, edge=0))
            original_path = save_project(root / "abierto.mvs", original)
            original_bytes, target_bytes = original_path.read_bytes(), target.read_bytes()
            options = find_relinked_media(target, folder, (missing_short, missing_long), {}, tools, Event(), lambda _: None)
            self.assertEqual({media.path for media in options[missing_short]}, {short.path, long.path})
            self.assertEqual(tuple(media.path for media in options[missing_long]), (long.path,))
            self.assertNotIn(optional_subtitle, options)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            menu._show(original, original_path, False)
            window.inspector.volume.setValue(60)
            edited = window.project_snapshot()
            answered = []
            confirm = False
            actual_exec = QMessageBox.exec

            def respond(dialog):
                if dialog.windowTitle() == "Localizar medios del proyecto":
                    button = next(button for button in dialog.buttons() if button.text() == "Buscar en una carpeta…")
                else:
                    answered.append(dialog.detailedText())
                    button = dialog.button(QMessageBox.StandardButton.Yes if confirm else QMessageBox.StandardButton.Cancel)
                QTimer.singleShot(0, button.click if button else dialog.reject)
                return actual_exec(dialog)

            try:
                with (patch.object(menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "exec", respond),
                      patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)),
                      patch.object(QInputDialog, "getItem", return_value=(str(short.path), True)) as choose):
                    menu.open(target)
                    wait_until(lambda: len(answered) == 1 and window.jobs.cancel is None, timeout=20)
                    self.assertEqual(window.project_snapshot(), edited)
                    self.assertEqual(menu.path, original_path)
                    self.assertTrue(menu.dirty)
                    confirm = True
                    menu.open(target)
                    wait_until(lambda: menu.path == target and window.jobs.cancel is None, timeout=20)
                    self.assertEqual(choose.call_count, 2)
                    self.assertIn(str(short.path), answered[-1])
                    self.assertIn(str(long.path), answered[-1])
                self.assertEqual(tuple(clip.media.path for clip in window.snapshot_edit().clips), (short.path, long.path))
                self.assertEqual(window.project_snapshot().sources, (optional_subtitle,))
                self.assertTrue(menu.dirty)
                self.assertEqual(original_path.read_bytes(), original_bytes)
                self.assertEqual(target.read_bytes(), target_bytes)
            finally:
                with (patch.object(menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    window.close()
                    wait_until(lambda: window.close_complete, timeout=20)
                app.processEvents()

    def test_thumbnail_rechecks_replaced_source_and_retries_a_temporary_failure(self):
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.media import MediaError
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.ui.timeline_thumbnails import TimelineThumbnails

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-miniatura-cambio-") as folder:
            root = Path(folder).resolve()
            source, replacement = root / "foto.png", root / "nueva.png"
            image = QImage(80, 60, QImage.Format.Format_RGB32)
            image.fill(QColor("red"))
            self.assertTrue(image.save(str(source)))
            image.fill(QColor("blue"))
            self.assertTrue(image.save(str(replacement)))
            clip = VideoClip.from_media(tools.probe(source))
            service = TimelineThumbnails(None)
            try:
                service.prepare(tools, (clip,))
                wait_until(lambda: service.get(tools, clip) is not None)
                with patch("mi_video_studio.ui.timeline_thumbnails._fingerprint", side_effect=AssertionError):
                    self.assertGreater(service.get(tools, clip).pixelColor(8, 8).red(), 190)
                replacement.replace(source)
                with patch("mi_video_studio.ui.timeline_thumbnails.read_thumbnail",
                           side_effect=MediaError("Fallo temporal")) as decode:
                    service.prepare(tools, (clip,))
                    wait_until(lambda: decode.called and service.jobs.cancel is None)
                    self.assertIsNone(service.get(tools, clip))
                service.prepare(tools, (clip,))
                wait_until(lambda: service.get(tools, clip) is not None)
                self.assertGreater(service.get(tools, clip).pixelColor(8, 8).blue(), 190)

                other = root / "otra carpeta"
                other.mkdir()
                moved = other / source.name
                source.rename(moved)
                destination = VideoClip.from_media(tools.probe(moved))
                service.prepare(tools, (destination,))
                wait_until(lambda: service.get(tools, destination) is not None)
                self.assertGreater(service.get(tools, destination).pixelColor(8, 8).blue(), 190)
            finally:
                service.stop()
                wait_until(lambda: service.jobs.cancel is None)
                QTest.qWait(10)
                app.processEvents()

    def test_clip_orientation_and_speed_update_the_edited_monitor(self):
        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QApplication, QColorDialog, QPushButton

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.sequence import ClipTransform, VideoClip
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        if tools is None:
            self.skipTest("FFmpeg y FFprobe no disponibles")
        with TemporaryDirectory(prefix="mvs-orientacion-ui-") as folder:
            root = Path(folder).resolve()
            video = root / "clip.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x96:r=30:d=2",
                     "-c:v", "libx264", video])
            media = tools.probe(video)
            edit = Edit(media, 0, 1, edge=0, following_clips=(VideoClip(media, 1, 2),))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            try:
                window.project_menu._show(Project((media,), edit), root / "proyecto.mvs", False)
                with patch.object(QColorDialog, "getColor", return_value=QColor("#731A72")):
                    window.inspector.background_color.click()
                self.assertEqual(window.snapshot_edit().canvas_background, "#731A72")
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().canvas_background, "#000000")
                window.project_menu.redo()
                self.assertEqual(window.inspector.background_color.text(), "#731A72")
                draft_checks = []

                def rotate():
                    dialog = app.activeModalWidget()
                    dialog.rotation.setCurrentIndex(dialog.rotation.findData(90))
                    dialog.flip_horizontal.setChecked(True)
                    dialog.crop_left.setValue(20)
                    dialog.fit_mode.setCurrentIndex(dialog.fit_mode.findData("fill"))
                    dialog.scale.setValue(65)
                    dialog.offset_x.setValue(20)
                    dialog.offset_y.setValue(-25)
                    dialog.opacity.setValue(50)
                    dialog.speed.setCurrentIndex(dialog.speed.findData(0.5))
                    try:
                        wait_until(lambda: dialog.preview.loaded_request is not None
                                   and dialog.preview.loaded_request == dialog.preview.request, timeout=15)
                        draft = dialog.preview.loaded_request[1]
                        draft_checks.extend((dialog.crop_right.maximum(), draft.transform, draft.canvas_background,
                                             window.snapshot_edit().transform, draft.speed))
                    finally:
                        dialog.accept()

                QTimer.singleShot(0, rotate)
                window.inspector.clip_adjustments.click()
                changed = window.snapshot_edit()
                transform = ClipTransform(90, flip_horizontal=True, crop_left=20, fit_mode="fill", scale=65,
                                          offset_x=20, offset_y=-25, opacity=50)
                self.assertEqual(draft_checks, [79, transform, "#731A72", ClipTransform(), 0.5])
                self.assertEqual(changed.transform, transform)
                self.assertEqual((changed.duration, changed.speed), (3, 0.5))
                self.assertEqual(changed.clips[1], edit.clips[1])
                self.assertEqual(changed.dimensions(), (96, 160))
                wait_until(lambda: window.preview.segment is not None, timeout=15)
                monitor_media = tools.probe(Path(window.preview.player.source().toLocalFile()))
                self.assertAlmostEqual(monitor_media.width / monitor_media.height, 96 / 160, delta=0.01)

                window.preview.detach_segment()
                window.seek_timeline(2.2, exact=True)
                wait_until(lambda: window.preview.segment is not None, timeout=15)
                monitor_media = tools.probe(Path(window.preview.player.source().toLocalFile()))
                self.assertAlmostEqual(monitor_media.width / monitor_media.height, 96 / 160, delta=0.01)

                window.select_clip(0)

                def reset():
                    dialog = app.activeModalWidget()
                    button = next(widget for widget in dialog.findChildren(QPushButton)
                                  if widget.text() == "Restablecer imagen")
                    button.click()
                    dialog.accept()

                QTimer.singleShot(0, reset)
                window.inspector.clip_adjustments.click()
                self.assertEqual(window.snapshot_edit().transform, ClipTransform())
                self.assertEqual(window.snapshot_edit().speed, 0.5)
                self.assertEqual(window.snapshot_edit().dimensions(), (160, 96))
                self.assertEqual(window.snapshot_edit().canvas_background, "#731A72")
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().transform, changed.transform)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_quick_preview_keeps_global_time_and_matches_the_export(self):
        from array import array

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.audio_tracks import AudioClip
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, export_mp4
        from mi_video_studio.sequence import Transition, VideoClip
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow
        from test_export import raw_video

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-vista-rapida-prueba-") as folder:
            root = Path(folder).resolve()
            blue, red, sound = (root / name for name in ("azul.mp4", "rojo.mp4", "audio.wav"))
            for color, path in (("blue", blue), ("red", red)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=640x360:r=30:d=2",
                         "-c:v", "libx264", path])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", sound])
            first, second, audio = (tools.probe(path) for path in (blue, red, sound))
            edit = Edit(first, 0, 2, edge=0, transition=Transition("fade", 0.6),
                        following_clips=(VideoClip(second, 0, 2),),
                        sound=AudioClip(audio, 2.4, 0.8), titles=(Title("HOY", 2.05, 2.65),))
            project = Project((first, second, audio), edit)
            target = export_mp4(tools, edit, root / "exportacion.mp4", Event(), lambda _: None)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.preview.audio.setMuted(True)
            window.show()
            try:
                window.project_menu._show(project, root / "proyecto.mvs", False)
                window.seek_timeline(1.5)
                window.preview.quick.click()
                wait_until(lambda: window.preview.segment == (1.5, 3.4))
                part = Path(window.preview.player.source().toLocalFile())
                temp_root = part.parent
                self.assertNotEqual(part, target)
                self.assertAlmostEqual(tools.probe(part).duration, 1.9, delta=0.04)
                self.assertNotEqual(window.proxy, part)
                for position in (0.2, 0.7):
                    expected = raw_video(tools, target, 1.5 + position)
                    actual = raw_video(tools, part, position)
                    self.assertEqual(len(actual), len(expected))
                    self.assertLess(sum(abs(a - b) for a, b in zip(actual, expected)) / len(actual), 5)

                def rms(path, position):
                    pcm = array("h", capture([tools.ffmpeg, "-v", "error", "-ss", str(position), "-i", path,
                                              "-t", "0.08", "-ac", "1", "-f", "s16le", "-"], binary=True))
                    return (sum(sample * sample for sample in pcm) / len(pcm)) ** 0.5

                self.assertLess(rms(part, 0.5), 20)
                self.assertGreater(rms(part, 1.0), 900)
                self.assertAlmostEqual(rms(part, 1.0), rms(target, 2.5), delta=250)
                window.seek_timeline(2.1, exact=True)
                self.assertEqual(window.timeline.time, 2.1)
                wait_until(lambda: abs(window.preview.player.position() - 600) <= 1)
                self.assertIn("00:00:02.1", window.preview.time.text())
                window.preview.quick.click()
                wait_until(lambda: window.preview.segment_finished)
                self.assertEqual(window.timeline.time, 3.4)
                self.assertFalse(window.preview.player.isPlaying())
                self.assertEqual(Path(window.preview.player.source().toLocalFile()), part)
                window.preview.play.click()
                self.assertIsNone(window.preview.segment)
                self.assertEqual(Path(window.preview.player.source().toLocalFile()), red)
                self.assertFalse(window.preview.edition)
                window.preview.edited.click()
                wait_until(lambda: window.proxy is not None and window.preview.edition)
                self.assertNotEqual(window.proxy, part)
                self.assertIsNone(window.preview.segment)
                self.assertEqual(window.project_snapshot(), project)
                self.assertFalse(window.project_menu.dirty)
                window.seek_timeline(1.5, exact=True)
                window.preview.quick.click()
                wait_until(lambda: window.preview.segment == (1.5, 3.4))
                self.assertEqual(Path(window.preview.player.source().toLocalFile()), part)
            finally:
                discard_and_close(window)
                app.processEvents()
            self.assertFalse(temp_root.exists())

    def test_quick_preview_keeps_latest_request_and_invalidates_cached_sources(self):
        from dataclasses import replace

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-vista-rapida-cola-") as folder:
            root = Path(folder).resolve()
            source = root / "video.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            edit = Edit(media, 0, 1, edge=0, following_clips=(VideoClip(media, 0, 1),) * 7)
            project = Project((media,), edit)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            window.project_menu._show(project, root / "proyecto.mvs", False)
            service = window.quick_preview
            received = []
            service.ready.connect(lambda path, request: received.append((path, request.bounds)))
            started, release = Event(), Event()
            targets = []
            blocked = False
            original = source.read_bytes()

            def prepare(_tools, _edit, path, _cancel, _progress, *, fragment, preview):
                targets.append(path)
                if blocked:
                    started.set()
                    if not release.wait(4):
                        raise AssertionError("No se liberó la prueba de cancelación")
                path.write_bytes(original)
                return path

            def at(position):
                received.clear()
                # Preparar en pausa para que la prueba controle el tiempo del reproductor.
                window._request_quick(position, autoplay=False)
                wait_until(lambda: bool(received) and service.jobs.cancel is None)
                return received[-1][0]

            with patch("mi_video_studio.ui.quick_preview.export_mp4", side_effect=prepare):
                try:
                    blocked = True
                    window.play_quick_preview()
                    self.assertTrue(started.wait(2))
                    window.seek_timeline(1.2, exact=True)
                    window.seek_timeline(6.5, exact=True)
                    release.set()
                    wait_until(lambda: bool(received) and service.jobs.cancel is None)
                    self.assertEqual([bounds for _, bounds in received], [(6.5, 8)])
                    self.assertEqual(len(targets), 2)
                    self.assertFalse(targets[0].exists())
                    blocked = False
                    current = received[-1][0]
                    self.assertEqual(at(6.5), current)
                    self.assertEqual(len(targets), 2)
                    stamp = source.stat()
                    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
                    self.assertNotEqual(at(6.5), current)
                    for position in (1, 2, 4):
                        at(position)
                    self.assertEqual(len(service.segments), 3)
                    self.assertTrue(all(entry.path.is_file() for entry in service.segments.values()))
                    self.assertFalse(current.exists())

                    started.clear()
                    release.clear()
                    blocked = True
                    received.clear()
                    window._request_quick(0, autoplay=False)
                    self.assertTrue(started.wait(2))
                    window.inspector.set_clips((replace(edit.clips[0], volume=80), *edit.clips[1:]))
                    window.edit_changed()
                    release.set()
                    wait_until(lambda: service.jobs.cancel is None)
                    self.assertEqual(received, [])
                    self.assertFalse(targets[-1].exists())
                    self.assertFalse(service.segments)
                    self.assertIsNone(window.preview.segment)

                    started.clear()
                    release.clear()
                    window._request_quick(0, autoplay=False)
                    self.assertTrue(started.wait(2))
                    with patch.object(window.project_menu, "ask_pending_changes", return_value=QMessageBox.StandardButton.Discard):
                        window.close()
                        self.assertTrue(window.close_pending)
                        release.set()
                        wait_until(lambda: window.close_complete)
                    self.assertEqual(received, [])
                    self.assertFalse(targets[-1].parent.exists())
                    self.assertEqual(source.read_bytes(), original)
                finally:
                    release.set()
                    discard_and_close(window)
                    app.processEvents()

    def test_frame_navigation_follows_montage_grid_without_editing(self):
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.audio_tracks import AudioClip
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, export_mp4
        from mi_video_studio.sequence import Transition, VideoClip
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-navegacion-") as folder:
            root = Path(folder).resolve()
            source, photo, audio = (root / name for name in ("video.mp4", "foto.png", "audio.wav"))
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-c:v", "libx264", source])
            capture([tools.ffmpeg, "-v", "error", "-i", source, "-frames:v", "1", "-threads", "1", photo])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", audio])
            media, still, voice = (tools.probe(path) for path in (source, photo, audio))
            original_bytes = [path.read_bytes() for path in (source, photo, audio)]
            edit = Edit(media, 0.2, 1.4, edge=0, fps=30, transition=Transition("fade", 0.2), group_id=1,
                        following_clips=(VideoClip(still, 0, 0.5, group_id=1), VideoClip(media, 0.3, 1.3)),
                        sound=AudioClip(voice, 0.1, 0.5, locked=True))
            project = Project((media, still, voice), edit)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.preview.audio.setMuted(True)
            window.show()
            timeline = window.timeline
            key, ctrl = Qt.Key, Qt.KeyboardModifier.ControlModifier

            try:
                window.project_menu._show(project, root / "proyecto.mvs", False)
                window.activateWindow()
                timeline.setFocus()
                app.processEvents()
                wait_until(window.preview.player.isSeekable)
                selection = frozenset({("video", 0), ("video", 1)})
                timeline.select_group(selection)
                timeline.set_zoom(timeline.max_zoom)
                QTest.keyClick(timeline, key.Key_Home)
                for frame in range(1, 31):
                    QTest.keyClick(timeline, key.Key_Right)
                    QTest.qWait(2)
                    self.assertEqual(timeline.time, frame / 30)
                self.assertIs(window.preview.stack.currentWidget(), window.preview.edit_pending)
                self.assertEqual(window.inspector.clip_index, 1)
                self.assertGreater(timeline.view_start, 0)
                self.assertLessEqual(timeline.view_start, timeline.time)
                QTest.keyClick(timeline, key.Key_Left)
                self.assertEqual(timeline.time, 29 / 30)
                self.assertEqual(window.inspector.clip_index, 0)
                self.assertFalse(window.preview.photo_mode)
                QTest.keyClick(timeline, key.Key_Right, ctrl)
                self.assertEqual(timeline.time, 1)
                QTest.keyClick(timeline, key.Key_Right)
                self.assertEqual(timeline.time, 31 / 30)
                window.seek_timeline(1.25, exact=True)
                self.assertTrue(window.preview.photo_mode)
                QTest.keyClick(timeline, key.Key_Left, ctrl)
                self.assertEqual(timeline.time, 1)
                QTest.keyClick(timeline, key.Key_Right, ctrl)
                self.assertEqual(timeline.time, 1.5)
                self.assertEqual(window.inspector.clip_index, 2)
                QTest.keyClick(timeline, key.Key_End)
                self.assertEqual(timeline.time, 74 / 30)
                QTest.keyClick(timeline, key.Key_Right)
                self.assertEqual(timeline.time, 74 / 30)
                QTest.keyClick(timeline, key.Key_Left, ctrl)
                self.assertEqual(timeline.time, 1.5)
                self.assertEqual(timeline.group_selection, selection)
                self.assertTrue(window.inspector.audio_tracks[0].locked)

                field = window.media_search
                field.setFocus()
                QTest.keyClicks(field, "foto m")
                self.assertEqual(field.text(), "foto m")
                QTest.keyClick(field, key.Key_D, ctrl)
                QTest.keyClick(field, key.Key_B, ctrl)
                QTest.keyClick(field, key.Key_Home)
                QTest.keyClick(field, key.Key_Delete)
                self.assertEqual(field.text(), "oto m")
                self.assertEqual(timeline.time, 1.5)
                self.assertFalse(window.preview.player.isPlaying())
                self.assertEqual(window.project_snapshot(), project)

                window.timeline_go.menu().actions()[2].trigger()
                self.assertEqual(timeline.time, 0)
                self.assertTrue(timeline.hasFocus())
                QTest.keyClick(timeline, key.Key_Tab)
                self.assertTrue(window.timeline_pan.hasFocus())
                QTest.keyClick(window.timeline_pan, key.Key_Tab)
                self.assertTrue(window.preview.seek.hasFocus())

                video = window.preview.video
                window.preview.transport[-1].click()
                wait_until(video.isFullScreen)
                video.activateWindow()
                app.processEvents()
                QTest.keyClick(video, key.Key_Escape)
                wait_until(lambda: not video.isFullScreen())

                proxy = export_mp4(tools, edit, root / "previa.mp4", Event(), lambda _: None, preview=True)
                sink = video.videoSink()
                window._play_render(proxy)
                window.activateWindow()
                timeline.setFocus()
                QTest.keyClick(timeline, key.Key_End)
                self.assertEqual(timeline.time, 74 / 30)
                wait_until(lambda: abs(sink.videoFrame().startTime() / 1000000 - 74 / 30) < 0.001)
                QTest.keyClick(timeline, key.Key_Left)
                self.assertEqual(timeline.time, 73 / 30)
                wait_until(lambda: abs(sink.videoFrame().startTime() / 1000000 - 73 / 30) < 0.001)
                self.assertEqual(window.project_menu.history, [project])
                self.assertFalse(window.project_menu.dirty)
                self.assertEqual([path.read_bytes() for path in (source, photo, audio)], original_bytes)
                with patch.object(QMessageBox, "information") as help_dialog:
                    next(action for action in window.header_row.menu.actions()
                         if action.text().startswith("Atajos de teclado")).trigger()
                    self.assertIn("Ctrl+→  Corte siguiente", help_dialog.call_args.args[2])
            finally:
                window.preview.video.setFullScreen(False)
                discard_and_close(window)
                app.processEvents()

    def test_media_list_filters_without_losing_files_and_protects_used_media(self):
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-biblioteca-proyecto-") as directory:
            root = Path(directory).resolve()
            source = root / "Café.mp4"
            second_folder = root / "Toma alternativa"
            second_folder.mkdir()
            duplicate_name = second_folder / source.name
            photo, audio, broken = (root / name for name in ("Foto.png", "Locución.wav", "ilegible.mp4"))
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-c:v", "libx264", source])
            duplicate_name.write_bytes(source.read_bytes())
            capture([tools.ffmpeg, "-v", "error", "-i", source, "-frames:v", "1", "-threads", "1", photo])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", audio])
            broken.write_bytes(b"x")
            original = duplicate_name.read_bytes()
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            bar = window.library.verticalScrollBar()
            inspected = []
            window.jobs.progress.connect(inspected.append)

            def visible_paths():
                return [entry.data(Qt.ItemDataRole.UserRole).path for entry in window.library.entries() if not entry.isHidden()]

            try:
                window.media_type.setCurrentIndex(window.media_type.findData("Audio"))
                with patch.object(QMessageBox, "warning") as warning:
                    window.import_media([source, source, duplicate_name, broken, photo, audio, photo])
                    wait_until(lambda: window.jobs.cancel is None)
                    self.assertIn(broken.name, warning.call_args.args[2])
                self.assertEqual(inspected, [20, 40, 60, 80, 100])
                self.assertEqual(window.snapshot_edit().base.path, source)
                self.assertEqual(visible_paths(), [audio])
                project = window.project_snapshot()
                self.assertEqual([item.path for item in project.media], [source, duplicate_name, photo, audio])
                path = save_project(root / "guardado.mvs", project)
                self.assertEqual(load_project(path, tools, Event(), lambda _: None), project)

                window.media_type.setCurrentIndex(0)
                window.media_search.setText("cafe")
                self.assertEqual(visible_paths(), [source, duplicate_name])
                window.library.setCurrentRow(0)
                window.media_search.setText("toma alternativa")
                self.assertEqual(visible_paths(), [duplicate_name])
                self.assertIsNone(window.selected_media())
                window.media_search.clear()
                used, unused, picture, voice = tuple(window.library.entries())
                self.assertIn("1 uso", used.text())
                self.assertIn("160 × 90", used.text())
                self.assertIn("Video principal · Clip 1", used.toolTip())
                self.assertIn(str(duplicate_name), unused.toolTip())
                self.assertIn("0 usos", picture.text())
                self.assertIn("Audio", voice.text())

                window.media_search.setText("foto")
                bar.setValue(0)
                wait_until(lambda: not picture.icon().isNull())
                self.assertTrue(voice.icon().isNull())

                self.assertFalse(window._remove_project_media(project.media[0]))
                self.assertTrue(window._remove_project_media(project.media[1]))
                self.assertTrue(duplicate_name.is_file())
                self.assertNotIn(project.media[1], window.project_snapshot().media)
                window.project_menu.undo()
                self.assertEqual(window.project_snapshot(), project)
                self.assertEqual(visible_paths(), [photo])
                self.assertEqual(duplicate_name.read_bytes(), original)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_jobs_reject_reentry_and_deliver_completion_on_qt_thread(self):
        from PySide6.QtCore import QObject, QThread, Slot
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.ui.jobs import Jobs

        app = QApplication.instance() or QApplication([])
        started, release = Event(), Event()
        unexpected = Event()
        jobs = Jobs(None)
        completed = []

        class Receiver(QObject):
            @Slot(object, object)
            def finish(self, result, error):
                completed.append((result, error, QThread.currentThread() == app.thread()))

        receiver = Receiver()
        jobs.finished.connect(receiver.finish)

        def first(cancel, progress):
            started.set()
            if not release.wait(4):
                raise TimeoutError("No se liberó la tarea")
            return "primera"

        try:
            jobs.start(first)
            self.assertTrue(started.wait(2))
            token = jobs.cancel
            self.assertFalse(jobs.start(lambda *_: unexpected.set()))
            self.assertIs(jobs.cancel, token)
        finally:
            release.set()
            wait_until(lambda: bool(completed))
        self.assertEqual(completed, [("primera", None, True)])
        self.assertFalse(unexpected.is_set())
        self.assertIsNone(jobs.cancel)
        self.assertTrue(jobs.start(lambda *_: "siguiente"))
        wait_until(lambda: len(completed) == 2)
        self.assertEqual(completed[-1], ("siguiente", None, True))

    def test_main_window_ignores_late_work_from_replaced_document(self):
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.projects import Marker, Project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        started, release = Event(), Event()
        called = []

        def work(cancel, progress):
            started.set()
            if not release.wait(4):
                raise TimeoutError("No se liberó la tarea")
            progress(99)
            return "resultado anterior"

        try:
            self.assertTrue(window.run_job("Primera", work, called.append, on_discard=lambda value: called.append((value,))))
            self.assertTrue(started.wait(2))
            self.assertFalse(window.run_job("Segunda", lambda *_: "segundo resultado", called.append))
            token = window.jobs.cancel
            window.restore_project(Project(markers=(Marker(0, "Otro proyecto"),)))
            self.assertTrue(token.is_set())
            release.set()
            wait_until(lambda: window.jobs.cancel is None)
            self.assertEqual(called, [("resultado anterior",)])
            self.assertEqual(window.project_snapshot().markers, (Marker(0, "Otro proyecto"),))
            self.assertEqual(window.progress.value(), 0)
            self.assertTrue(window.run_job("Nuevo", lambda *_: "nuevo", called.append))
            wait_until(lambda: window.jobs.cancel is None)
            self.assertEqual(called[-1], "nuevo")
        finally:
            release.set()
            wait_until(lambda: window.jobs.cancel is None)
            discard_and_close(window)
            app.processEvents()

    def test_photo_monitor_restarts_only_the_latest_request_after_cancel(self):
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.ui.photo_monitor import PhotoMonitor

        app = QApplication.instance() or QApplication([])
        monitor = PhotoMonitor()
        started, release = Event(), Event()
        calls = []
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0xFF009900)
        encoded = QBuffer()
        encoded.open(QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(image.save(encoded, "PNG"))
        data = bytes(encoded.buffer())

        def thumbnail(_tools, media, _position, _cancel, **_options):
            calls.append(media)
            if len(calls) == 1:
                started.set()
                if not release.wait(4):
                    raise TimeoutError("No se liberó la miniatura")
                return b"resultado obsoleto"
            return data

        with patch("mi_video_studio.ui.photo_monitor.read_thumbnail", thumbnail):
            try:
                monitor.load(None, "foto A")
                self.assertTrue(started.wait(2))
                monitor.load(None, "foto B")
                monitor.load(None, "foto A")
                release.set()
                wait_until(lambda: monitor.jobs.cancel is None)
                self.assertEqual(calls, ["foto A", "foto A"])
                self.assertEqual(monitor.picture.toImage().pixel(0, 0), 0xFF009900)
            finally:
                release.set()
                monitor.stop()
                wait_until(lambda: monitor.jobs.cancel is None)
                app.processEvents()

    def test_ctrl_b_splits_first_and_last_frame_and_can_undo(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-ctrl-b-") as directory:
            root = Path(directory)
            tools = Tools.detect()
            path = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-c:v", "libx264", path])
            media = tools.probe(path)
            original = Project((media,), Edit(media, 0, 1, edge=0))
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            try:
                menu._show(original, root / "proyecto.mvs", False)
                window.activateWindow()
                window.timeline.setFocus()
                app.processEvents()
                window.seek_timeline(1 / 30)
                QTest.keyClick(window.timeline, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
                self.assertEqual([span.frames for span in window.timeline.spans], [1, 29])
                self.assertAlmostEqual(window.inspector.clips[1].start, 1 / 30)
                window.seek_timeline(29 / 30)
                QTest.keyClick(window.timeline, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
                self.assertEqual([span.frames for span in window.timeline.spans], [1, 28, 1])
                self.assertEqual(window.timeline.duration, 1)
                menu.undo()
                self.assertEqual([span.frames for span in window.timeline.spans], [1, 29])
                menu.undo()
                self.assertEqual(window.project_snapshot(), original)
                self.assertFalse(menu.dirty)
                menu.redo()
                self.assertEqual([span.frames for span in window.timeline.spans], [1, 29])
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_replace_grouped_video_from_button_menu_and_alt_drop(self):
        from contextlib import contextmanager
        from dataclasses import replace

        from PySide6.QtCore import QPointF, QTimer, Qt
        from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

        from mi_video_studio.groups import groups
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import Edit, Overlay, export_mp4
        from mi_video_studio.sequence import ClipLook, Transition, VideoClip
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-reemplazo-") as directory:
            root = Path(directory)
            tools = Tools.detect()
            base, other, short, photo = (root / name for name in ("base.mp4", "otro.mp4", "corto.mp4", "foto.png"))
            for path, name, duration in ((base, "blue", 4), (other, "red", 3), (short, "yellow", 0.4)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={name}:s=160x90:r=30:d={duration}",
                         "-c:v", "libx264", path])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=green:s=160x90",
                     "-frames:v", "1", "-threads", "1", photo])
            media = tuple(tools.probe(path) for path in (base, other, short, photo))
            original = Project(media, Edit(media[0], 1, 3, edge=0, volume=62, look=ClipLook(12),
                                            transition=Transition("fade", 0.5), group_id=1,
                                            following_clips=(VideoClip(media[0], 2, 4, group_id=1),),
                                            overlay=Overlay(media[0], 3, 0.5), cues=(Cue(3, 3.4, "Final"),)))
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            @contextmanager
            def choose(text, *, short_video=False):
                seen = []

                def activate():
                    dialog = app.activeModalWidget()
                    if isinstance(dialog, QMessageBox):
                        labels = [button.text() for button in dialog.buttons()]
                        button = next((button for button in dialog.buttons() if button.text() == text), None) if text else (
                            dialog.button(QMessageBox.StandardButton.Cancel))
                        seen.append((dialog.windowTitle(), dialog.informativeText(), labels, button is not None))
                        if button is None:
                            dialog.reject()
                        else:
                            button.click()

                yield activate
                self.assertEqual(len(seen), 1)
                title, details, labels, clicked = seen[0]
                self.assertEqual(title, "Reemplazar clip")
                self.assertIn("Las capas, los subtítulos", details)
                self.assertEqual("Conservar duración" in labels, not short_video)
                self.assertTrue(clicked)
                if short_video:
                    self.assertIn("duración visible de una transición", details)

            try:
                menu._show(original, root / "proyecto.mvs", False)
                window.library.setCurrentRow(3)
                window.original_button.click()
                photographed = window.project_snapshot()
                self.assertEqual(photographed.edit.clips, (replace(original.edit.clips[0], media=media[3],
                                                                  start=0, end=2), original.edit.clips[1]))
                self.assertEqual(groups(photographed.edit), groups(original.edit))
                menu.undo()
                self.assertEqual(window.project_snapshot(), original)
                menu.redo()
                self.assertEqual(window.project_snapshot(), photographed)

                with choose("Conservar duración") as choose_duration:
                    def use_replace_action():
                        popup = app.activePopupWidget()
                        if isinstance(popup, QMenu):
                            action = next((item for item in popup.actions() if item.text().startswith("Reemplazar clip 1")), None)
                            popup.close()
                            if action is not None:
                                QTimer.singleShot(0, choose_duration)
                                action.trigger()

                    QTimer.singleShot(0, use_replace_action)
                    window.media_menu(window.library.visualItemRect(window.library.item(1)).center())
                with_video = window.project_snapshot()
                self.assertEqual(with_video.edit.clips[0], replace(photographed.edit.clips[0], media=media[1]))

                timeline = window.timeline
                point = QPointF(timeline._x(0.8), timeline.ruler_height + timeline.row_height / 2)
                plain = timeline._placement(media[2], point, Qt.KeyboardModifier.NoModifier)
                target = timeline._placement(media[2], point, Qt.KeyboardModifier.AltModifier)
                self.assertFalse(plain.replace_clip)
                self.assertTrue(target.replace_clip)
                self.assertEqual(target.index, 0)
                with choose(None, short_video=True) as choose_duration:
                    QTimer.singleShot(0, choose_duration)
                    window.place_dropped_media(media[2], target)
                self.assertEqual(window.project_snapshot(), with_video)
                with choose("Usar video completo", short_video=True) as choose_duration:
                    QTimer.singleShot(0, choose_duration)
                    window.place_dropped_media(media[2], target)
                shortened = window.project_snapshot()
                self.assertEqual(shortened.edit.clips[0], replace(with_video.edit.clips[0], media=media[2], end=0.4))
                self.assertEqual(shortened.edit.overlays, original.edit.overlays)
                self.assertEqual(shortened.edit.cues, original.edit.cues)
                self.assertLess(shortened.edit.duration, shortened.edit.cues[0].start)
                self.assertEqual(groups(shortened.edit), groups(original.edit))
                menu.undo()
                self.assertEqual(window.project_snapshot(), with_video)
                menu.redo()
                self.assertEqual(window.project_snapshot(), shortened)
                saved = save_project(root / "reemplazado.mvs", shortened)
                cancel, noop = Event(), lambda _: None
                self.assertEqual(load_project(saved, tools, cancel, noop), shortened)
                output = root / "salida.mp4"
                export_mp4(tools, shortened.edit, output, cancel, noop)
                self.assertAlmostEqual(tools.probe(output).duration, shortened.edit.duration, delta=1 / 30)
                window.select_clip(1)
                window.duplicate_clip()
                self.assertEqual(window.project_snapshot().edit.clips,
                                 (*shortened.edit.clips, replace(shortened.edit.clips[1], group_id=0)))
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_split_audio_fades_survive_undo_redo_and_inspector_adjustment(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-fundido-ui-") as directory:
            root = Path(directory)
            tools = Tools.detect()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac", source])
            media = tools.probe(source)
            original = Project((media,), Edit(media, 0, 2, edge=0, sound=AudioClip(media, 0, 2, fade_in=1.5,
                                                                                   fade_out=1.5)))
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            try:
                menu._show(original, root / "proyecto.mvs", False)
                window.select_audio(0)
                window.seek_timeline(1)
                window.split_clip()
                divided = window.project_snapshot()
                first, second = divided.edit.sound.clips
                self.assertEqual((first.fade_out_phase, second.fade_in_phase), (1, 1))
                menu.undo()
                self.assertEqual(window.project_snapshot(), original)
                menu.redo()
                self.assertEqual(window.project_snapshot(), divided)
                window.select_audio(0, 1)
                window.inspector.fade_in.setValue(0.5)
                kept, revised = window.project_snapshot().edit.sound.clips
                self.assertEqual(kept, first)
                self.assertIsNone(revised.fade_in_phase)
                self.assertEqual(revised.fade_out_phase, second.fade_out_phase)
                menu.undo()
                self.assertEqual(window.project_snapshot(), divided)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_inspector_rejects_invalid_intervals_without_committing(self):
        from dataclasses import replace

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.audio_tracks import AudioPart
        from mi_video_studio.media import Media
        from mi_video_studio.projects import Project, save_project
        from mi_video_studio.render import AudioClip, Edit, Overlay
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-validacion-inspector-") as directory:
            root = Path(directory)
            tools = Tools.detect()
            video = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:d=1",
                     "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-c:a", "aac", video])
            media = tools.probe(video)
            short = Media(root / "breve.mp4", 1 / 60, 160, 90, 60, False)
            audio = AudioClip(media, 0, 0.25, following_clips=(AudioPart(media, 0.4, 0.3),))
            edit = Edit(media, 0, 0.035, edge=0, overlay=Overlay(media, 0, 0.5), sound=audio)
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            window.show()
            try:
                menu._show(Project((media, short), edit), root / "proyecto.mvs", False)
                original = window.project_snapshot()
                inspector = window.inspector
                inspector.start.setFocus()
                line = inspector.start.lineEdit()
                line.selectAll()
                QTest.keyClicks(line, inspector.start.locale().toString(0.1, "f", 1))
                self.assertEqual(window.project_snapshot(), original)
                QTest.keyClick(line, Qt.Key.Key_Return)
                self.assertEqual(inspector.start.value(), 0)
                inspector.fps.setCurrentIndex(inspector.fps.findData(24))
                self.assertEqual(inspector.fps.currentData(), 30)
                inspector.layer_duration.setValue(0)
                inspector.sound_duration.setValue(0)
                inspector.sound_source_start.setValue(media.duration)
                inspector.sound_start.setValue(0.3)
                self.assertEqual(inspector.layer_duration.value(), 0.5)
                self.assertEqual(inspector.sound_duration.value(), 0.25)
                self.assertEqual(inspector.sound_source_start.value(), 0)
                self.assertEqual(inspector.sound_start.value(), 0)
                window.library.setCurrentRow(1)
                window.set_primary()
                self.assertEqual(window.project_snapshot(), original)
                self.assertFalse(menu.dirty)
                self.assertEqual(menu.history, [original])
                self.assertFalse(window.proxy_stale)
                inspector.end.setValue(0.5)
                self.assertEqual(window.snapshot_edit().end, 0.5)
                self.assertTrue(menu.dirty)
                menu.undo()
                self.assertEqual(window.project_snapshot(), original)
                self.assertFalse(menu.dirty)
                malformed = save_project(root / "intervalo.mvs", Project((media,), Edit(media, 0.9, 0.5)),
                                         recovery_name="Prueba")
                with patch.object(QMessageBox, "warning") as warning:
                    menu.open(malformed)
                    wait_until(lambda: warning.called)
                    self.assertIn("Clip 1", warning.call_args.args[2])
                self.assertEqual(window.project_snapshot(), original)
                self.assertEqual(menu.path, root / "proyecto.mvs")
                self.assertFalse(menu.dirty)

                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=60",
                         "-frames:v", "1", "-c:v", "libx264", short.path])
                declared = replace(short, duration=1)
                moved = save_project(root / "medio-acortado.mvs", Project((declared,), Edit(declared, 0, 0.5)))
                before = moved.read_bytes()
                with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as offer,
                      patch.object(QFileDialog, "getOpenFileName", return_value=(str(video), "")) as locate):
                    menu.open(moved)
                    wait_until(lambda: window.jobs.cancel is None and menu.path == moved)
                    offer.assert_called_once()
                    locate.assert_called_once()
                self.assertEqual(window.snapshot_edit().base, media)
                menu.record_history()
                self.assertTrue(menu.dirty)
                self.assertEqual(moved.read_bytes(), before)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_legacy_cached_matte_offers_copy_without_rewriting_project(self):
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.media import Media
        from mi_video_studio.projects import Project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-matte-antiguo-") as directory:
            root = Path(directory).resolve()
            cached = root / "cache" / "persona.webm"
            cached.parent.mkdir()
            cached.write_bytes(b"recorte")
            manifest = root / "anterior.mvs"
            manifest.write_bytes(b"proyecto original")
            project = Project((Media(cached, 2, 32, 32, 30, True, alpha=True),))
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoint = root / "recuperacion.mvs"
            try:
                with (patch("mi_video_studio.ui.project_menu.background_cache", return_value=cached.parent),
                      patch("mi_video_studio.ui.project_menu.load_project", return_value=project),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as offer,
                      patch.object(menu, "copy_with_media") as copy):
                    menu._load(manifest, False, {})
                    wait_until(lambda: copy.called)
                    offer.assert_called_once()
                    copy.assert_called_once()
                self.assertEqual(window.project_snapshot(), project)
                self.assertFalse(menu.dirty)
                self.assertEqual(manifest.read_bytes(), b"proyecto original")
                self.assertEqual(cached.read_bytes(), b"recorte")
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_library_opens_with_damaged_records_and_keeps_usable_memes(self):
        from dataclasses import asdict
        import json

        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.library import LibraryEntry, asset_path, list_entries, save_asset
        from mi_video_studio.projects import load_project, save_project
        from mi_video_studio.ui.library_dialog import LibraryMetadataDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-library-issues-") as directory:
            root = Path(directory)
            source = root / "foto.png"
            image = QImage(64, 48, QImage.Format.Format_RGB32)
            image.fill(0xFF224488)
            self.assertTrue(image.save(str(source)))
            original = source.read_bytes()
            window = MainWindow()
            window.show()
            library = root / "biblioteca"
            window.project_menu.checkpoint = root / "recuperacion.mvs"
            try:
                with patch("mi_video_studio.library.library_root", return_value=library):
                    media = tools.probe(source)
                    kept = save_asset(media, "Oferta", "Anuncios", "etiqueta", Event(), lambda _: None)
                    save_asset(media, "Segundo", "Anuncios", "otro", Event(), lambda _: None)
                    missing = LibraryEntry("3" * 32, f"{'c' * 64}.png", "Sin medio", "", "")
                    missing_path = library / f"{missing.identifier}.json"
                    missing_path.write_text(json.dumps(asdict(missing)), encoding="utf-8")
                    malformed = library / "rota.json"
                    malformed.write_bytes(b'{"name":')
                    mismatch = library / "no-coincide.json"
                    mismatch.write_text(json.dumps(asdict(kept)), encoding="utf-8")
                    unaffected = {path: path.read_bytes() for path in (malformed, mismatch, missing_path)}

                    def edit_metadata(dialog):
                        dialog.name.setText("Oferta renovada")
                        dialog.accept()
                        return dialog.result()

                    def review():
                        dialog = app.activeModalWidget()
                        try:
                            self.assertTrue(dialog.issue_toggle.isVisible())
                            dialog.issue_toggle.click()
                            self.assertTrue(dialog.issue_list.isVisible())
                            details = [dialog.issue_list.item(row).text() for row in range(dialog.issue_list.count())]
                            self.assertTrue(any("rota.json" in message for message in details))
                            self.assertTrue(any("identificador" in message for message in details))
                            self.assertTrue(any("miniatura" in message for message in details))
                            dialog.search.setText("Sin medio")
                            self.assertEqual(dialog.items.count(), 1)
                            self.assertFalse(dialog.use.isEnabled())
                            dialog._use()
                            self.assertIsNone(dialog.chosen)
                            dialog.search.setText("etiqueta")
                            self.assertEqual(dialog.items.count(), 1)
                            self.assertTrue(dialog.use.isEnabled())
                            with patch.object(LibraryMetadataDialog, "exec", edit_metadata):
                                dialog.edit.click()
                            self.assertIn("Oferta renovada", dialog.items.item(0).text())
                            dialog.use.click()
                        except Exception as error:
                            errors.append(error)
                            dialog.reject()

                    errors = []
                    drive_library(window, review, lambda: wait_until(
                        lambda: bool(errors) or (window.jobs.cancel is None and window.library.count() == 1)))
                    if errors:
                        raise errors[0]
                    self.assertIn("Oferta renovada", window.library.item(0).text())
                    self.assertEqual({entry.name for entry in list_entries()}, {"Oferta renovada", "Segundo", "Sin medio"})
                    self.assertEqual({path: path.read_bytes() for path in unaffected}, unaffected)
                    snapshot = window.project_snapshot()
                    previous_project = save_project(root / "anterior.mvs", snapshot)
                    wait_until(lambda: window.preview.photo.jobs.cancel is None)
                    stored = asset_path(kept)
                    data = stored.read_bytes()
                    damaged = data[:-1] + bytes((data[-1] ^ 1,))
                    stored.write_bytes(damaged)

                    def add_damaged():
                        dialog = app.activeModalWidget()
                        dialog.search.setText("etiqueta")
                        dialog.use.click()

                    with patch.object(QMessageBox, "warning") as warning:
                        drive_library(window, add_damaged, lambda: wait_until(lambda: warning.called))
                        self.assertIn("dañado", warning.call_args.args[2])
                    self.assertEqual(window.project_snapshot(), snapshot)
                    self.assertEqual(stored.read_bytes(), damaged)
                    self.assertEqual(source.read_bytes(), original)
                    stored.write_bytes(data)
                    self.assertEqual(load_project(previous_project, tools, Event(), lambda _: None), snapshot)
            finally:
                discard_and_close(window)

    def test_project_autosave_has_deadline_and_tracks_saved_state_beyond_history(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.projects import Marker, Project, load_project, save_project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-autosave-deadline-") as folder:
            root = Path(folder)
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoints, menu.checkpoint = root, root / "copia.mvs"
            original = Project(markers=(Marker(1, "Guardado"),))
            target = root / "Marca & equipo.mvs"
            save_project(target, original)
            menu._show(original, target, False)
            self.assertEqual(menu.autosave_deadline.interval(), 30_000)
            # Acelera el plazo máximo. Todas las ediciones llegan antes del plazo de inactividad.
            menu.autosave_deadline.setInterval(80)
            try:
                def change(marker):
                    window.timeline.set_markers((marker,))
                    menu.changed()
                    menu.record_history()

                for index in range(40):
                    change(Marker(index + 2, "Edición"))
                    QTest.qWait(10)
                self.assertEqual(len(menu.history), 32)
                self.assertNotIn(original, menu.history)
                self.assertGreater(menu.recovery_revision, 0)
                menu.write_checkpoint()
                wait_until(lambda: menu.active_recovery is None)
                self.assertEqual(load_project(menu.checkpoint, None, Event(), lambda _: None), window.project_snapshot())

                menu._populate_recovery()
                self.assertTrue(any("Marca && equipo" in action.text() for action in menu.recovery.actions()))
                window.show()
                with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
                      patch.object(menu.recovery, "popup") as popup,
                      patch.object(menu, "open") as open_project):
                    menu.offer_recovery()
                    popup.assert_called_once()
                    open_project.assert_not_called()
                change(original.markers[0])
                self.assertFalse(menu.dirty)
                self.assertFalse(menu.checkpoint.exists())
                menu.undo()
                self.assertTrue(menu.dirty)
                menu.redo()
                self.assertFalse(menu.dirty)
                relocated = Project(markers=(Marker(500, "Reubicado"),))
                with patch("mi_video_studio.ui.project_menu.load_project", return_value=relocated):
                    menu._load(target, False, {root / "anterior.mp4": root / "nuevo.mp4"})
                    wait_until(lambda: window.jobs.cancel is None)
                menu.record_history()
                self.assertTrue(menu.dirty)
            finally:
                discard_and_close(window)

    def test_project_autosave_ignores_old_write_and_closes_with_latest_snapshot(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Marker, Project, load_project, save_project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-autosave-overlap-") as folder:
            root = Path(folder)
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoints, menu.checkpoint = root, root / "copia.mvs"
            window.show()
            entered, release = Event(), Event()
            written = []

            def slow_save(path, project, **options):
                if "recovery_name" in options:
                    written.append(project)
                    if len(written) == 1:
                        entered.set()
                        if not release.wait(5):
                            raise OSError("La prueba no liberó la escritura")
                return save_project(path, project, **options)

            def change(value):
                window.timeline.set_markers((Marker(value, "Prueba"),))
                menu.changed()
                return window.project_snapshot()

            try:
                with patch("mi_video_studio.ui.project_menu.save_project", slow_save):
                    first = root / "primero.mvs"
                    menu._show(Project(), first, False)
                    older = change(100)
                    menu.write_checkpoint()
                    wait_until(entered.is_set)
                    self.assertTrue(menu.save())
                    self.assertEqual(load_project(first, None, Event(), lambda _: None), older)
                    self.assertFalse(menu.checkpoint.exists())
                    menu._show(Project(), root / "segundo.mvs", False)
                    change(200)
                    menu.write_checkpoint()
                    change(300)
                    latest = change(400)
                    with patch.object(menu, "ask_pending_changes", return_value="recovery") as choice:
                        self.assertFalse(window.close())
                        self.assertFalse(window.close())
                        self.assertTrue(window.isVisible())
                        self.assertEqual(written, [older])
                        release.set()
                        wait_until(lambda: not window.isVisible())
                        choice.assert_called_once()
                    self.assertEqual(written, [older, latest])
                    self.assertEqual(load_project(menu.checkpoint, None, Event(), lambda _: None), latest)
                    self.assertEqual(set(root.glob(".pending-*.mvs")), set())
            finally:
                release.set()
                discard_and_close(window)

    def test_project_close_cancel_save_failure_then_save(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.projects import Marker, load_project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        buttons = QMessageBox.StandardButton
        with TemporaryDirectory(prefix="mvs-close-save-") as folder:
            root = Path(folder)
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoints, menu.checkpoint = root, root / "sesion.mvs"
            window.show()
            window.timeline.set_markers((Marker(100, "Inicio"),))
            menu.changed()
            before = window.project_snapshot()
            try:
                def respond(action):
                    def finish():
                        prompt = app.activeModalWidget()
                        if isinstance(prompt, QMessageBox):
                            action(prompt)
                    QTimer.singleShot(0, finish)

                respond(lambda prompt: QTest.keyClick(prompt, Qt.Key.Key_Escape))
                self.assertFalse(window.close())
                respond(lambda prompt: prompt.close())
                self.assertFalse(window.close())
                self.assertTrue(menu.dirty)
                self.assertTrue(window.isVisible())
                self.assertFalse(window.thumbnails.stopping)
                self.assertFalse(window.waveforms.stopping)
                self.assertEqual(window.project_snapshot(), before)

                target = root / "proyecto.mvs"
                with patch.object(menu, "ask_pending_changes", return_value=buttons.Save):
                    with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                        self.assertFalse(window.close())
                    with (patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")),
                          patch("mi_video_studio.ui.project_menu.save_project", side_effect=OSError("Disco lleno")),
                          patch.object(QMessageBox, "warning") as warning):
                        self.assertFalse(window.close())
                        warning.assert_called_once()
                    self.assertTrue(window.isVisible())
                    self.assertTrue(menu.dirty)
                    self.assertFalse(target.exists())
                    self.assertTrue(menu.write_checkpoint())
                    wait_until(lambda: menu.active_recovery is None)
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                        self.assertTrue(window.close())
                self.assertEqual(load_project(target, None, Event(), lambda _: None), before)
                self.assertFalse(menu.checkpoint.exists())
                self.assertFalse(menu.autosave.isActive())
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_project_close_recovery_failure_and_session_ownership(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.projects import Marker, Project, load_project, save_project
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        buttons = QMessageBox.StandardButton
        with TemporaryDirectory(prefix="mvs-close-recovery-") as folder:
            root = Path(folder)
            previous = root / "otra-sesion.mvs"
            project = Project(markers=(Marker(100, "Anterior"),))
            save_project(previous, project)
            previous_bytes = previous.read_bytes()
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoints, menu.checkpoint = root, root / "sesion.mvs"
            window.show()
            try:
                menu._show(project, previous, True)
                window.timeline.set_markers((Marker(200, "Nuevo"),))
                menu.changed()
                updated = window.project_snapshot()
                with (patch.object(menu, "ask_pending_changes", return_value="recovery"),
                      patch("mi_video_studio.ui.project_menu.save_project", side_effect=OSError("Disco lleno")),
                      patch.object(QMessageBox, "question", return_value=buttons.Yes),
                      patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as save_as):
                    self.assertFalse(window.close())
                    wait_until(lambda: menu.close_recovery_revision is None)
                    save_as.assert_called_once()
                self.assertTrue(window.isVisible())
                self.assertEqual(window.project_snapshot(), updated)
                self.assertTrue(menu.dirty)
                self.assertFalse(menu.checkpoint.exists())
                self.assertFalse(window.thumbnails.stopping)
                def keep_recovery():
                    prompt = app.activeModalWidget()
                    if isinstance(prompt, QMessageBox):
                        keep = next((button for button in prompt.buttons()
                                     if button.text() == "Cerrar conservando copia"), None)
                        (keep or prompt.button(buttons.Cancel)).click()

                QTimer.singleShot(0, keep_recovery)
                self.assertFalse(window.close())
                wait_until(lambda: not window.isVisible())
                self.assertTrue(window.close())
                self.assertEqual(load_project(menu.checkpoint, None, Event(), lambda _: None), updated)
                self.assertEqual(previous.read_bytes(), previous_bytes)

                second = MainWindow()
                try:
                    second.project_menu.checkpoints = root
                    second.project_menu.checkpoint = root / "segunda.mvs"
                    second.project_menu._show(updated, menu.checkpoint, True)
                    self.assertTrue(second.project_menu.write_checkpoint())
                    discard_and_close(second)
                    self.assertFalse(second.project_menu.checkpoint.exists())
                    self.assertTrue(menu.checkpoint.exists())
                    self.assertEqual(previous.read_bytes(), previous_bytes)
                finally:
                    discard_and_close(second)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_project_close_waits_for_export_and_thumbnails(self):
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.media import Cancelled, Media
        from mi_video_studio.projects import Marker
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        buttons = QMessageBox.StandardButton

        def wait_for(condition):
            deadline = time.monotonic() + 5
            while not condition() and time.monotonic() < deadline:
                QTest.qWait(20)
            self.assertTrue(condition())

        with TemporaryDirectory(prefix="mvs-close-work-") as folder:
            root = Path(folder)
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoints, menu.checkpoint = root, root / "sesion.mvs"
            window.show()
            window.timeline.set_markers((Marker(100, "Editar"),))
            menu.changed()
            release = Event()
            ended = Event()
            success = Mock()

            def export(cancel, _):
                if cancel.wait(5):
                    release.wait(5)
                    ended.set()
                    raise Cancelled("Exportación cancelada.")
                return None

            try:
                window.run_job("Exportando MP4…", export, success)
                with patch.object(QMessageBox, "question", return_value=buttons.No):
                    self.assertFalse(window.close())
                self.assertFalse(window.jobs.cancel.is_set())
                with (patch.object(QMessageBox, "question", return_value=buttons.Yes) as confirm,
                      patch.object(menu, "ask_pending_changes", return_value=buttons.Cancel) as choice):
                    self.assertFalse(window.close())
                    self.assertFalse(window.close())
                    self.assertTrue(window.jobs.cancel.is_set())
                    choice.assert_not_called()
                    release.set()
                    wait_for(lambda: window.jobs.cancel is None)
                    confirm.assert_called_once()
                    choice.assert_called_once()
                self.assertTrue(ended.is_set())
                success.assert_not_called()
                self.assertTrue(window.isVisible())

                picture = root / "foto.png"
                image = QImage(16, 16, QImage.Format.Format_RGB32)
                image.fill(0xFFFF8800)
                self.assertTrue(image.save(str(picture)))
                clip = VideoClip(Media(picture, 0, 16, 16, 0, False, still=True), 0, 1)
                tools = object()
                with patch("mi_video_studio.ui.timeline_thumbnails.read_thumbnail", return_value=picture.read_bytes()):
                    window.thumbnails.prepare(tools, (clip,))
                    wait_for(lambda: window.thumbnails.get(tools, clip) is not None)
                self.assertFalse(window.thumbnails.get(tools, clip).isNull())

                release_thumb = Event()
                started_thumb = Event()

                def slow_thumbnail(_tools, _media, _time, cancel):
                    started_thumb.set()
                    cancel.wait(5)
                    release_thumb.wait(5)
                    raise Cancelled("Miniatura cancelada.")

                with patch("mi_video_studio.ui.timeline_thumbnails.read_thumbnail", slow_thumbnail):
                    window.thumbnails.cache.clear()
                    window.thumbnails.prepare(tools, (clip,))
                    wait_for(started_thumb.is_set)
                    try:
                        with patch.object(menu, "ask_pending_changes", return_value=buttons.Discard) as choice:
                            self.assertFalse(window.close())
                            self.assertTrue(window.isVisible())
                            self.assertTrue(window.thumbnails.jobs.cancel.is_set())
                            release_thumb.set()
                            wait_for(lambda: not window.isVisible())
                            choice.assert_called_once()
                    finally:
                        release_thumb.set()
            finally:
                release.set()
                discard_and_close(window)
                app.processEvents()

    def test_qt_profile_close_cleans_preview_sessions_twice_and_preserves_foreign_data(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.projects import Marker, Project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        root = self.qt_root
        self.qt_library.mkdir(parents=True, exist_ok=True)
        library_sentinel = self.qt_library / "ajena.txt"
        library_sentinel.write_text("biblioteca ajena", encoding="utf-8")
        self.qt_recovery.mkdir(parents=True, exist_ok=True)
        foreign_recovery = self.qt_recovery / "sesion-ajena.mvs"
        foreign_recovery.write_text("recuperación ajena", encoding="utf-8")
        settings = QSettings(str(self.qt_settings), QSettings.Format.IniFormat)
        settings.setValue("projects/recent", [str(root / "otro-proyecto.mvs")])
        settings.setValue("library/recent_use", ["identificador-ajeno"])
        settings.sync()
        del settings
        settings_bytes = self.qt_settings.read_bytes()
        library_bytes = library_sentinel.read_bytes()
        recovery_bytes = foreign_recovery.read_bytes()
        source = root / "base.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=0.5",
                 "-c:v", "libx264", source])
        media = tools.probe(source)
        project = Project((media,), Edit(media, 0, 0.5, edge=0))
        checkpoints = []
        for session in range(2):
            window = MainWindow()
            menu = window.project_menu
            self.assertEqual(Path(window.settings.fileName()), self.qt_settings)
            self.assertEqual(menu.checkpoints, self.qt_recovery)
            checkpoint = menu.checkpoint
            checkpoints.append(checkpoint)
            window.preview.audio.setMuted(True)
            window.show()
            window.restore_project(project)
            window.render(True)
            wait_until(lambda: window.proxy is not None, timeout=10)
            proxy, proxy_dir = window.proxy, window.proxy.parent
            self.assertTrue(proxy_dir.is_dir())
            wait_until(lambda: bool(window.preview.player.source().toLocalFile())
                       and Path(window.preview.player.source().toLocalFile()).resolve() == proxy.resolve())
            window.timeline.set_markers((Marker(100 + session, "Cambio"),))
            menu.changed()
            self.assertTrue(menu.history_timer.isActive())
            self.assertTrue(menu.autosave.isActive())
            self.assertTrue(menu.autosave_deadline.isActive())
            discard_and_close(window)
            self.assertTrue(window.close_complete)
            self.assertFalse(window.isVisible())
            self.assertFalse(menu.history_timer.isActive())
            self.assertFalse(menu.autosave.isActive())
            self.assertFalse(menu.autosave_deadline.isActive())
            self.assertFalse(checkpoint.exists())
            self.assertFalse(proxy_dir.exists())
            self.assertIsNone(window.output.preview_session)
            QTest.qWait(0)
            app.processEvents()
        QTest.qWait(2100)
        for checkpoint in checkpoints:
            self.assertFalse(checkpoint.exists())
        self.assertEqual(self.qt_settings.read_bytes(), settings_bytes)
        self.assertEqual(library_sentinel.read_bytes(), library_bytes)
        self.assertEqual(foreign_recovery.read_bytes(), recovery_bytes)
        self.assertEqual(set(self.qt_recovery.iterdir()), {foreign_recovery})

    def test_output_preview_cleanup_retries_and_logs_when_file_stays_locked(self):
        import shutil

        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.session_cleanup import TemporarySession
        from mi_video_studio.ui.export_coordinator import ExportCoordinator

        app = QApplication.instance() or QApplication([])

        class Parent(QObject):
            def __init__(self):
                super().__init__()
                self.idle = 0

            def _canvas_idle(self):
                self.idle += 1

        parent = Parent()
        coordinator = ExportCoordinator(parent, lambda *_: None, lambda *_: None,
                                        lambda *_: None, lambda *_: None)
        session = TemporarySession(prefix="mvs-output-lock-")
        coordinator.preview_session = session
        path = session.path
        real_rmtree = shutil.rmtree
        attempts = []

        def locked_once(target):
            attempts.append(target)
            if len(attempts) == 1:
                raise PermissionError("archivo en uso")
            return real_rmtree(target)

        locked = TemporarySession(prefix="mvs-output-final-")
        locked_path = locked.path
        try:
            with patch("mi_video_studio.session_cleanup.shutil.rmtree", side_effect=locked_once):
                self.assertFalse(coordinator.cleanup())
                self.assertIs(coordinator.preview_session, session)
                self.assertTrue(coordinator.cleanup_timer.isActive())
                QTest.qWait(80)
                self.assertGreaterEqual(parent.idle, 1)
                self.assertTrue(coordinator.cleanup())
            self.assertFalse(path.exists())
            self.assertIsNone(coordinator.preview_session)

            coordinator.preview_session = locked
            with patch("mi_video_studio.session_cleanup.shutil.rmtree",
                       side_effect=PermissionError("sigue en uso")), \
                    patch("mi_video_studio.ui.export_coordinator.monotonic", side_effect=(100.0, 102.5)):
                with self.assertLogs("mi_video_studio.session_cleanup", level="WARNING") as logs:
                    self.assertTrue(coordinator.cleanup())
            self.assertIn("No se pudo retirar", logs.output[0])
            self.assertIsNone(coordinator.preview_session)
            self.assertTrue(locked_path.exists())
        finally:
            coordinator.cleanup_timer.stop()
            for leftover in (path, locked_path):
                if leftover.exists():
                    real_rmtree(leftover)
            app.processEvents()

    def test_audio_mixer_selects_current_clip_and_keeps_other_levels(self):
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit, VideoClip
        from mi_video_studio.ui.audio_mixer import AudioMixer

        app = QApplication.instance() or QApplication([])
        video = Media(Path("video.mp4"), 15, 160, 90, 30, True)
        photo = Media(Path("foto.png"), 0, 160, 90, 0, False, still=True)
        edit = Edit(video, 0, 3, following_clips=(VideoClip(photo, 0, 2), VideoClip(video, 0, 15, volume=75)))
        dialog = AudioMixer(None, None, edit, 6)
        self.assertEqual(dialog.listen.interval, (6, 16))
        self.assertEqual(dialog.video.choice.currentData(), 2)
        self.assertEqual(dialog.video.slider.value(), 75)
        dialog.video.volume.setValue(20)
        dialog.video.choice.setCurrentIndex(0)
        self.assertEqual(dialog.video.volume.value(), 100)
        dialog.video.slider.setValue(50)
        self.assertEqual([clip.volume for clip in dialog.edit.clips], [50, 100, 20])
        self.assertEqual(dialog.edit.clips[1], edit.clips[1])
        dialog.reject()

    def test_audio_mixer_preview_cancel_apply_undo_export(self):
        import io
        import wave
        from array import array
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit, Overlay, export_mp4
        from mi_video_studio.ui.main_window import AudioMixer, MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-mix-") as directory:
            root = Path(directory).resolve()
            video, audio = root / "base.mp4", root / "voz.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=330:duration=2", "-c:v", "libx264", "-c:a", "aac", video])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=660:duration=2", audio])
            base, voice = tools.probe(video), tools.probe(audio)
            edit = Edit(base, 0, 2, edge=0, volume=0, overlay=Overlay(base, 0, 1, volume=0),
                        sound=AudioClip(voice, 0, 2, name="Voz"),
                        extra_audio=(AudioClip(base, 0, 2, name="Música", volume=30),
                                     AudioClip(voice, 0, 2, name="Fija", locked=True, muted=True)))
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()

            def cancel(dialog):
                dialog.video.volume.setValue(25)
                dialog.overlays.volume.setValue(50)
                self.assertEqual(dialog.edit.volume, 25)
                self.assertEqual(dialog.edit.overlay.volume, 50)
                return 0

            def apply(dialog):
                dialog.show()
                dialog.listen.output.setMuted(True)
                self.assertFalse(dialog.apply.isEnabled())
                self.assertFalse(dialog.tracks[2].mute.isEnabled())
                dialog.tracks[0].slider.setValue(40)
                dialog.tracks[1].mute.click()
                dialog.before.click()
                self.assertEqual(dialog.listen.edit, edit)
                dialog.before.click()
                self.assertEqual(dialog.listen.edit.sound.volume, 40)
                dialog.start.setValue(0.2)
                dialog.listen.play.click()
                deadline = time.monotonic() + 10
                while dialog.listen.jobs.cancel is not None and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertIsNotNone(dialog.listen.buffer, dialog.listen.feedback.text())
                with wave.open(io.BytesIO(bytes(dialog.listen.buffer.data()))) as wav:
                    self.assertEqual((wav.getframerate(), wav.getnchannels()), (48000, 2))
                    self.assertAlmostEqual(wav.getnframes() / 48000, 1.8, delta=0.03)
                    peak = max(array("h", wav.readframes(wav.getnframes())))
                    self.assertAlmostEqual(peak, 4095 * 0.4 / 2**0.5, delta=50)
                dialog.tracks[0].mute.click()
                self.assertFalse(dialog.listen.play.isEnabled())
                dialog.tracks[0].mute.click()
                dialog.apply.click()
                return dialog.result()

            try:
                window.restore_project(Project((base, voice), edit))
                self.assertTrue(window.mixer_button.isEnabled())
                with patch.object(AudioMixer, "exec", cancel):
                    window.open_mixer()
                self.assertEqual(window.snapshot_edit(), edit)
                with patch.object(AudioMixer, "exec", apply):
                    window.open_mixer()
                updated = window.snapshot_edit()
                self.assertEqual(updated.sound.volume, 40)
                self.assertTrue(updated.extra_audio[0].muted)
                self.assertEqual(updated.extra_audio[1], edit.extra_audio[1])
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), edit)
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit(), updated)
                target = root / "resultado.mp4"
                export_mp4(tools, updated, target, Event(), lambda _: None)
                pcm = capture([tools.ffmpeg, "-v", "error", "-i", target, "-ss", "0.4", "-t", "1",
                               "-ac", "2", "-f", "s16le", "-"], binary=True)
                self.assertAlmostEqual(max(array("h", pcm)), 4095 * 0.4 / 2**0.5, delta=150)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                QTest.qWait(300)

    def test_photo_primary_duration_music_restore_and_export(self):
        import json
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.projects import save_project, load_project
        from mi_video_studio.render import export_mp4
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.media_list import media_tracks
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-foto-") as directory:
            root = Path(directory).resolve()
            photo, music = root / "fondo.png", root / "música.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=180x320",
                     "-frames:v", "1", "-threads", "1", photo])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=6.25", music])
            original = photo.read_bytes()
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()

            def wait_for(condition):
                deadline = time.monotonic() + 15
                while not condition() and time.monotonic() < deadline:
                    QTest.qWait(25)
                self.assertTrue(condition())
            try:
                window.import_media([photo, music])
                wait_for(lambda: window.jobs.cancel is None and window.preview.photo.jobs.cancel is None)
                self.assertTrue(window.preview.photo_mode)
                self.assertFalse(window.preview.photo.picture.isNull())
                self.assertEqual(window.snapshot_edit().duration, 5)
                self.assertEqual(media_tracks(window.snapshot_edit().base), ("video", "overlay"))
                self.assertTrue(window.inspector.photo_duration.isVisible())
                self.assertTrue(window.inspector.start.isHidden())
                window.inspector.photo_duration.setValue(3.5)
                self.assertEqual(window.snapshot_edit().duration, 3.5)
                window.library.setCurrentRow(1)
                window.audio_button.click()
                window.select_clip(0)
                window.inspector.fit_audio.click()
                self.assertAlmostEqual(window.snapshot_edit().duration, 188/30)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().duration, 3.5)
                window.project_menu.redo()
                window.seek_timeline(5.5)
                self.assertAlmostEqual(window.timeline.time, 5.5)
                window.preview.jump(-5)
                self.assertAlmostEqual(window.timeline.time, 0.5)
                self.assertEqual(window.preview.seek.value(), 500)
                project = window.project_snapshot()
                path = save_project(root / "foto.mvs", project)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], 12)
                loaded = load_project(path, tools, Event(), lambda _: None)
                self.assertEqual(loaded, project)
                target = root / "resultado.mp4"
                export_mp4(tools, loaded.edit, target, Event(), lambda _: None)
                output = tools.probe(target)
                self.assertGreater(output.height, output.width)
                self.assertTrue(output.has_audio)
                self.assertAlmostEqual(output.duration, 188/30, delta=0.05)
                window.library.setCurrentRow(0)
                window.append_button.click()
                self.assertEqual(len(window.snapshot_edit().clips), 2)
                self.assertTrue(window.inspector.fit_audio.isHidden())
                window.import_media([target])
                wait_for(lambda: window.jobs.cancel is None)
                window.library.setCurrentRow(2)
                window.append_button.click()
                self.assertFalse(window.preview.photo_mode)
                self.assertFalse(window.inspector.start.isHidden())
                window.seek_timeline(0.25)
                self.assertTrue(window.preview.photo_mode)
                window.seek_timeline(12)
                self.assertFalse(window.preview.photo_mode)
                self.assertTrue(window.preview.transport[-1].isEnabled())
                self.assertEqual(photo.read_bytes(), original)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                wait_for(lambda: not window.isVisible())
                QTest.qWait(100)

    def test_timeline_playhead_reuses_tracks_and_refreshes_after_changes(self):
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.media import Media
        from mi_video_studio.projects import Marker
        from mi_video_studio.render import AudioClip, Edit
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.timeline import Timeline
        from mi_video_studio.waveforms import Waveform

        app = QApplication.instance() or QApplication([])
        media = Media(Path("prueba.mp4"), 600, 160, 90, 30, True)
        edit = Edit(media, 0, 1, sound=AudioClip(media, 0, 600),
                    following_clips=tuple(VideoClip(media, i, i + 1) for i in range(1, 600)),
                    cues=tuple(Cue(i, i + 1, "Texto") for i in range(600)))
        timeline = Timeline()
        timeline.waveforms = Mock()
        timeline.waveforms.get.return_value = Waveform(600 / 3200, (0.1, 0.9) * 1600)
        timeline.set_edit(edit)
        timeline.resize(1000, timeline.track_height)
        timeline.show()
        try:
            app.processEvents()
            timeline.set_position(20)
            initial = timeline.grab().toImage()
            calls = timeline.waveforms.get.call_count
            self.assertGreater(calls, 0)
            for position in range(21, 42):
                timeline.set_position(position, follow=True)
                app.processEvents()
            self.assertNotEqual(timeline.grab().toImage(), initial)
            timeline.set_position(20)
            self.assertEqual(timeline.grab().toImage(), initial)
            self.assertEqual(timeline.waveforms.get.call_count, calls)
            timeline.set_markers((Marker(40000, "Punto"),))
            self.assertNotEqual(timeline.grab().toImage(), initial)
            timeline.set_zoom(10, 0)
            timeline.set_position(450, follow=True)
            zoomed = timeline.grab().toImage()
            self.assertGreater(timeline.view_start, 0)
            timeline.waveforms.get.return_value = Waveform(600 / 3200, (0.01,) * 3200)
            timeline.refresh_tracks()
            self.assertNotEqual(timeline.grab().toImage(), zoomed)
            self.assertGreater(timeline.waveforms.get.call_count, calls)
        finally:
            timeline.close()

    def test_project_copy_moved_reopens_and_exports_without_originals(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        from mi_video_studio.groups import set_group
        from mi_video_studio.projects import Marker, Project, load_project
        from mi_video_studio.render import AudioClip, Edit, Overlay, export_mp4
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.subtitles import Cue, CaptionStyle
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.project_copy_dialog import ProjectCopyDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-traslado-") as directory:
            root = Path(directory).resolve()
            inputs = root / "Originales"
            (inputs / "Otra").mkdir(parents=True)
            first, second = inputs / "Toma.mp4", inputs / "Otra" / "Toma.mp4"
            for path, color in ((first, "blue"), (second, "red")):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=1",
                         "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", path])
            text = inputs / "letras.srt"
            text.write_text("1\n00:00:00,000 --> 00:00:00,900\nHola\n", encoding="utf-8")
            media, other = tools.probe(first), tools.probe(second)
            edit = Edit(media, 0, 1, edge=0, following_clips=(VideoClip(other, 0, 1),),
                        sound=AudioClip(other, 0, 1), overlay=Overlay(media, 1, 0.5),
                        cues=(Cue(0, 0.9, "Hola"),), style=CaptionStyle.from_base("Publicidad"))
            edit = set_group(edit, {("subtitle", 0), ("audio", 0)})
            project = Project((media, other), edit, (text,), (Marker(1000, "Corte"),))
            expected = [p.read_bytes() for p in (first, second, text)]
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            menu = window.project_menu
            menu.checkpoints = root / "recovery"
            menu.checkpoint = root / "recovery" / "check.mvs"
            menu._show(project, inputs / "Anuncio.mvs", False)
            window.timeline.set_markers((*project.markers, Marker(1500, "Cambios pendientes")))
            menu.changed()
            project = window.project_snapshot()
            decisions = []

            def choose(dialog):
                decisions.append((dialog.name.text(), dialog.files.count()))
                dialog.texts.click()
                dialog.choose.click()
                dialog.confirm.click()
                return dialog.result()

            try:
                with patch.object(ProjectCopyDialog, "exec", choose), \
                        patch.object(QFileDialog, "getExistingDirectory", return_value=str(root)), \
                        patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No), \
                        patch.object(QMessageBox, "warning") as warning:
                    menu.copy_action.trigger()
                    deadline = time.monotonic() + 15
                    while window.jobs.cancel is not None and time.monotonic() < deadline:
                        QTest.qWait(20)
                    warning.assert_not_called()
                self.assertEqual(decisions, [("Anuncio", 2)])
                self.assertEqual(menu.path, inputs / "Anuncio.mvs")
                self.assertTrue(menu.dirty)
                self.assertEqual(window.project_snapshot(), project)
                self.assertEqual([p.read_bytes() for p in (first, second, text)], expected)
            finally:
                menu.dirty = False
                discard_and_close(window)
                QTest.qWait(200)
            moved = root / "Disco externo ñ"
            (root / "Anuncio").rename(moved)
            inputs.rename(root / "Fuera de línea")
            loaded = load_project(moved / "Anuncio.mvs", tools, Event(), lambda _: None)
            self.assertEqual(loaded.markers, project.markers)
            self.assertEqual(loaded.edit.style, edit.style)
            self.assertEqual(loaded.edit.cues, edit.cues)
            self.assertEqual(loaded.edit.sound.group_id, edit.sound.group_id)
            paths = [m.path for m in loaded.media] + list(loaded.sources)
            self.assertEqual([p.read_bytes() for p in paths], expected)
            self.assertTrue(all(p.parent == moved / "Medios" for p in paths))
            self.assertEqual(len(list((moved / "Medios").iterdir())), 3)
            output = root / "video.mp4"
            export_mp4(tools, loaded.edit, output, Event(), lambda _: None)
            self.assertAlmostEqual(tools.probe(output).duration, 2, delta=0.05)

    def test_export_review_missing_retry_and_locate(self):
        from dataclasses import replace
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog
        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit, H264Encoder
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.export_dialog import ExportSummaryDialog
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-revision-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", source])
            original = source.read_bytes()
            media = tools.probe(source)
            voice = replace(media, path=root / "voz.mp4")
            edit = Edit(media, 0, 2, sound=AudioClip(voice, 0, 1), titles=(Title("Fin", 1.5, 3),))
            project = Project((media, voice), edit)
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()
            window.restore_project(project)
            dialog = ExportSummaryDialog(window, edit, H264Encoder.CPU, tools)
            dialog.resize(510, 350)
            dialog.show()

            def wait_review():
                deadline = time.monotonic() + 5
                while dialog.jobs.cancel and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertIsNone(dialog.jobs.cancel)

            try:
                target = root / "salida.mp4"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                    dialog._choose_target()
                wait_review()
                self.assertFalse(dialog.confirm.isEnabled())
                self.assertTrue(dialog.issues[0].blocking)
                dialog.accept()
                self.assertTrue(dialog.isVisible())
                voice.path.write_bytes(b"x")
                dialog.retry.click()
                wait_review()
                self.assertFalse(dialog.confirm.isEnabled())
                self.assertIn("inspeccionar", dialog.issues[0].message)
                voice.path.write_bytes(original)
                dialog.retry.click()
                wait_review()
                self.assertEqual(dialog.target, target)
                self.assertTrue(dialog.confirm.isEnabled())
                self.assertEqual(len(dialog.issues), 1)
                dialog.sample.setChecked(True)
                wait_review()
                self.assertEqual(dialog.target, target)
                self.assertTrue(dialog.confirm.isEnabled())
                dialog.locate.click()
                self.assertFalse(dialog.isVisible())
                window._locate_export_issue(dialog.focus_issue)
                self.assertEqual(window.timeline.active_selection, ("title", 0))
                self.assertAlmostEqual(window.timeline.time, 1.5, delta=0.04)
                self.assertEqual(window.project_snapshot(), project)
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(target.exists())
            finally:
                dialog.reject()
                wait_review()
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                QTest.qWait(100)

    def test_batch_review_shows_warnings_and_errors_on_each_row(self):
        from dataclasses import replace
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.batch import BatchState
        from mi_video_studio.projects import Project, save_project
        from mi_video_studio.render import Edit, H264Encoder
        from mi_video_studio.ui.batch_dialog import BatchDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-revision-lote-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            bad_media = replace(media, path=root / "averiado.mp4")
            bad_media.path.write_bytes(b"x")
            valid = save_project(root / "valido.mvs", Project((media,), Edit(media, 0, 1, edge=0)))
            damaged = save_project(root / "averiado.mvs", Project((bad_media,), Edit(bad_media, 0, 1)))
            dialog = BatchDialog(None, tools, H264Encoder.CPU)
            dialog.directory = root
            dialog.enqueue(valid)
            dialog.enqueue(damaged)
            dialog.sample.setChecked(True)
            dialog._replan_missing()
            dialog._refresh()
            dialog.show()
            try:
                dialog.start_batch.click()
                wait_until(lambda: dialog.jobs.cancel is None)
                dialog.table.selectRow(0)
                self.assertEqual(dialog.table.item(0, 5).text(), "Exportado · avisos")
                self.assertIn("sin sonido", dialog.detail.toPlainText())
                dialog.table.selectRow(1)
                self.assertTrue(dialog.table.item(1, 5).text().startswith("Error · "))
                self.assertIn("inspeccionar", dialog.detail.toPlainText())
                self.assertTrue((root / "valido.mp4").is_file())
                self.assertEqual(bad_media.path.read_bytes(), b"x")
            finally:
                dialog.reject()
                app.processEvents()

    def test_batch_queue_profiles_capture_progress_time_and_retry_only_failed(self):
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.edit_settings import ExportProfile
        from mi_video_studio.projects import Project, save_project
        from mi_video_studio.render import Edit, H264Encoder
        from mi_video_studio.ui.batch_dialog import BatchDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-lote-perfil-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac",
                     "-shortest", source])
            media = tools.probe(source)
            reels = ExportProfile("9:16", 0, 25, H264Encoder.CPU.value, 320, 180)
            youtube = ExportProfile("16:9", 0, 24, H264Encoder.CPU.value, 240, 180)
            project = save_project(root / "pieza.mvs", Project((media,), Edit(media, 0, 0.5, edge=0)))
            digest = project.read_bytes()
            destination = root / "vertical"
            destination.mkdir()
            profiles = {"Formato del proyecto": None, "Reels": reels, "YouTube": youtube}
            dialog = BatchDialog(None, tools, H264Encoder.QUICK_SYNC, profiles)
            dialog.directory = destination
            self.assertTrue(dialog.enqueue(project, "Reels", reels))
            self.assertFalse(dialog.enqueue(project, "Reels", reels))
            self.assertTrue(dialog.enqueue(project, "YouTube", youtube))
            dialog._replan_missing()
            dialog._refresh()
            dialog.show()
            try:
                self.assertEqual(dialog.table.rowCount(), 2)
                self.assertEqual(dialog.table.item(0, 1).text(), "Reels")
                self.assertEqual(dialog.table.item(1, 1).text(), "YouTube")
                self.assertEqual({dialog.table.item(row, 2).text() for row in range(2)},
                                 {"pieza - Reels.mp4", "pieza - YouTube.mp4"})
                dialog.profile.setCurrentIndex(dialog.profile.findText("YouTube"))
                self.assertEqual(dialog.queue[0].request.profile, reels)
                dialog.start_batch.click()
                wait_until(lambda: dialog.jobs.cancel is None, timeout=20)
                for row in range(2):
                    self.assertEqual(dialog.table.item(row, 5).text(), "Exportado")
                    self.assertEqual(dialog.table.item(row, 3).text(), "100 %")
                    self.assertTrue(dialog.table.item(row, 4).text().endswith(" s"))
                    self.assertNotEqual(dialog.table.item(row, 4).text(), "—")
                for name, (width, height, fps) in (("pieza - Reels.mp4", (320, 180, 25)),
                                                   ("pieza - YouTube.mp4", (240, 180, 24))):
                    output = destination / name
                    info = tools.probe(output)
                    self.assertEqual((info.width, info.height), (width, height))
                    self.assertAlmostEqual(info.fps, fps)
                    capture([tools.ffmpeg, "-v", "error", "-i", output, "-f", "null", "-"], timeout=20)
                self.assertEqual(project.read_bytes(), digest)
            finally:
                dialog.reject()
                app.processEvents()

            first = save_project(root / "primero.mvs", Project((media,), Edit(media, 0, 0.5, edge=0)))
            second = save_project(root / "segundo.mvs", Project((media,), Edit(media, 0, 0.5, edge=0)))
            first_digest, second_digest = first.read_bytes(), second.read_bytes()
            retry_destination = root / "reintento"
            retry_destination.mkdir()
            dialog = BatchDialog(None, tools, H264Encoder.CPU, {"Formato del proyecto": None})
            dialog.directory = retry_destination
            dialog.enqueue(first)
            dialog.enqueue(second)
            dialog._replan_missing()
            dialog._refresh()
            dialog.show()
            try:
                external = retry_destination / "primero.mp4"
                external.write_bytes(b"archivo aparecido")
                dialog.start_batch.click()
                wait_until(lambda: dialog.jobs.cancel is None, timeout=20)
                dialog.table.selectRow(0)
                self.assertTrue(dialog.table.item(0, 5).text().startswith("Error · "))
                self.assertIn("ya existe", dialog.detail.toPlainText())
                self.assertEqual(dialog.table.item(1, 5).text(), "Exportado")
                self.assertEqual(dialog.table.item(1, 3).text(), "100 %")
                self.assertTrue(dialog.retry_failed.isEnabled())
                self.assertFalse(dialog.start_batch.isEnabled())
                completed = (retry_destination / "segundo.mp4").read_bytes()
                dialog.retry_failed.click()
                wait_until(lambda: dialog.jobs.cancel is None, timeout=20)
                self.assertEqual(dialog.table.item(0, 5).text(), "Exportado")
                self.assertEqual(dialog.table.item(1, 5).text(), "Exportado")
                self.assertEqual(dialog.table.item(0, 2).text(), "primero (2).mp4")
                self.assertEqual(external.read_bytes(), b"archivo aparecido")
                self.assertEqual((retry_destination / "segundo.mp4").read_bytes(), completed)
                info = tools.probe(retry_destination / "primero (2).mp4")
                self.assertEqual((info.width, info.height), (160, 90))
                capture([tools.ffmpeg, "-v", "error", "-i", retry_destination / "primero (2).mp4",
                         "-f", "null", "-"], timeout=20)
                self.assertEqual(first.read_bytes(), first_digest)
                self.assertEqual(second.read_bytes(), second_digest)
            finally:
                dialog.reject()
                app.processEvents()

    def test_preview_interval_markers_replay_cancel_and_close(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.projects import Marker, Project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.preview_interval import PreviewIntervalDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-tramo-ui-") as directory:
            root = Path(directory).resolve()
            source = root / "original.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=8",
                     "-f", "lavfi", "-i", "sine=duration=8", "-c:v", "libx264", source])
            original = source.read_bytes()
            media = tools.probe(source)
            project = Project((media,), Edit(media, 0, 8), markers=(Marker(2000, "Entra"), Marker(3500, "Sale")))
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()
            window.restore_project(project)
            window.seek_timeline(1)
            QTest.qWait(200)
            before = window.timeline.time
            dialogs = []

            def wait_for(condition):
                deadline = time.monotonic() + 12
                while not condition() and time.monotonic() < deadline:
                    QTest.qWait(30)
                self.assertTrue(condition())

            def show(dialog):
                dialogs.append(dialog)
                dialog.show()
                return 0

            try:
                with patch.object(PreviewIntervalDialog, "exec", show), patch.object(PreviewIntervalDialog, "deleteLater"):
                    window.preview.interval.click()
                dialog = dialogs[0]
                dialog.audio.setMuted(True)
                self.assertEqual(dialog.bounds, (1, 6))
                dialog.last.setValue(1)
                self.assertFalse(dialog.play.isEnabled())
                dialog.range_controls[2].menu().actions()[0].trigger()
                dialog.range_controls[3].menu().actions()[1].trigger()
                self.assertEqual(dialog.bounds, (2, 3.5))
                dialog.repeat.click()
                self.assertEqual(dialog.player.loops(), -1)
                dialog.play.click()
                self.assertFalse(dialog.first.isEnabled())
                wait_for(lambda: dialog.jobs.cancel is None)
                self.assertIsNotNone(dialog.path, dialog.summary.text())
                wait_for(lambda: dialog.player.position() > 50)
                dialog.play.click()
                self.assertFalse(dialog.player.isPlaying())
                path = dialog.path
                self.assertAlmostEqual(tools.probe(path).duration, 1.5, delta=0.05)
                dialog.play.click()
                self.assertIsNone(dialog.jobs.cancel)
                self.assertEqual(dialog.path, path)
                dialog.first.setValue(0)
                dialog.play.click()
                dialog.play.click()
                wait_for(lambda: dialog.jobs.cancel is None)
                self.assertIn("cancelada", dialog.summary.text())
                dialog.play.click()
                dialog.reject()
                wait_for(lambda: not dialog.isVisible())
                self.assertFalse(path.parent.exists())
                self.assertEqual(window.project_snapshot(), project)
                self.assertAlmostEqual(window.timeline.time, before, delta=0.05)
                self.assertIsNone(window.proxy)
                self.assertEqual(source.read_bytes(), original)
            finally:
                for dialog in dialogs:
                    dialog.reject()
                    wait_for(lambda: dialog.jobs.cancel is None)
                discard_and_close(window)
                wait_for(lambda: not window.isVisible())
                QTest.qWait(100)

    def test_custom_caption_style_saved_reused_deleted_and_exported(self):
        import json
        from PySide6.QtCore import QSettings
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QColorDialog, QInputDialog, QMessageBox
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.render import Edit, export_mp4
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.caption_style import CaptionStyleDialog, saved_styles
        from mi_video_studio.ui.dialogs import CaptionDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-estilo-propio-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=2",
                     "-c:v", "libx264", source])
            original = source.read_bytes()
            media = tools.probe(source)
            edit = Edit(media, 0, 2, edge=0, cues=(Cue(0, 2, "OFERTA"),))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.restore_project(Project((media,), edit))

            def green(image):
                return any(c.green() > 180 and c.red() < 90 and c.blue() < 90
                           for y in range(image.height()) for x in range(image.width())
                           for c in (image.pixelColor(x, y),))

            def customize(picker):
                picker.show()
                picker.customize.click()
                picker.font_choice.setCurrentText("Verdana")
                picker.size_value.setValue(12)
                with patch.object(QColorDialog, "getColor", return_value=QColor("#00FF00")):
                    picker.colors["color"].click()
                picker.background_opacity.setValue(48)
                with patch.object(QColorDialog, "getColor", return_value=QColor("#FF0000")):
                    picker.colors["background_color"].click()
                self.assertFalse(picker.shadow.isEnabled())
                picker.text_opacity.setValue(94)
                picker.alignment.setCurrentText("Izquierda")
                picker.horizontal_position.setValue(28)
                picker.character_spacing.setValue(10)
                picker.words_per_line.setValue(3)
                picker.max_lines.setValue(2)
                picker.words_per_group.setValue(5)
                picker.letter_case.setCurrentText("Minúsculas")
                picker.fade_in_ms.setValue(300)
                picker.fade_out_ms.setValue(350)
                picker.zoom_in_ms.setValue(420)
                picker.zoom_start.setValue(65)
                picker.bounce_in_ms.setValue(450)
                picker.bounce_peak.setValue(120)
                picker.slide_in_ms.setValue(460)
                picker.slide_offset.setValue(-17)
                with patch.object(QInputDialog, "getText", return_value=("Ofertas", True)):
                    picker.save_button.click()
                deadline = time.monotonic() + 10
                while picker.picture.isNull() and time.monotonic() < deadline:
                    QTest.qWait(25)
                self.assertFalse(picker.picture.isNull(), picker.status.text())
                self.assertTrue(green(picker.picture.toImage()))
                self.assertFalse(picker.animation_controls.isHidden())
                picker.animation_position.setValue(0)
                wait_until(lambda: not picker.picture.isNull(), timeout=10)
                self.assertEqual(picker.running[1], 0)
                self.assertFalse(green(picker.picture.toImage()))
                picker.accept()
                return picker.result()

            def apply(dialog):
                with patch.object(CaptionStyleDialog, "exec", customize):
                    dialog.style_button.click()
                self.assertEqual(window.snapshot_edit(), edit)
                dialog.accept()
                return dialog.result()

            try:
                with patch.object(CaptionDialog, "exec", apply):
                    window.edit_captions()
                project = window.project_snapshot()
                self.assertEqual(project.edit.style.name, "Ofertas")
                self.assertEqual((project.edit.style.background_color, project.edit.style.background_opacity,
                                  project.edit.style.text_opacity, project.edit.style.alignment,
                                  project.edit.style.horizontal_position, project.edit.style.character_spacing),
                                 ("#FF0000", 48, 94, "left", 28, 10))
                self.assertEqual((project.edit.style.words_per_line, project.edit.style.max_lines,
                                  project.edit.style.words_per_group, project.edit.style.letter_case), (3, 2, 5, "lower"))
                self.assertEqual((project.edit.style.fade_in_ms, project.edit.style.fade_out_ms), (300, 350))
                self.assertEqual((project.edit.style.zoom_in_ms, project.edit.style.zoom_start), (420, 65))
                self.assertEqual((project.edit.style.bounce_in_ms, project.edit.style.bounce_peak), (450, 120))
                self.assertEqual((project.edit.style.slide_in_ms, project.edit.style.slide_offset), (460, -17))
                path = save_project(root / "estilo.mvs", project)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], 22)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), edit)
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit(), project.edit)
                window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
                draft = CaptionDialog(window, edit.cues, edit)
                picker = CaptionStyleDialog(draft, None, edit, edit.cues[0])
                picker.choice.setCurrentText("Mis estilos · Ofertas")
                self.assertEqual(picker.selected_style, project.edit.style)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    picker.remove_button.click()
                self.assertFalse(saved_styles(window.settings))
                picker.reject()
                draft.reject()
                loaded = load_project(path, tools, Event(), lambda _: None)
                self.assertEqual(loaded, project)
                target = root / "salida.mp4"
                export_mp4(tools, loaded.edit, target, Event(), lambda _: None)
                frame = capture([tools.ffmpeg, "-v", "error", "-ss", "1", "-i", target, "-frames:v", "1",
                                 "-f", "image2pipe", "-c:v", "png", "-"], binary=True)
                self.assertTrue(green(QImage.fromData(frame)))
                window._subtitled(window.snapshot_edit(), ((Cue(0, 1, "Nuevo"),), ""))
                self.assertEqual(window.snapshot_edit().style, project.edit.style)
                self.assertEqual(source.read_bytes(), original)
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                QTest.qWait(100)

    def test_copy_blocks_keyboard_menu_undo_export(self):
        from PySide6.QtCore import QPoint, Qt, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit, Overlay, export_mp4
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-copy-") as directory:
            root = Path(directory).resolve()
            video = root / "azul.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=5",
                     "-f", "lavfi", "-i", "sine=duration=5", "-c:v", "libx264", video])
            original = video.read_bytes()
            media = tools.probe(video)
            edit = Edit(media, 0, 5, edge=0, sound=AudioClip(media, 0, 1, source_start=1),
                        overlay=Overlay(media, 0.5, 1), titles=(Title("Hola", 0.25, 1),),
                        cues=(Cue(0, 1, "Prueba", (Word(0.1, 0.8, "Prueba"),)),))
            project = Project((media,), edit)
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()
            window.restore_project(project)
            timeline = window.timeline
            ctrl = Qt.KeyboardModifier.ControlModifier
            try:
                window.select_track("title", 0)
                kinds = ("audio", "title", "overlay", "subtitle")
                timeline.select_group({(kind, 0) for kind in kinds})
                QTest.keyClick(timeline, Qt.Key.Key_C, ctrl)
                timeline.set_position(0.25)
                QTest.keyClick(timeline, Qt.Key.Key_V, ctrl)
                self.assertIn("espacio libre", window.statusBar().currentMessage())
                self.assertEqual(window.snapshot_edit(), edit)
                timeline.set_position(2)
                QTest.keyClick(timeline, Qt.Key.Key_V, ctrl)
                result = window.snapshot_edit()
                self.assertEqual(timeline.group_selection, {(kind, 1) for kind in kinds})
                self.assertEqual(result.sound.clips[1].source_start, 1)
                self.assertEqual(result.sound.clips[1].start, 2)
                self.assertEqual(result.titles[1].start, 2.25)
                self.assertEqual(result.overlays[1].start, 2.5)
                self.assertAlmostEqual(result.cues[1].words[0].start, 2.1)
                target = root / "salida.mp4"
                export_mp4(tools, result, target, Event(), lambda _: None)
                self.assertAlmostEqual(tools.probe(target).duration, 5, delta=0.1)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), edit)
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit(), result)
                window.project_menu.undo()

                def choose_paste():
                    menu = app.activePopupWidget()
                    menu.setActiveAction(menu.actions()[0])
                    QTest.keyClick(menu, Qt.Key.Key_Return)

                QTimer.singleShot(0, choose_paste)
                window.timeline_menu(None, 3, timeline.mapToGlobal(QPoint(250, 20)))
                self.assertEqual(window.snapshot_edit().titles[1].start, 3.25)
                window.restore_project(project)
                self.assertIsNone(window.copied_blocks)
                QTest.keyClick(timeline, Qt.Key.Key_C, ctrl)
                QTest.keyClick(timeline, Qt.Key.Key_V, ctrl)
                self.assertEqual(window.snapshot_edit().duration, 10)
                self.assertEqual(timeline.active_selection, ("video", 1))
                self.assertEqual(video.read_bytes(), original)
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                QTest.qWait(100)

    def test_remove_interval_closes_the_gap_and_exports_synchronized_tracks(self):
        import struct

        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton

        from mi_video_studio.projects import Marker, Project
        from mi_video_studio.render import AudioClip, Edit, Overlay, export_mp4
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.remove_interval import RemoveIntervalDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-quitar-tramo-") as directory:
            root = Path(directory).resolve()
            video, music, photo = (root / name for name in ("video.mp4", "voz.wav", "capa.png"))
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=6",
                     "-vf", ("drawbox=0:0:iw:ih:lime:t=fill:enable='between(t,2,3.99)',"
                             "drawbox=0:0:iw:ih:red:t=fill:enable='gte(t,4)'"), "-c:v", "libx264", video])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=660:duration=2", "-filter_complex",
                     "[0:a][1:a][2:a]concat=n=3:v=0:a=1", music])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=40x40",
                     "-frames:v", "1", "-threads", "1", photo])
            originals = {source: source.read_bytes() for source in (video, music, photo)}
            media, voice, still = (tools.probe(source) for source in originals)
            cue = Cue(4.5, 5.5, "DESPUÉS", (Word(4.7, 5.1, "DESPUÉS"),))
            edit = Edit(media, 0, 6, edge=0, sound=AudioClip(voice, 0, 6, name="Voz"),
                        overlay=Overlay(still, 4.5, 0.5, 25, 100, 0),
                        cues=(Cue(2.2, 3.5, "QUITAR"), cue), titles=(Title("Oferta", 4.8, 5.7),))
            markers = (Marker(2000, "Inicio del corte"), Marker(4000, "Fin del corte"))
            project = Project((media, voice, still), edit, markers=markers)
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.resize(990, 680)
            window.show()
            window.restore_project(project)
            action = next(item for item in window.trim_button.menu().actions()
                          if item.text() == "Quitar tramo y cerrar el hueco…")

            def choose_bounds(dialog, accept):
                self.assertFalse(dialog.apply_cut.isEnabled())
                for field, index in (("inicio", 0), ("fin", 1)):
                    if field == "fin" and not accept:
                        dialog.last.lineEdit().selectAll()
                        QTest.keyClicks(dialog.last.lineEdit(), "4")
                        continue
                    chooser = next(button for button in dialog.findChildren(QPushButton)
                                   if button.accessibleName() == f"Usar un marcador para {field}")
                    chooser.menu().actions()[index].trigger()
                self.assertTrue(dialog.apply_cut.isEnabled())
                self.assertEqual(dialog.result_edit.duration, 4)
                self.assertEqual(window.project_snapshot(), project)
                if accept:
                    dialog.accept()
                return QDialog.DialogCode.Accepted if accept else QDialog.DialogCode.Rejected

            def rgb(path, position, x, y):
                data = capture([tools.ffmpeg, "-v", "error", "-ss", str(position), "-i", path,
                                "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], binary=True)
                index = (320 * y + x) * 3
                return tuple(data[index:index + 3])

            def tone_frequency(path, position):
                data = capture([tools.ffmpeg, "-v", "error", "-ss", str(position), "-i", path, "-t", "0.1",
                                "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"], binary=True)
                samples = [value for (value,) in struct.iter_unpack("<h", data)]
                return 10 * sum(left < 0 <= right for left, right in zip(samples, samples[1:]))

            try:
                with patch.object(RemoveIntervalDialog, "exec", lambda dialog: choose_bounds(dialog, False)):
                    action.trigger()
                self.assertEqual(window.project_snapshot(), project)
                with patch.object(RemoveIntervalDialog, "exec", lambda dialog: choose_bounds(dialog, True)):
                    action.trigger()
                changed = window.project_snapshot()
                self.assertEqual(changed.edit.duration, 4)
                self.assertEqual(changed.markers, markers)
                self.assertEqual(changed.edit.overlay.start, 2.5)
                self.assertAlmostEqual(changed.edit.titles[0].start, 2.8)
                self.assertEqual([item.text for item in changed.edit.cues], ["DESPUÉS"])
                self.assertAlmostEqual(changed.edit.cues[0].words[0].start, 2.7)
                destination = root / "resultado.mp4"
                export_mp4(tools, changed.edit, destination, Event(), lambda _: None)
                self.assertAlmostEqual(tools.probe(destination).duration, 4, places=2)
                self.assertGreater(rgb(destination, 0.5, 160, 90)[2], 200)
                self.assertGreater(rgb(destination, 2.25, 160, 90)[0], 200)
                self.assertGreater(rgb(destination, 2.7, 309, 10)[1], 200)
                self.assertAlmostEqual(tone_frequency(destination, 0.5), 440, delta=20)
                self.assertAlmostEqual(tone_frequency(destination, 2.25), 660, delta=20)
                window.project_menu.undo()
                self.assertEqual(window.project_snapshot(), project)
                window.project_menu.redo()
                self.assertEqual(window.project_snapshot(), changed)
                self.assertEqual({source: source.read_bytes() for source in originals}, originals)
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                QTest.qWait(100)

    def test_timeline_markers_add_seek_rename_remove_and_reopen(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QInputDialog, QMenu

        from mi_video_studio.projects import Marker, Project, load_project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-marcadores-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=3",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            edit = Edit(media, 0, 3, edge=0)
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.resize(990, 680)
            window.show()
            window.restore_project(Project((media,), edit))
            timeline = window.timeline
            target = Marker(1250, "Corte & pausa")

            def run_marker_action(marker, label):
                at = QPoint(round(timeline._x(marker.seconds)), timeline.ruler_height - 7)
                invoked = []

                def choose():
                    menu = QApplication.activePopupWidget()
                    if isinstance(menu, QMenu):
                        action = next((item for item in menu.actions() if item.text() == label), None)
                        menu.close()
                        if action is not None:
                            invoked.append(label)
                            action.trigger()

                event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, timeline.mapToGlobal(at))
                QTimer.singleShot(40, choose)
                QApplication.sendEvent(timeline, event)
                self.assertEqual(invoked, [label])
                self.assertTrue(event.isAccepted())

            try:
                timeline.set_position(target.seconds)
                window.marker_button._populate()
                with patch.object(QInputDialog, "getText", return_value=(target.label, True)):
                    window.marker_button.entries.actions()[0].trigger()
                self.assertEqual(window.project_snapshot().markers, (target,))
                window.seek_timeline(0)
                self.assertIn(target.seconds, timeline._drag_targets(()))

                point = QPoint(round(timeline._x(target.seconds)), timeline.ruler_height - 7)
                drawing = timeline.grab()
                scale = drawing.devicePixelRatio()
                flag = drawing.toImage().pixelColor(round(point.x() * scale), round((point.y() - 3) * scale))
                self.assertGreater(flag.green(), 185)
                self.assertLess(flag.red(), 155)
                QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, pos=point)
                self.assertAlmostEqual(timeline.time, target.seconds, places=3)

                renamed = Marker(target.time_ms, "Pausa principal")
                with patch.object(QInputDialog, "getText", return_value=(renamed.label, True)):
                    run_marker_action(target, "Cambiar nombre…")
                self.assertEqual(timeline.markers, (renamed,))
                run_marker_action(renamed, "Quitar marcador")
                self.assertFalse(timeline.markers)
                timeline.set_position(0.75)
                window.project_menu.undo()
                self.assertEqual(timeline.markers, (renamed,))
                self.assertEqual(timeline.time, 0.75)
                window.project_menu.redo()
                self.assertFalse(timeline.markers)
                window.project_menu.undo()

                window.project_menu.path = root / "proyecto.mvs"
                with patch.object(window.project_menu, "_remember"):
                    self.assertTrue(window.project_menu.save())
                saved = load_project(window.project_menu.path, tools, Event(), lambda _: None)
                window.restore_project(Project())
                self.assertFalse(timeline.markers)
                window.restore_project(saved)
                self.assertEqual(timeline.markers, (renamed,))
                self.assertEqual(window.snapshot_edit(), edit)
                window.inspector.end.setValue(1)
                self.assertEqual(timeline.markers, (renamed,))
                self.assertFalse(window.marker_button._within_montage(renamed))
                self.assertNotIn(renamed.seconds, timeline._drag_targets(()))
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                QTest.qWait(100)
                self.assertFalse(window.isVisible())

    def test_timeline_thumbnails_follow_the_trimmed_start_and_undo(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-miniatura-") as directory:
            root = Path(directory).resolve()
            path = root / "dos colores.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x180:r=30:d=2",
                     "-vf", "drawbox=0:0:iw:ih:blue:t=fill:enable='gte(t,1)'", "-c:v", "libx264", path])
            original = path.read_bytes()
            media = tools.probe(path)
            edit = Edit(media, 0, 2, edge=0, following_clips=(VideoClip(media, 0.5, 0.6),))
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.resize(990, 680)
            window.show()
            window.restore_project(Project((media,), edit))

            def wait_for_image(clip):
                deadline = time.monotonic() + 12
                while window.thumbnails.get(window.tools, clip) is None and time.monotonic() < deadline:
                    QTest.qWait(30)
                image = window.thumbnails.get(window.tools, clip)
                self.assertIsNotNone(image)
                self.assertFalse(image.isNull())
                return image

            try:
                first = edit.clips[0]
                self.assertEqual(window.timeline.thumbnail_clips(), (first,))
                initial = wait_for_image(first)
                self.assertGreater(initial.pixelColor(initial.width() // 2, initial.height() // 2).red(), 200)
                window.trim_edge("video", 0, True, 1.2)
                trimmed = window.snapshot_edit().clips[0]
                self.assertAlmostEqual(trimmed.start, 1.2)
                revised = wait_for_image(trimmed)
                self.assertGreater(revised.pixelColor(revised.width() // 2, revised.height() // 2).blue(), 200)

                rendered = window.timeline.grab()
                scale = rendered.devicePixelRatio()
                pixel = rendered.toImage().pixelColor(round((window.timeline.label_width + 29) * scale),
                                                      round((window.timeline.ruler_height + 14) * scale))
                self.assertGreater(pixel.blue(), 200)
                self.assertLess(pixel.red(), 60)

                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().clips, edit.clips)
                self.assertIs(window.thumbnails.get(window.tools, first), initial)
                self.assertEqual(path.read_bytes(), original)
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertFalse(window.isVisible())
                QTest.qWait(100)

    def test_caption_style_previews_draft_and_applies_only_after_confirmation(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, export_mp4
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.caption_style import CaptionStyleDialog
        from mi_video_studio.ui.dialogs import CaptionDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-vista-estilo-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=2",
                     "-c:v", "libx264", source])
            original = source.read_bytes()
            media = tools.probe(source)
            edit = Edit(media, 0, 2, edge=0, cues=(Cue(0, 2, "ANTERIOR"),))
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.restore_project(Project((media,), edit))
            window.select_track("subtitle", 0)

            def preview(picker):
                picker.show()
                picker.choice.setCurrentText("Minimalista")
                picker.choice.setCurrentText("Publicidad")
                deadline = time.monotonic() + 12
                while picker.picture.isNull() and time.monotonic() < deadline:
                    QTest.qWait(30)
                self.assertFalse(picker.picture.isNull(), picker.status.text())
                sample, _ = picker.running
                self.assertEqual((sample.style, sample.cues[0].text, sample.caption_height), ("Publicidad", "OFERTA", 35))
                image = picker.picture.toImage()
                self.assertTrue(any(
                    color.red() > 200 and color.green() > 175 and color.blue() < 160
                    for y in range(image.height()) for x in range(image.width())
                    for color in (image.pixelColor(x, y),)
                ))
                picker.accept()
                return picker.result()

            def change_style(dialog):
                dialog.table.item(0, 2).setText("OFERTA")
                dialog.height_from_bottom.setValue(35)
                with patch.object(CaptionStyleDialog, "exec", preview):
                    dialog.style_button.click()
                self.assertEqual(dialog.caption_style, "Publicidad")
                self.assertEqual(window.snapshot_edit().style, "Clásico")
                dialog.accept()
                return dialog.result()

            try:
                with patch.object(CaptionDialog, "exec", change_style):
                    window.edit_captions()
                changed = window.snapshot_edit()
                self.assertEqual((changed.style, changed.caption_height, changed.cues[0].text),
                                 ("Publicidad", 35, "OFERTA"))
                output = root / "muestra.mp4"
                export_mp4(tools, changed, output, Event(), lambda _: None)
                self.assertAlmostEqual(tools.probe(output).duration, 2, places=2)
                self.assertEqual(source.read_bytes(), original)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), edit)

                draft = CaptionDialog(window, edit.cues, edit, selected=0)
                with patch.object(CaptionStyleDialog, "exec", return_value=QDialog.DialogCode.Rejected):
                    draft.style_button.click()
                self.assertEqual(draft.caption_style, edit.style)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_caption_readability_opens_the_selected_draft_row(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QDialog, QListWidget, QMessageBox

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.dialogs import CaptionDialog

        app = QApplication.instance() or QApplication([])
        media = Media(Path("sin-abrir.mp4"), 6, 320, 180, 30, False)
        cues = (Cue(0, 1, "Hola"), Cue(1, 1.4, "Mañana seguimos con la siguiente parte"), Cue(3, 5, "Adiós"))
        dialog = CaptionDialog(None, cues, Edit(media, 0, 6, edge=0))
        dialog.table.item(2, 1).setText("mal")

        def inspect(report):
            findings = report.findChild(QListWidget)
            self.assertEqual(findings.count(), 2)
            self.assertIn("Poco tiempo de lectura", findings.item(0).text())
            self.assertEqual(findings.item(1).data(Qt.ItemDataRole.UserRole), 2)
            findings.setCurrentRow(1)
            return QDialog.DialogCode.Accepted

        try:
            with patch.object(QDialog, "exec", inspect):
                dialog.review_button.click()
            self.assertEqual(dialog.table.currentRow(), 2)
            self.assertEqual(dialog.cues, cues)
            dialog.table.item(1, 1).setText("00:00:04.000")
            dialog.table.item(2, 1).setText("00:00:05.000")
            with patch.object(QMessageBox, "information") as clear:
                dialog.review_button.click()
                clear.assert_called_once()
        finally:
            dialog.close()
            app.processEvents()

    def test_caption_audio_loads_only_the_row_and_cancels_when_closing(self):
        from io import BytesIO
        import wave

        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.media import Cancelled
        from mi_video_studio.render import AudioClip, Edit
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.dialogs import CaptionDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-escuchar-prueba-") as directory:
            source = Path(directory) / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=4",
                     "-f", "lavfi", "-i", "sine=frequency=380:duration=4", "-c:v", "libx264", "-c:a", "aac", source])
            media = tools.probe(source)
            edit = Edit(media, 0, 4, edge=0, sound=AudioClip(media, 1, 3, name="Voz"))
            cues = (Cue(1, 2.25, "PRIMERO"), Cue(2.5, 3.5, "SEGUNDO"))
            dialog = CaptionDialog(None, cues, edit, selected=0, tools=tools)
            audio = dialog.audio
            audio.output.setMuted(True)
            dialog.show()

            def until(condition):
                deadline = time.monotonic() + 12
                while not condition() and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertTrue(condition(), audio.feedback.text())

            try:
                self.assertEqual(audio.source.currentData(), "mix")
                audio.source.setCurrentIndex(audio.source.findData(0))
                audio.play.click()
                until(lambda: audio.buffer is not None and audio.player.duration() > 0)
                with wave.open(BytesIO(bytes(audio.buffer.data()))) as fragment:
                    self.assertEqual(fragment.getnframes(), 20000)
                    self.assertTrue(any(fragment.readframes(12000)))
                self.assertNotEqual(audio.player.mediaStatus(), QMediaPlayer.MediaStatus.InvalidMedia)
                dialog.table.selectRow(1)
                self.assertEqual(audio.interval, (2.5, 3.5))
                self.assertFalse(audio.active)
                self.assertIsNone(audio.buffer)

                worker_started = Event()

                def wait_for_cancel(_tools, _edit, _source, _target, cancel, **_kwargs):
                    worker_started.set()
                    if cancel.wait(3):
                        raise Cancelled("Operación cancelada.")
                    raise AssertionError("El editor no canceló la preparación")

                with patch("mi_video_studio.ui.caption_audio.extract_edit_voice", side_effect=wait_for_cancel):
                    audio.play.click()
                    until(worker_started.is_set)
                    dialog.reject()
                    until(lambda: not dialog.isVisible() and audio.jobs.cancel is None)
                self.assertEqual(dialog.cues, cues)
            finally:
                dialog.close()
                app.processEvents()

    def test_caption_split_join_and_undo_from_editor(self):
        from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, export_mp4, render_frame
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.dialogs import CaptionDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-dividir-subtitulos-") as directory:
            root = Path(directory).resolve()
            source = root / "fondo.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=3",
                     "-c:v", "libx264", source])
            original = source.read_bytes()
            media = tools.probe(source)
            cue = Cue(0, 2.5, "HOLA MUNDO", (Word(0.2, 0.6, "HOLA"), Word(1.2, 1.9, "MUNDO")))
            edit = Edit(media, 0, 3, edge=0, cues=(cue,))
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.restore_project(Project((media,), edit))

            def split(dialog):
                dialog.table.selectRow(0)
                self.assertTrue(dialog.split_segment.isEnabled())
                with patch.object(QInputDialog, "getItem", return_value=("1. HOLA | MUNDO", True)):
                    dialog.split_segment.click()
                self.assertEqual(dialog.table.rowCount(), 2)
                dialog.accept()
                return dialog.result()

            def join(dialog):
                dialog.table.selectRow(0)
                self.assertTrue(dialog.join_segment.isEnabled())
                dialog.join_segment.click()
                self.assertEqual(dialog.table.rowCount(), 1)
                dialog.accept()
                return dialog.result()

            try:
                with patch.object(CaptionDialog, "exec", split):
                    window.edit_captions()
                self.assertEqual(window.cues, (Cue(0, 1.2, "HOLA", cue.words[:1]),
                                               Cue(1.2, 2.5, "MUNDO", cue.words[1:])))
                revised = window.snapshot_edit()
                self.assertNotEqual(render_frame(tools, revised, 0.5, Event()),
                                    render_frame(tools, revised, 1.5, Event()))
                destination = root / "salida.mp4"
                export_mp4(tools, revised, destination, Event(), lambda _: None)
                self.assertAlmostEqual(tools.probe(destination).duration, 3, places=2)
                self.assertEqual(source.read_bytes(), original)
                with patch.object(CaptionDialog, "exec", join):
                    window.edit_captions()
                self.assertEqual(window.cues, (cue,))
                window.project_menu.undo()
                self.assertEqual(window.cues, revised.cues)

                with (patch.object(CaptionDialog, "exec", return_value=1),
                      patch.object(window.project_menu, "record_history") as history):
                    window.edit_captions()
                    history.assert_not_called()

                dialog = CaptionDialog(window, (cue, Cue(2.5, 3, "FINAL")), edit, selected=0)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                    dialog.join_segment.click()
                self.assertEqual(dialog.table.rowCount(), 2)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_caption_import_commits_sources_only_when_applied(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.projects import Project, load_project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.dialogs import CaptionDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        self.assertIsNotNone(tools)
        with TemporaryDirectory(prefix="mvs-caption-import-") as folder:
            root = Path(folder).resolve()
            video = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:d=1",
                     "-c:v", "libx264", video])
            video_bytes = video.read_bytes()
            media = tools.probe(video)
            prior = root / "anterior.txt"
            prior.write_text("Referencia", encoding="utf-8")
            original = Project((media,), Edit(media, 0, 1), (prior,))
            srt = root / "subtitulos.srt"
            srt_bytes = b"1\n00:00:00,000 --> 00:00:00,900\nHola\n"
            srt.write_bytes(srt_bytes)
            window = MainWindow()
            menu = window.project_menu
            menu.checkpoint = root / "recovery.mvs"
            try:
                menu._show(original, root / "proyecto.mvs", False)
                original = window.project_snapshot()
                history = menu.history[:]
                for method in ("reject", "close"):
                    with self.subTest(cancel=method):
                        def cancel(dialog):
                            dialog._import()
                            self.assertEqual(dialog.table.rowCount(), 1)
                            dialog.show()
                            getattr(dialog, method)()
                            return dialog.result()

                        with (patch.object(CaptionDialog, "exec", cancel),
                              patch.object(QFileDialog, "getOpenFileName", return_value=(str(srt), ""))):
                            window.edit_captions()
                        self.assertNotIn(srt.resolve(), window.sources)
                        self.assertEqual(window.project_snapshot(), original)
                        self.assertEqual(menu.history, history)
                        self.assertEqual(menu.history_index, 0)
                        self.assertFalse(menu.dirty)

                def apply_sources_only(dialog):
                    dialog._import()
                    with (patch.object(QFileDialog, "getSaveFileName", return_value=(str(srt), "")),
                          patch.object(QMessageBox, "warning") as warning):
                        dialog._save()
                        warning.assert_called_once()
                    dialog.table.removeRow(0)
                    dialog.accept()
                    return dialog.result()

                with (patch.object(CaptionDialog, "exec", apply_sources_only),
                      patch.object(QFileDialog, "getOpenFileName", return_value=(str(srt), "")),
                      patch.object(window, "edit_changed") as edit_changed):
                    window.edit_captions()
                    edit_changed.assert_not_called()
                self.assertTrue(menu.dirty)
                self.assertEqual(window.sources, {video.resolve(), prior.resolve(), srt.resolve()})
                self.assertEqual(window.snapshot_edit(), original.edit)
                menu.undo()
                self.assertEqual(window.project_snapshot(), original)
                menu.redo()
                self.assertIn(srt.resolve(), window.sources)
                self.assertEqual(len(menu.history), 2)

                def apply_with_row(dialog):
                    dialog._import()
                    dialog.accept()
                    return dialog.result()

                with (patch.object(CaptionDialog, "exec", apply_with_row),
                      patch.object(QFileDialog, "getOpenFileName", return_value=(str(srt), ""))):
                    window.edit_captions()
                self.assertEqual([cue.text for cue in window.cues], ["Hola"])
                self.assertTrue(menu.save())
                reopened = load_project(menu.path, tools, Event(), lambda _: None)
                self.assertEqual(reopened, window.project_snapshot())
                self.assertEqual(reopened.sources.count(srt.resolve()), 1)
                self.assertEqual(srt.read_bytes(), srt_bytes)
                self.assertEqual(video.read_bytes(), video_bytes)
            finally:
                menu.dirty = False
                discard_and_close(window)
                app.processEvents()

    def test_caption_export_resolves_filter_before_overwrite_confirmation(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, import_cues
        from mi_video_studio.ui.dialogs import CaptionDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-caption-export-") as folder:
            root = Path(folder)
            target = root / "publicacion.vtt"
            target.write_bytes(b"anterior")
            media = Media(root / "base.mp4", 3, 320, 180, 30, False)
            cue = Cue(0.1, 1.5, "Ñuñoa, café & té")
            dialog = CaptionDialog(None, (cue,), Edit(media, 0, 3))
            try:
                for answer in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):
                    with (patch.object(QFileDialog, "getSaveFileName",
                                       return_value=(str(target.with_suffix("")), "WebVTT (*.vtt)")) as picker,
                          patch.object(QMessageBox, "question", return_value=answer) as confirm,
                          patch.object(QMessageBox, "warning") as warning):
                        dialog._save()
                    warning.assert_not_called()
                    confirm.assert_called_once()
                    self.assertIn(target.name, confirm.call_args.args[2])
                    self.assertTrue(picker.call_args.kwargs["options"] & QFileDialog.Option.DontConfirmOverwrite)
                    if answer == QMessageBox.StandardButton.No:
                        self.assertEqual(target.read_bytes(), b"anterior")
                self.assertEqual(import_cues(target), (cue,))
                self.assertEqual(set(root.iterdir()), {target})
            finally:
                dialog.close()
                app.processEvents()

    def test_caption_cell_edits_keep_word_times_and_confirm_loss(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from mi_video_studio.media import Media
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.dialogs import CaptionDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-caption-edit-") as folder:
            root = Path(folder)
            media = Media(root / "base.mp4", 6, 320, 180, 30, False)
            original = Cue(0.1004, 2.0006, "hola sol", (Word(0.1004, 0.75, "hola"), Word(1, 2.0006, "sol")))
            edit = Edit(media, 0, 6, style="Resaltado", cues=(original,))
            window = MainWindow()
            window.tools = None
            window.project_menu.checkpoint = root / "recovery.mvs"
            try:
                window.restore_project(Project((media,), edit))
                output = root / "resaltado.ass"

                def correct(dialog):
                    dialog.table.item(0, 2).setText("Hola\n¡Sol!")
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), "")):
                        dialog._save()
                    dialog.accept()
                    return dialog.result()

                with (patch.object(CaptionDialog, "exec", correct),
                      patch("mi_video_studio.ui.main_window.subtitles_from_audio",
                            side_effect=AssertionError("Una corrección no debe invocar Whisper")),
                      patch.object(QMessageBox, "question", side_effect=AssertionError("No se pierden tiempos"))):
                    window.edit_captions()
                saved = output.read_text(encoding="utf-8")
                self.assertIn(r"{\c&H87B4FF&}Hola", saved)
                self.assertIn(r"{\c&H87B4FF&}¡Sol!", saved)
                revised = window.cues[0]
                self.assertEqual(revised.text, "Hola\n¡Sol!")
                self.assertEqual(revised.words, (Word(0.1004, 0.75, "Hola"), Word(1, 2.0006, "¡Sol!")))
                window.project_menu.undo()
                self.assertEqual(window.cues, (original,))
                window.project_menu.redo()
                self.assertEqual(window.cues, (revised,))

                dialog = CaptionDialog(window, (original,), edit)
                try:
                    dialog.table.item(0, 0).setText("00:00:00.000")
                    dialog.table.item(0, 1).setText("00:00:01.901")
                    self.assertAlmostEqual(dialog._row_cue(0).words[0].start, 0.0004)
                    dialog.table.item(0, 0).setText("00:00:01.100")
                    dialog.table.item(0, 1).setText("00:00:03.001")
                    shifted = dialog._row_cue(0)
                    self.assertAlmostEqual(shifted.words[0].start, 1.1004)
                    self.assertAlmostEqual(shifted.words[1].end, 3.0006)
                    dialog.table.item(0, 2).setText("sol hola")
                    refused = root / "cancelado.ass"
                    with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as confirm,
                          patch.object(QFileDialog, "getSaveFileName", return_value=(str(refused), ""))):
                        dialog._save()
                        self.assertFalse(refused.exists())
                        dialog.accept()
                    self.assertEqual(confirm.call_count, 2)
                    self.assertIn("Fila 1", confirm.call_args.args[2])
                    self.assertEqual(dialog.cues, (original,))
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                        dialog.accept()
                    self.assertEqual(dialog.cues[0].text, "sol hola")
                    self.assertFalse(dialog.cues[0].words)
                finally:
                    dialog.close()
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                app.processEvents()

    def test_caption_search_and_replace_keeps_timed_words_for_spelling_changes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.dialogs import CaptionDialog

        app = QApplication.instance() or QApplication([])
        media = Media(Path("sin-abrir.mp4"), 6, 320, 180, 30, False)
        edit = Edit(media, 0, 6, edge=0)
        timed = Cue(0, 2, "Hola, vecino.", (Word(0.1, 0.6, "Hola,"), Word(0.8, 1.3, "vecino.")))
        original = (timed, Cue(2, 3, "vecinos"), Cue(3, 4, "Vecino"))
        dialog = CaptionDialog(None, original, edit)
        dialog.show()
        try:
            dialog.search_toggle.click()
            dialog.find_text.setText("vecino")
            dialog.replacement_text.setText("vecina")
            QTest.keyClick(dialog.find_text, Qt.Key.Key_Return)
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.table.currentRow(), 0)
            dialog.replace_row.click()
            self.assertEqual(dialog.table.item(0, 2).text(), "Hola, vecina.")
            self.assertEqual(dialog.table.item(2, 2).text(), "Vecino")
            dialog.replace_all.click()
            self.assertEqual(dialog.table.item(1, 2).text(), "vecinos")
            self.assertEqual(dialog.table.item(2, 2).text(), "vecina")
            self.assertEqual(dialog.cues, original)
            dialog.accept()
            self.assertEqual(dialog.cues[0].words[1], Word(0.8, 1.3, "vecina."))
        finally:
            dialog.close()
            app.processEvents()

        dialog = CaptionDialog(None, original, edit)
        dialog.find_text.setText("vecino")
        dialog.replacement_text.setText("mi vecino")
        dialog.replace_all.click()
        self.assertIn("tiempos por palabra", dialog.search_status.text())
        dialog.find_text.setText("vecinos")
        dialog.replacement_text.clear()
        dialog.replace_all.click()
        self.assertIn("habrían quedado vacías", dialog.search_status.text())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as confirm:
            dialog.accept()
        confirm.assert_called_once()
        self.assertEqual(dialog.cues[0].text, "Hola, mi vecino.")
        self.assertFalse(dialog.cues[0].words)
        self.assertEqual(dialog.cues[1], original[1])

    def test_export_summary_and_saved_green_screen_meme(self):
        import json

        from PySide6.QtCore import QSettings, Qt, QTimer
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QMenu, QPushButton

        from mi_video_studio.audio_tracks import AudioClip
        from mi_video_studio.library import list_entries, save_asset
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-meme-verde-") as directory:
            root = Path(directory).resolve()
            blue, green = root / "fondo.mp4", root / "meme.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=3",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:v", "libx264", "-c:a", "aac", blue])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "color=lime:s=160x90:r=30:d=3,drawbox=60:30:40:30:red:fill", "-c:v", "libx264", green])
            base, meme = tools.probe(blue), tools.probe(green)
            original = green.read_bytes()
            edit = Edit(base, 0, 2, edge=0, sound=AudioClip(base, 0, 1, name="Voz"),
                        extra_audio=(AudioClip(base, 0, 1, name="Música", muted=True),
                                     AudioClip(base, 2.4, 0.5, name="Más tarde")),
                        cues=(Cue(0.1, 1.2, "Hola"), Cue(2.4, 2.8, "Fuera")))
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()

            def until(done):
                deadline = time.monotonic() + 20
                while not done() and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertTrue(done())

            library = root / "biblioteca"
            try:
                window.restore_project(Project((base, meme), edit))
                window.inspector.export_encoder.setCurrentText("CPU")
                window.library.setCurrentRow(1)
                with patch("mi_video_studio.library.library_root", return_value=library):
                    def save_dialog():
                        def fill_metadata():
                            metadata = app.activeModalWidget()
                            metadata.name.setText("Meme verde")
                            metadata.chroma.setChecked(True)
                            metadata.accept()

                        dialog = app.activeModalWidget()
                        QTimer.singleShot(0, fill_metadata)
                        next(button for button in dialog.findChildren(QPushButton)
                             if button.text().startswith("Guardar medio seleccionado")).click()

                    drive_library(window, save_dialog,
                                  lambda: until(lambda: window.jobs.cancel is None and len(list_entries()) == 1))
                    self.assertTrue(list_entries()[0].chroma)

                    legacy = save_asset(meme, "Normal", "", "", Event(), lambda _: None)
                    record = library / f"{legacy.identifier}.json"
                    fields = json.loads(record.read_text(encoding="utf-8"))
                    del fields["chroma"]
                    record.write_text(json.dumps(fields), encoding="utf-8")
                    self.assertEqual({entry.name: entry.chroma for entry in list_entries()},
                                     {"Meme verde": True, "Normal": False})

                    def add_meme(name, option=None):
                        def choose_dialog():
                            dialog = app.activeModalWidget()
                            dialog.search.setText(name)
                            if option is None:
                                dialog.use.click()
                                return

                            def choose_menu():
                                menu = app.activePopupWidget()
                                if isinstance(menu, QMenu):
                                    action = next((act for act in menu.actions() if act.text() == option), None)
                                    if action:
                                        menu.setActiveAction(action)
                                        QTest.keyClick(menu, Qt.Key.Key_Return)
                                        return
                                    menu.close()
                                dialog.reject()

                            point = dialog.items.visualItemRect(dialog.items.item(0)).center()
                            QTimer.singleShot(0, choose_menu)
                            dialog.items.customContextMenuRequested.emit(point)

                        count = len(window.inspector.layers)
                        drive_library(window, choose_dialog, lambda: until(
                            lambda: window.jobs.cancel is None and len(window.inspector.layers) == count + 1))

                    add_meme("Meme verde")
                    layer = window.snapshot_edit().overlays[0]
                    self.assertTrue(layer.chroma)
                    self.assertEqual(layer.media.path.read_bytes(), original)
                    window.inspector.scale.setValue(100)
                    self.assertFalse(window.preview.edition)
                    self.assertEqual(window.preview.mode.text(), "Preparando edición")
                    with patch("mi_video_studio.ui.main_window.QFileDialog.getSaveFileName") as picker:
                        QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
                        window.export_button.click()
                        picker.assert_not_called()

                    labels, audio, destination, visible_tracks = [], [], [], []

                    def review_export():
                        dialog = app.activeModalWidget()
                        if dialog.jobs.cancel is not None:
                            QTimer.singleShot(20, review_export)
                            return
                        labels.extend(label.text() for label in dialog.findChildren(QLabel))
                        tracks = dialog.findChild(QListWidget)
                        if tracks is not None:
                            audio.extend(tracks.item(row).text() for row in range(tracks.count()))
                            visible_tracks.append(tracks.visualItemRect(tracks.item(1)).bottom() < tracks.viewport().height())
                        destination.append(dialog.confirm.isEnabled())
                        next(button for button in dialog.findChildren(QPushButton) if button.text() == "Elegir archivo…").click()
                        destination.extend((dialog.confirm.isEnabled(), dialog.filename.text(), dialog.folder.text()))
                        dialog.confirm.click()

                    output = root / "exportado.mp4"
                    with patch("mi_video_studio.ui.main_window.QFileDialog.getSaveFileName", return_value=(str(output), "")):
                        QTimer.singleShot(0, review_export)
                        window.export_button.click()
                        until(lambda: window.jobs.cancel is None and output.is_file())
                    self.assertIn("Se exportará la edición actual", labels)
                    self.assertIn("160 × 90 · 30 FPS", labels)
                    self.assertIn("00:00:02.000", labels)
                    self.assertIn("1 en el MP4", labels)
                    self.assertEqual(audio, ["Video principal", "Voz · 100 %"])
                    self.assertEqual(visible_tracks, [True])
                    self.assertEqual(destination, [False, True, output.name, str(output.parent)])
                    self.assertIsNone(window.proxy)
                    image = root / "fotograma.png"
                    capture([tools.ffmpeg, "-v", "error", "-ss", "0.4", "-i", output,
                             "-frames:v", "1", "-threads", "1", image])
                    frame = QImage(str(image))
                    self.assertGreater(frame.pixelColor(10, 10).blue(), 190)
                    self.assertGreater(frame.pixelColor(80, 40).red(), 190)

                    add_meme("Meme verde", "Añadir conservando el fondo")
                    self.assertFalse(window.snapshot_edit().overlays[-1].chroma)
                    add_meme("Normal", "Añadir quitando el verde")
                    self.assertTrue(window.snapshot_edit().overlays[-1].chroma)
                    self.assertEqual({entry.name: entry.chroma for entry in list_entries()},
                                     {"Meme verde": True, "Normal": False})
                    self.assertEqual(green.read_bytes(), original)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                until(lambda: not window.isVisible())

    def test_timeline_drag_moves_group_without_changing_gaps_and_reorders_video(self):
        from PySide6.QtCore import QPoint, QSettings, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.audio_tracks import AudioClip, AudioPart
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, Overlay, export_mp4
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-mover-grupo-") as folder:
            root = Path(folder).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=6",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-c:v", "libx264", "-c:a", "aac", source])
            media = tools.probe(source)
            sound = AudioClip(media, 1, 0.5, name="Voz", following_clips=(AudioPart(media, 2.25, 0.3),
                                                                         AudioPart(media, 3, 0.5)))
            locked = AudioClip(media, 0, 1, name="Música", locked=True)
            cue = Cue(1.1, 1.6, "Hola", (Word(1.2, 1.5, "Hola"),))
            edit = Edit(media, 0, 2, edge=0, following_clips=(VideoClip(media, 2, 4), VideoClip(media, 4, 6)),
                        sound=sound, extra_audio=(locked,), cues=(cue,), titles=(Title("Título", 1, 1.5),),
                        overlay=Overlay(media, 1.25, 0.4))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            try:
                window.restore_project(Project((media,), edit))
                window.snap_button.click()
                app.processEvents()
                timeline = window.timeline
                left, ctrl = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier

                def point(selection):
                    for row, (kind, lane, *_) in enumerate(timeline._rows()):
                        for block in timeline.blocks.get((kind, lane), ()):
                            if block.selection == selection:
                                return QPoint(round(timeline._x((block.start + block.end) / 2)),
                                              timeline.ruler_height + row * timeline.row_height + 10)
                    self.fail(f"No se encontró {selection}")

                def drag(start, end, *, cancel=False):
                    QTest.mousePress(timeline, left, pos=start)
                    QTest.mouseMove(timeline, end)
                    if cancel:
                        QTest.keyClick(timeline, Qt.Key.Key_Escape)
                    QTest.mouseRelease(timeline, left, pos=end)

                QTest.mouseClick(timeline, left, pos=point(("audio", 0)))
                extra = (("audio", 2), ("overlay", 0), ("subtitle", 0), ("title", 0))
                for block in extra:
                    QTest.mouseClick(timeline, left, ctrl, point(block))
                start = point(("audio", 0))
                dest = start + QPoint(round(timeline.pixels_per_second * 1.65), 0)
                QTest.mouseClick(timeline, left, ctrl, point(("audio", 3)))
                drag(start, dest)
                self.assertIn("Desbloquea", window.statusBar().currentMessage())
                self.assertEqual(window.snapshot_edit(), edit)
                QTest.mouseClick(timeline, left, ctrl, point(("audio", 3)))

                drag(start, start + QPoint(round(timeline.pixels_per_second * 0.9), 0))
                self.assertIn("destino", window.statusBar().currentMessage())
                self.assertEqual(window.snapshot_edit(), edit)
                drag(start, dest, cancel=True)
                self.assertEqual(window.snapshot_edit(), edit)
                drag(start, dest)
                moved = window.snapshot_edit()
                delta = moved.sound.start - sound.start
                self.assertAlmostEqual(delta, 1.65, delta=0.05)
                self.assertAlmostEqual(moved.sound.clips[2].start, 3 + delta)
                self.assertEqual(moved.sound.clips[1], sound.clips[1])
                self.assertAlmostEqual(moved.overlay.start, 1.25 + delta)
                self.assertAlmostEqual(moved.cues[0].words[0].start, 1.2 + delta)
                self.assertAlmostEqual(moved.titles[0].end, 1.5 + delta)
                self.assertEqual(timeline.group_selection, {("audio", 0), *extra})
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), edit)
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit(), moved)

                QTest.mouseClick(timeline, left, pos=point(("video", 0)))
                QTest.mouseClick(timeline, left, ctrl, point(("video", 1)))
                start = point(("video", 1))
                drag(start, QPoint(round(timeline._x(6)) - 1, start.y()))
                reordered = window.snapshot_edit()
                self.assertEqual(reordered.clips, (edit.clips[2], *edit.clips[:2]))
                self.assertEqual(timeline.group_selection, {("video", 1), ("video", 2)})
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), moved)
                target = root / "salida.mp4"
                from mi_video_studio.projects import save_project, load_project
                QTest.mouseClick(timeline, left, pos=point(("audio", 0)))
                for block in extra:
                    QTest.mouseClick(timeline, left, ctrl, point(block))
                QTest.keyClick(timeline, Qt.Key.Key_G, ctrl)
                grouped = window.project_snapshot()
                self.assertEqual(timeline.groups, {1: {("audio", 0), *extra}})
                save_project(root / "grupos.mvs", grouped)
                window.restore_project(load_project(root / "grupos.mvs", tools, Event(), lambda _: None))
                self.assertEqual(window.project_snapshot(), grouped)
                start = point(("title", 0))
                drag(start, start + QPoint(round(timeline.pixels_per_second * 0.5), 0))
                after = window.snapshot_edit()
                self.assertAlmostEqual(after.sound.start, moved.sound.start + 0.5, delta=0.05)
                self.assertAlmostEqual(after.cues[0].start, moved.cues[0].start + 0.5, delta=0.05)
                self.assertEqual(timeline.group_selection, {("audio", 0), *extra})
                QTest.keyClick(timeline, Qt.Key.Key_G, ctrl | Qt.KeyboardModifier.ShiftModifier)
                self.assertFalse(timeline.groups)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), after)
                window.project_menu.redo()
                self.assertFalse(timeline.groups)
                export_mp4(tools, after, target, Event(), lambda *_: None)
                self.assertTrue(tools.probe(target).has_audio)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                limit = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < limit:
                    QTest.qWait(20)
                self.assertFalse(window.isVisible())

    def test_timeline_group_removal_is_atomic_and_undoable(self):
        from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMenu

        from mi_video_studio.audio_tracks import AudioClip, AudioPart
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, export_mp4
        from mi_video_studio.sequence import VideoClip
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-seleccion-multiple-") as folder:
            root = Path(folder).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=4",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:v", "libx264", "-c:a", "aac", source])
            media = tools.probe(source)
            sound = AudioClip(media, 0, 1, name="Voz", following_clips=(AudioPart(media, 2, 1),))
            locked = AudioClip(media, 0, 1, name="Música", volume=25, muted=True, locked=True)
            edit = Edit(media, 0, 2, edge=0, following_clips=(VideoClip(media, 2, 4),),
                        sound=sound, extra_audio=(locked,), titles=(Title("Quitar", 0, 1), Title("Conservar", 1, 2)))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            try:
                window.restore_project(Project((media,), edit))
                app.processEvents()
                timeline = window.timeline
                ctrl = Qt.KeyboardModifier.ControlModifier
                self.assertIn("Música · 25 % · Silenciada · Bloqueada", timeline.audio_buttons[1][0].toolTip())

                def point(selection):
                    for row, (kind, lane, *_) in enumerate(timeline._rows()):
                        for block in timeline.blocks.get((kind, lane), ()):
                            if block.selection == selection:
                                return QPoint(round(timeline._x((block.start + block.end) / 2)),
                                              timeline.ruler_height + row * timeline.row_height + 10)
                    self.fail(f"No se encontró {selection}")

                def click(selection, modifier=Qt.KeyboardModifier.NoModifier):
                    QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, modifier, point(selection))

                click(("video", 0))
                click(("video", 1), ctrl)
                self.assertFalse(window.remove_button.isEnabled())
                QTest.keyClick(timeline, Qt.Key.Key_Delete)
                self.assertEqual(window.snapshot_edit(), edit)
                self.assertIn("al menos un clip", window.statusBar().currentMessage())
                QTest.keyClick(timeline, Qt.Key.Key_Escape)
                self.assertFalse(timeline.group_selection)

                click(("title", 0))
                click(("audio", 2), ctrl)
                self.assertIn("2 bloques seleccionados", window.selection_status.text())
                self.assertIn("Desbloquea «Música»", window.selection_status.text())
                QTest.keyClick(timeline, Qt.Key.Key_Delete)
                self.assertEqual(window.snapshot_edit(), edit)
                self.assertIn("Desbloquea", window.statusBar().currentMessage())
                click(("audio", 2), ctrl)
                click(("audio", 0), ctrl)
                click(("video", 1), ctrl)
                self.assertEqual(timeline.group_selection, {("video", 1), ("audio", 0), ("title", 0)})
                self.assertIn("3 bloques seleccionados", window.selection_status.text())
                self.assertFalse(window.split_button.isEnabled())

                labels = []

                def choose():
                    menu = app.activePopupWidget()
                    if isinstance(menu, QMenu):
                        labels.extend(action.text() for action in menu.actions() if action.isEnabled())
                        menu.setActiveAction(menu.actions()[0])
                        QTest.keyClick(menu, Qt.Key.Key_Return)

                pos = point(("audio", 0))
                QTimer.singleShot(0, choose)
                app.sendEvent(timeline, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, timeline.mapToGlobal(pos)))
                self.assertEqual(labels, ["Quitar 3 bloques"])
                trimmed = window.snapshot_edit()
                self.assertEqual(trimmed.clips, edit.clips[:1])
                self.assertEqual(trimmed.titles, edit.titles[1:])
                self.assertEqual(trimmed.audio_tracks, (sound.with_clips(sound.clips[1:]), locked))
                self.assertFalse(timeline.group_selection)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit(), edit)
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit(), trimmed)
                target = root / "salida.mp4"
                export_mp4(tools, trimmed, target, Event(), lambda *_: None)
                output = tools.probe(target)
                self.assertAlmostEqual(output.duration, 2, delta=0.05)
                self.assertTrue(output.has_audio)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                limit = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < limit:
                    QTest.qWait(20)

    def test_imported_media_goes_to_compatible_tracks_from_menu_and_drag(self):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, Qt, QTimer
        from PySide6.QtGui import QContextMenuEvent, QDragMoveEvent, QDropEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMenu

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.media_list import MEDIA_DRAG

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-enviar-medios-") as folder:
            root = Path(folder).resolve()
            base, clip, image, audio = (root / name for name in ("base.mp4", "clip.mp4", "logo.png", "voz.mp3"))
            for path, color, duration in ((base, "blue", 4), (clip, "green", 1)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d={duration}",
                         "-c:v", "libx264", path])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=48x48",
                     "-frames:v", "1", "-threads", "1", image])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", audio])
            media = tuple(tools.probe(path) for path in (base, clip, image, audio))
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            try:
                window.restore_project(Project(media, Edit(media[0], 0, 4, edge=0)))
                app.processEvents()
                library, timeline = window.library, window.timeline
                timeline.set_position(1.0)
                library.setCurrentRow(0)
                library.scrollToItem(library.item(3))
                point = library.visualItemRect(library.item(3)).center()
                labels = []

                def choose():
                    menu = app.activePopupWidget()
                    if isinstance(menu, QMenu):
                        labels.extend(action.text() for action in menu.actions()
                                      if action.isEnabled() and not action.isSeparator())
                        if menu.actions():
                            menu.setActiveAction(menu.actions()[0])
                            QTest.keyClick(menu, Qt.Key.Key_Return)
                        menu.close()

                QTimer.singleShot(0, choose)
                QApplication.sendEvent(library.viewport(), QContextMenuEvent(
                    QContextMenuEvent.Reason.Mouse, point, library.viewport().mapToGlobal(point)))
                self.assertEqual(labels, ["Añadir a la pista de audio", "Quitar del proyecto"])
                self.assertEqual(window.snapshot_edit().sound.media, media[3])
                self.assertEqual(window.snapshot_edit().sound.start, 1)
                in_use = []

                def examine_used_menu():
                    menu = app.activePopupWidget()
                    if isinstance(menu, QMenu):
                        in_use.extend((action.text(), action.isEnabled()) for action in menu.actions())
                        menu.close()

                QTimer.singleShot(0, examine_used_menu)
                point = library.visualItemRect(library.item(3)).center()
                window.media_menu(point)
                self.assertIn(("Quitar del proyecto…", True), in_use)
                self.assertTrue(any(label.startswith("En uso ·") for label, _ in in_use))

                class DragMove(QDragMoveEvent):
                    def source(self):
                        return library

                class Drop(QDropEvent):
                    def source(self):
                        return library

                def drag(row, track, seconds, *, lane=0, accepted=True):
                    library.setCurrentRow(row)
                    index = next(index for index, (kind, number, *_) in enumerate(timeline._rows())
                                 if (kind, number) == (track, lane))
                    point = QPoint(round(timeline._x(seconds)), timeline.ruler_height + index * timeline.row_height + 8)
                    args = (Qt.DropAction.CopyAction, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
                    guides = []

                    def drop(*_):
                        self.assertEqual(library.dragged_media, media[row])
                        mime = QMimeData()
                        mime.setData(MEDIA_DRAG, b"media")
                        move = DragMove(point, args[0], mime, *args[1:])
                        timeline.dragMoveEvent(move)
                        guides.append(timeline.media_placement)
                        event = Drop(QPointF(point), args[0], mime, *args[1:])
                        timeline.dropEvent(event)
                        self.assertEqual(event.isAccepted(), accepted)
                        return Qt.DropAction.CopyAction if accepted else Qt.DropAction.IgnoreAction

                    with patch("mi_video_studio.ui.media_list.QDrag.exec", side_effect=drop):
                        library.startDrag(Qt.DropAction.CopyAction)
                    self.assertEqual(bool(guides[0]), accepted)
                    self.assertIsNone(timeline.media_placement)
                    self.assertIsNone(library.dragged_media)

                drag(3, "overlay", 2, accepted=False)
                self.assertEqual(window.snapshot_edit().overlays, ())
                drag(3, "audio", 2.2)
                voice = window.snapshot_edit().audio_tracks[0]
                self.assertEqual(len(window.snapshot_edit().audio_tracks), 1)
                self.assertEqual(len(voice.clips), 2)
                self.assertGreaterEqual(voice.clips[1].start, voice.clips[0].end)
                self.assertAlmostEqual(voice.clips[1].start, voice.clips[0].end, delta=0.03)
                window.move_track("audio", 1, 1.4)
                self.assertEqual(window.snapshot_edit().audio_tracks[0], voice)
                drag(3, "audio", 2.2, lane=1)
                mix = window.snapshot_edit().audio_tracks
                self.assertEqual(len(mix), 2)
                self.assertEqual(mix[0].start, 1)
                self.assertAlmostEqual(mix[1].start, 2.2, delta=0.03)
                window.audio_control(1, "lock")
                window.move_track("audio", 2, 0.4)
                self.assertEqual(window.snapshot_edit().audio_tracks[1].start, mix[1].start)
                window.audio_control(1, "mute")
                self.assertTrue(window.snapshot_edit().audio_tracks[1].muted)
                self.assertFalse(window.snapshot_edit().audio_tracks[0].muted)
                drag(2, "overlay", 1.35)
                self.assertEqual(window.snapshot_edit().overlays[0].media, media[2])
                self.assertAlmostEqual(window.snapshot_edit().overlays[0].start, 1.35, delta=0.03)
                drag(2, "video", 0.3)
                self.assertEqual(window.snapshot_edit().base, media[2])
                self.assertEqual(window.snapshot_edit().clips[0].duration, 5)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().base, media[0])
                window.media_search.setText(clip.name)
                self.assertTrue(library.item(0).isHidden())
                drag(1, "video", 0.3)
                self.assertEqual([item.media for item in window.snapshot_edit().clips], [media[1], media[0]])
                drag(1, "video", 1.05)
                self.assertEqual([item.media for item in window.snapshot_edit().clips], [media[1], media[1], media[0]])
                self.assertEqual(library.count(), len(media))
                window.project_menu.undo()
                window.project_menu.undo()
                self.assertEqual([item.media for item in window.snapshot_edit().clips], [media[0]])
                self.assertEqual(window.snapshot_edit().overlays[0].media, media[2])

                target = root / "con-pistas.mp4"
                summary = Mock(target=target, exec=Mock(return_value=True))
                with patch("mi_video_studio.ui.main_window.ExportSummaryDialog", return_value=summary), \
                        patch("mi_video_studio.ui.main_window.QMessageBox.warning") as warning:
                    window.export_button.click()
                    deadline = time.monotonic() + 20
                    while window.jobs.cancel is not None and time.monotonic() < deadline:
                        QTest.qWait(20)
                    warning.assert_not_called()
                self.assertTrue(tools.probe(target).has_audio)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_context_menu_removes_the_clicked_title_and_can_fill_the_export(self):
        from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
        from PySide6.QtGui import QContextMenuEvent, QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMenu

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.title_dialog import TitleDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-menu-pistas-") as folder:
            root = Path(folder).resolve()
            source, target = root / "base.mp4", root / "editado.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=6",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            original = Title("FIJO", 1, 2)
            other = Title("OTRO", 3, 4)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            try:
                window.restore_project(Project((media,), Edit(media, 0, 6, edge=0, titles=(original, other))))
                app.processEvents()
                timeline = window.timeline

                def point(seconds):
                    return QPoint(round(timeline._x(seconds)), timeline.track_height - timeline.row_height // 2)

                def context_action(seconds, label):
                    labels = []

                    def choose():
                        menu = app.activePopupWidget()
                        if isinstance(menu, QMenu):
                            labels.extend(action.text() for action in menu.actions() if action.isEnabled())
                            action = next((action for action in menu.actions() if action.text() == label), None)
                            if action and action.isEnabled():
                                menu.setActiveAction(action)
                                QTest.keyClick(menu, Qt.Key.Key_Return)
                            menu.close()

                    pos = point(seconds)
                    QTimer.singleShot(0, choose)
                    QApplication.sendEvent(timeline, QContextMenuEvent(
                        QContextMenuEvent.Reason.Mouse, pos, timeline.mapToGlobal(pos)))
                    self.assertIn(label, labels)

                window.select_track("title", 0)
                QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, point(3.5))
                context_action(3.5, "Agrupar\tCtrl+G")
                self.assertEqual(timeline.groups, {1: {("title", 0), ("title", 1)}})
                QTest.keyClick(timeline, Qt.Key.Key_Escape)
                context_action(1.5, "Desagrupar\tCtrl+Mayús+G")
                self.assertFalse(timeline.groups)
                context_action(3.5, "Quitar texto")
                self.assertEqual(window.snapshot_edit().titles, (original,))
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().titles, (original, other))
                window.select_track("title", 1)
                QTest.keyClick(timeline, Qt.Key.Key_Delete)
                self.assertEqual(window.snapshot_edit().titles, (original,))

                left = Qt.MouseButton.LeftButton
                start, end = point(2) - QPoint(3, 0), point(2.8)
                QTest.mousePress(timeline, left, pos=start)
                QTest.mouseMove(timeline, end)
                QTest.mouseRelease(timeline, left, pos=end)
                self.assertAlmostEqual(window.snapshot_edit().titles[0].end, 2.8, delta=0.07)
                start, end = point(1) + QPoint(3, 0), point(0.55)
                QTest.mousePress(timeline, left, pos=start)
                QTest.mouseMove(timeline, end)
                QTest.mouseRelease(timeline, left, pos=end)
                resized = window.snapshot_edit().titles[0]
                self.assertAlmostEqual(resized.end, 2.8, delta=0.07)
                self.assertAlmostEqual(resized.start, 0.55, delta=0.07)

                self.assertFalse(window.preview.title_whole.isHidden())
                window.preview.title_whole.click()
                expanded = window.snapshot_edit().titles[0]
                self.assertEqual((expanded.start, expanded.end), (0, 6))
                self.assertFalse(window.preview.title_whole.isEnabled())
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().titles, (resized,))
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit().titles, (expanded,))

                dialog = TitleDialog(window, (original, other), 6, 0, selected=1)
                self.assertEqual(dialog.table.currentRow(), 1)
                dialog.full_duration.click()
                dialog.accept()
                self.assertEqual(dialog.titles[0], original)
                self.assertEqual((dialog.titles[1].start, dialog.titles[1].end), (0, 6))

                summary = Mock(target=target, exec=Mock(return_value=True))
                with patch("mi_video_studio.ui.main_window.ExportSummaryDialog", return_value=summary), \
                        patch("mi_video_studio.ui.main_window.QMessageBox.warning") as warning:
                    window.export_button.click()
                    deadline = time.monotonic() + 20
                    while window.jobs.cancel is not None and time.monotonic() < deadline:
                        QTest.qWait(20)
                    warning.assert_not_called()
                self.assertAlmostEqual(tools.probe(target).duration, 6, delta=0.05)
                for timestamp in ("0.1", "5.9"):
                    thumbnail = root / f"texto-{timestamp}.png"
                    capture([tools.ffmpeg, "-v", "error", "-ss", timestamp, "-i", target, "-frames:v", "1",
                             "-threads", "1", thumbnail])
                    image = QImage(str(thumbnail))
                    self.assertTrue(any(image.pixelColor(x, y).lightness() > 160
                                        for y in range(image.height()) for x in range(image.width())))
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_workspace_keeps_monitor_transport_and_first_track_in_view(self):
        from PySide6.QtCore import QPoint, QSize, QSettings, Qt
        from PySide6.QtTest import QSignalSpy, QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, Overlay
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-espacio-") as directory:
            root = Path(directory).resolve()
            source = root / ("Video de prueba con nombre largo " * 2 + ".mp4")
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            layer = Overlay(media, 0, 1)
            project = Project((media,), Edit(media, 0, 1, edge=0, overlay=layer, extra_overlays=(layer,) * 7))
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            try:
                window.restore_project(project)
                viewport = window.workspace_scroll.viewport()
                timeline = window.timeline
                for size in (QSize(1200, 735), QSize(1093, 614), QSize(960, 540)):
                    with self.subTest(size=size):
                        window.resize(size)
                        app.processEvents()
                        self.assertEqual(window.workspace_scroll.verticalScrollBar().maximum(), 0)
                        for widget in (window.preview.stack, window.preview.play, window.preview.edited,
                                       window.preview.time, window.export_button, window.timeline_play):
                            self.assertTrue(widget.isVisible())
                            self.assertTrue(viewport.rect().contains(widget.mapTo(viewport, widget.rect().bottomRight())))
                        point = QPoint(timeline.label_width + 8, timeline.ruler_height + timeline.row_height // 2)
                        self.assertTrue(viewport.rect().contains(timeline.mapTo(viewport, point)))
                        tracks_view = window.timeline_scroll.viewport()
                        self.assertTrue(tracks_view.rect().contains(timeline.mapTo(tracks_view, point)))
                        QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, pos=point)
                        self.assertEqual(timeline.active_selection, ("video", 0))
                        self.assertGreater(window.timeline_scroll.verticalScrollBar().maximum(), 0)
                        if size.width() == 1093:
                            with patch.object(window, "show_original") as playback:
                                QTest.mouseClick(window.preview.play, Qt.MouseButton.LeftButton)
                                playback.assert_called_once()
                window.resize(875, 360)
                app.processEvents()
                transport = window.preview.transport_row
                self.assertTrue(transport.compact)
                transport._sync_actions()
                jump, action = next(entry for entry in transport.entries if entry[0] is window.preview.transport[0])
                clicks = QSignalSpy(jump.clicked)
                self.assertTrue(action.isVisible() and action.isEnabled())
                action.trigger()
                self.assertEqual(clicks.count(), 1)
                self.assertTrue(window.preview.time.isVisible())
                self.assertTrue(window.header_row.more.isVisible())
                window.resize(1093, 614)
                app.processEvents()
                splitter = window.workspace_split
                splitter.moveSplitter(splitter.sizes()[0] - 40, 1)
                saved = splitter.sizes()
                self.assertEqual(window.settings.value("workspace/timeline_sizes"), saved)
                reset = next(action for action in window.header_row.menu.actions() if action.text() == "Restablecer paneles")
                reset.trigger()
                self.assertFalse(window.settings.contains("workspace/timeline_sizes"))
                self.assertNotEqual(splitter.sizes(), saved)
                window.settings.setValue("workspace/timeline_sizes", saved)
                window._restore_panels()
                self.assertEqual(splitter.sizes(), saved)
                self.assertEqual(window.project_snapshot(), project)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_scroll_to_inspector_controls_and_timeline_in_a_short_window(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton

        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit, Overlay
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-ventana-baja-") as folder:
            root = Path(folder).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-f", "lavfi", "-i", "anullsrc", "-shortest", "-c:v", "libx264", "-c:a", "aac", source])
            media = tools.probe(source)
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.resize(875, 360)
            window.show()
            try:
                window.restore_project(Project((media,), Edit(
                    media, 0, 1, edge=0, overlay=Overlay(media, 0, 1), sound=AudioClip(media, 0, 1))))
                app.processEvents()
                inspector = window.inspector
                fields = (inspector.start, inspector.layer_start, inspector.fade_out)
                for index, field in enumerate(fields):
                    with self.subTest(panel=inspector.tabText(index)):
                        inspector.setCurrentIndex(index)
                        app.processEvents()
                        scroll = inspector.currentWidget()
                        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
                        self.assertGreaterEqual(field.height(), field.sizeHint().height())
                        bottom = scroll.widget().findChildren(QPushButton)[-1]
                        scroll.ensureWidgetVisible(bottom)
                        self.assertTrue(scroll.viewport().rect().contains(bottom.mapTo(
                            scroll.viewport(), bottom.rect().bottomRight())))

                inspector.setCurrentIndex(1)
                inspector.chroma.click()
                app.processEvents()
                scroll = inspector.currentWidget()
                self.assertGreaterEqual(inspector.layer_start.height(), inspector.layer_start.sizeHint().height())
                center = inspector.chroma_blend.mapTo(scroll.widget(), inspector.chroma_blend.rect().center())
                scroll.verticalScrollBar().setValue(center.y() - scroll.viewport().height() // 2)
                app.processEvents()
                field_edge = inspector.chroma_blend.mapTo(scroll.viewport(), inspector.chroma_blend.rect().bottomRight())
                self.assertTrue(scroll.viewport().rect().contains(field_edge), (field_edge, scroll.viewport().rect()))

                workspace = window.workspace_scroll
                self.assertGreater(workspace.verticalScrollBar().maximum(), 0)
                workspace.ensureWidgetVisible(window.snap_button)
                self.assertTrue(workspace.viewport().rect().contains(window.snap_button.mapTo(
                    workspace.viewport(), window.snap_button.rect().bottomRight())))
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertFalse(window.isVisible())
                app.processEvents()

    def test_drag_captions_on_video_and_export_the_new_position(self):
        from dataclasses import replace
        from PySide6.QtCore import QPoint, QSettings, Qt
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.subtitles import CaptionStyle, Cue
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-arrastre-subtitulos-") as folder:
            root = Path(folder).resolve()
            source, target = root / "base.mp4", root / "editado.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=2",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            cues = (Cue(0.4, 1.2, "SUBTITULO"), Cue(1.4, 1.9, "SEGUNDO"))
            title = Title("FIJO", 0, 2, y=14, color="#00FF00")
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            style = replace(CaptionStyle.from_base("Clásico"), text_opacity=35)
            window.restore_project(Project((media,), Edit(media, 0, 2, edge=0, cues=cues, titles=(title,), style=style)))
            app.processEvents()
            canvas = window.preview.canvas
            mouse = Qt.MouseButton.LeftButton

            def wait_for_caption():
                deadline = time.monotonic() + 12
                while canvas.caption_rect().isEmpty() and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertFalse(canvas.caption_rect().isEmpty(), canvas.feedback)

            def gesture(amount):
                start = canvas.caption_rect().center().toPoint()
                end = start + QPoint(14, round(canvas.canvas_rect().height() * amount))
                QTest.mousePress(canvas, mouse, pos=start)
                QTest.mouseMove(canvas, end)
                return end

            try:
                window.preview.captions.click()
                self.assertTrue(canvas.caption_mode and window.preview.canvas_mode)
                self.assertAlmostEqual(window.timeline.time, 0.4)
                self.assertEqual(window.preview.time.text(), "00:00:00.400 / 00:00:02.000")
                wait_for_caption()
                initial = canvas.caption_rect()
                request = canvas.request
                end = gesture(-0.32)
                self.assertLess(canvas.caption_rect().center().y(), initial.center().y())
                self.assertAlmostEqual(canvas.caption_rect().center().x(), initial.center().x())
                self.assertEqual(window.inspector.caption_height, 0)
                QTest.mouseRelease(canvas, mouse, pos=end)
                raised = window.inspector.caption_height
                self.assertAlmostEqual(raised, 40, delta=1)
                self.assertIs(request, canvas.request)
                self.assertEqual(window.snapshot_edit().cues, cues)
                self.assertEqual(window.snapshot_edit().titles, (title,))

                window.project_menu.undo()
                self.assertTrue(window.preview.canvas_mode)
                self.assertEqual(window.inspector.caption_height, 0)
                window.project_menu.redo()
                self.assertEqual(window.inspector.caption_height, raised)
                wait_for_caption()
                end = gesture(0.10)
                self.assertGreater(canvas.caption_rect().center().y(), initial.center().y() - 0.30 * canvas.canvas_rect().height())
                QTest.keyClick(canvas, Qt.Key.Key_Escape)
                QTest.mouseRelease(canvas, mouse, pos=end)
                self.assertEqual(window.inspector.caption_height, raised)
                end = gesture(0.10)
                QTest.mouseRelease(canvas, mouse, pos=end)
                self.assertAlmostEqual(window.inspector.caption_height, raised - 10, delta=1)
                frame = canvas.canvas_rect()
                relative_y = (canvas.caption_rect().center().y() - frame.top()) / frame.height()

                summary = Mock(target=target, exec=Mock(return_value=True))
                with patch("mi_video_studio.ui.main_window.ExportSummaryDialog", return_value=summary), \
                        patch("mi_video_studio.ui.main_window.QMessageBox.warning") as warning:
                    window.export_button.click()
                    deadline = time.monotonic() + 20
                    while window.jobs.cancel is not None and time.monotonic() < deadline:
                        QTest.qWait(20)
                    warning.assert_not_called()
                self.assertTrue(target.is_file())
                self.assertAlmostEqual(tools.probe(target).duration, 2.0, delta=0.05)
                png = root / "exportado.png"
                capture([tools.ffmpeg, "-v", "error", "-ss", "0.7", "-i", target,
                         "-frames:v", "1", "-threads", "1", png])
                image = QImage(str(png))
                text_rows = [y for y in range(image.height()) for x in range(image.width())
                             for r, g, b, _ in (image.pixelColor(x, y).getRgb(),) if r > 55 and g > 55 and b > 150]
                self.assertTrue(text_rows)
                self.assertAlmostEqual((min(text_rows) + max(text_rows)) / (2 * image.height()), relative_y, delta=0.06)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_saved_export_profile_applies_in_a_new_window_and_exports_its_format(self):
        import json
        from threading import Event

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit, H264Encoder, export_mp4
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-perfiles-") as folder:
            root = Path(folder).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            project = Project((media,), Edit(media, 0, 1, edge=0))

            def open_window():
                window = MainWindow()
                window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
                window.project_menu.checkpoint = root / "recovery.mvs"
                window.restore_project(project)
                return window

            def choose(window, text):
                profiles = window.export_profiles
                profiles._populate()
                next(action for action in profiles.entries.actions() if action.text() == text).trigger()

            first = open_window()
            try:
                choose(first, "Vertical 1080p (9:16)")
                self.assertEqual(first.snapshot_edit().dimensions(), (1080, 1920))
                first.inspector.edge.setCurrentIndex(first.inspector.edge.findData(480))
                first.inspector.fps.setCurrentIndex(first.inspector.fps.findData(25))
                first.inspector.export_encoder.setCurrentIndex(0)
                with patch("mi_video_studio.ui.export_profiles.QInputDialog.getText", return_value=("Redes", True)):
                    choose(first, "Guardar configuración actual…")
            finally:
                discard_and_close(first)

            legacy = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            stored = json.loads(legacy.value("export/profiles", "{}", str))
            stored["Antiguo"] = {"aspect": "16:9", "edge": 480, "fps": 24, "encoder": H264Encoder.QUICK_SYNC.value}
            legacy.setValue("export/profiles", json.dumps(stored))
            legacy.sync()

            second = open_window()
            try:
                choose(second, "Antiguo")
                old_edit = second.snapshot_edit()
                self.assertEqual((old_edit.aspect, old_edit.edge, old_edit.fps), ("16:9", 480, 24))
                self.assertEqual((old_edit.custom_width, old_edit.custom_height), (0, 0))
                self.assertEqual(old_edit.dimensions(), (854, 480))
                self.assertEqual(second.inspector.export_encoder.currentData(), H264Encoder.QUICK_SYNC.value)
                second.inspector.export_encoder.setCurrentIndex(1)
                choose(second, "Redes")
                edit = second.snapshot_edit()
                self.assertEqual((edit.aspect, edit.edge, edit.fps), ("9:16", 480, 25))
                self.assertEqual(second.inspector.export_encoder.currentData(), H264Encoder.CPU.value)
                target = root / "redes.mp4"
                export_mp4(tools, edit, target, Event(), lambda _: None)
                result = tools.probe(target)
                self.assertEqual((result.width, result.height, result.fps), (*edit.dimensions(), 25))
                captured = []

                class FakeBatchDialog:
                    def __init__(self, parent, tools, encoder, profiles):
                        captured.append(profiles)

                    def exec(self):
                        return 0

                    def deleteLater(self):
                        pass

                with patch("mi_video_studio.ui.batch_dialog.BatchDialog", FakeBatchDialog):
                    second.open_batch_export()
                self.assertIsNone(captured[0]["Formato del proyecto"])
                self.assertIn("Sugerencia Reels · 1080 × 1920", captured[0])
                self.assertEqual(captured[0]["Redes"].fps, 25)
                self.assertEqual(captured[0]["Antiguo"].encoder, H264Encoder.QUICK_SYNC.value)
                with patch("mi_video_studio.ui.export_profiles.QInputDialog.getItem", return_value=("Redes", True)):
                    choose(second, "Quitar perfil guardado…")
                self.assertEqual(tuple(second.export_profiles.saved_profiles()), ("Antiguo",))
            finally:
                discard_and_close(second)
                app.processEvents()

    def test_timeline_zoom_edge_trims_and_snap_export_the_committed_edit(self):
        from hashlib import sha256
        from threading import Event

        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit, Overlay, export_mp4
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-zoom-") as name:
            root = Path(name).resolve()
            source, music = root / "video.mp4", root / "musica.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=8",
                     "-c:v", "libx264", source])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=f=330:d=8", music])
            originals = {path: sha256(path.read_bytes()).digest() for path in (source, music)}
            video, audio = tools.probe(source), tools.probe(music)
            cue = Cue(1.2, 2.2, "Hola", (Word(1.2, 2.2, "Hola"),))
            edit = Edit(video, 0, 8, edge=0, overlay=Overlay(video, 0.8, 0.6),
                        sound=AudioClip(audio, 2, 2, source_start=1), cues=(cue,),
                        titles=(Title("Oferta", 4.5, 5.5),))
            window = MainWindow()
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.show()
            window.restore_project(Project((video, audio), edit))
            app.processEvents()
            timeline = window.timeline
            mouse = Qt.MouseButton.LeftButton

            def drag(kind, time, delta, edge_offset=0, modifiers=Qt.KeyboardModifier.NoModifier, during=None):
                row = next(i for i, entry in enumerate(timeline._rows()) if entry[0] == kind)
                y = timeline.ruler_height + row * timeline.row_height + timeline.row_height // 2
                x = round(timeline._x(time)) + edge_offset
                start = QPoint(x, y)
                end = QPoint(x + round(delta * timeline.pixels_per_second), y)
                QTest.mousePress(timeline, mouse, modifiers, start)
                QTest.mouseMove(timeline, end)
                if during is not None:
                    during()
                QTest.mouseRelease(timeline, mouse, modifiers, end)

            try:
                timeline.set_position(4.0)
                window.zoom_in.click()
                self.assertEqual((timeline.view_start, timeline.visible_duration), (2.0, 4.0))
                self.assertTrue(window.timeline_pan.isVisible())
                window.timeline_pan.setValue(3000)
                self.assertAlmostEqual(timeline._time(timeline._x(5)), 5)
                self.assertEqual(timeline.view_start, 3.0)
                window.zoom_fit.click()
                self.assertEqual((timeline.view_start, timeline.visible_duration), (0.0, 8.0))
                self.assertFalse(window.timeline_pan.isVisible())

                drag("video", 8, -2, edge_offset=-5)
                self.assertAlmostEqual(window.snapshot_edit().end, 6.0)
                drag("audio", 2, 1, edge_offset=4)
                trimmed = window.snapshot_edit()
                self.assertEqual((trimmed.sound.start, trimmed.sound.source_start, trimmed.sound.duration),
                                 (3.0, 2.0, 1.0))

                timeline.set_position(4.0)
                window.zoom_in.click()

                def check_guide():
                    self.assertEqual(timeline.guide, 4.0)
                    self.assertEqual(window.snapshot_edit().sound.start, 3.0)

                drag("audio", 3.5, 1.01, during=check_guide)
                self.assertEqual(window.snapshot_edit().sound.start, 4.0)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().sound, trimmed.sound)
                self.assertEqual(timeline.zoom, 2.0)
                window.project_menu.redo()
                self.assertEqual(window.snapshot_edit().sound.start, 4.0)
                window.zoom_fit.click()

                drag("overlay", 1.0, 3.11)
                self.assertAlmostEqual(window.snapshot_edit().overlays[0].start, 3.9, places=3)
                drag("subtitle", 1.6, 1.75, modifiers=Qt.KeyboardModifier.ShiftModifier)
                revised = window.snapshot_edit()
                self.assertAlmostEqual(revised.cues[0].start, 2.95, delta=0.015)
                self.assertEqual(revised.cues[0].words[0].start, revised.cues[0].start)
                self.assertEqual(revised.cues[0].words[0].end, revised.cues[0].end)
                self.assertEqual(revised.titles, edit.titles)
                self.assertIsNone(window.proxy)

                target = root / "editado.mp4"
                export_mp4(tools, revised, target, Event(), lambda _: None)
                result = tools.probe(target)
                self.assertAlmostEqual(result.duration, 6, delta=0.05)
                self.assertTrue(result.has_audio)
                for path, digest in originals.items():
                    self.assertEqual(sha256(path.read_bytes()).digest(), digest)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_startup_preparation_requires_all_components_for_full_editor_and_installs_pending_models(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio.models import HUMAN, WHISPER_BASE, Model
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.setup_dialog import SetupDialog

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        pending = {WHISPER_BASE, HUMAN}
        installed = []

        def install(model, cancel, progress):
            installed.append(model)
            pending.remove(model)
            progress(100)

        def presence(model, directory):
            if model in pending:
                return 0, 0, False, False, 0
            total = sum(file.size for file in model.files)
            return len(model.files), len(model.files), True, False, total

        try:
            with patch("mi_video_studio.ai_runtime.ai_available", return_value=True), \
                    patch.object(window, "_detect_tools", return_value=self.fake_tools()), \
                    patch("mi_video_studio.component_catalog._model_presence", side_effect=presence), \
                    patch("mi_video_studio.ui.setup_dialog.install_model", side_effect=install):
                setup = SetupDialog(window)
                setup.show()
                self.assertFalse(setup.open_editor.isEnabled())
                self.assertTrue(setup.open_basic.isEnabled())
                setup.accept()
                self.assertEqual(setup.result(), QDialog.DialogCode.Rejected)
                setup.install.click()
                deadline = time.monotonic() + 6
                while setup.jobs.cancel is not None and time.monotonic() < deadline:
                    QTest.qWait(25)
                self.assertEqual(installed, [WHISPER_BASE, HUMAN])
                self.assertTrue(setup.open_editor.isEnabled())
                setup.open_editor.click()
                self.assertEqual(setup.result(), QDialog.DialogCode.Accepted)
                self.assertFalse(setup.basic_mode)
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_startup_helper_skips_setup_when_complete_and_reports_basic_entry(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio import __main__ as entry
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.setup_dialog import REQUIRED_MODELS, SetupDialog

        def status(ready):
            return {"FFmpeg y FFprobe": ready, "Motor de IA local": ready,
                    **{model.label: ready for model in REQUIRED_MODELS}}

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        try:
            with patch("mi_video_studio.ui.setup_dialog.component_status", return_value=status(True)), \
                    patch.object(SetupDialog, "exec", side_effect=AssertionError("No debe abrir la preparación")):
                self.assertTrue(entry.startup(window))
            with patch("mi_video_studio.ui.setup_dialog.component_status", return_value=status(False)), \
                    patch.object(SetupDialog, "exec", return_value=0):
                self.assertFalse(entry.startup(window))

            def accept_basic(dialog):
                dialog.window.tools = self.fake_tools()
                dialog.basic_mode = True
                return 1

            with patch("mi_video_studio.ui.setup_dialog.component_status", return_value=status(False)), \
                    patch.object(SetupDialog, "exec", accept_basic):
                self.assertTrue(entry.startup(window))
            self.assertIn("sin funciones de IA", window.statusBar().currentMessage())
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_startup_basic_mode_opens_without_network_and_keeps_assistant_available(self):
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio.models import Model
        from mi_video_studio.ui.assistant_dialog import AssistantDialog
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.setup_dialog import SetupDialog

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        fake_tools = self.fake_tools()

        def forbidden(*_args, **_kwargs):
            raise AssertionError("El modo básico no debe descargar componentes")

        try:
            with patch("mi_video_studio.ai_runtime.ai_available", return_value=False), \
                    patch("mi_video_studio.ui.setup_dialog.install_ai", side_effect=forbidden), \
                    patch("mi_video_studio.ui.setup_dialog.install_ffmpeg", side_effect=forbidden), \
                    patch("mi_video_studio.ui.setup_dialog.install_model", side_effect=forbidden), \
                    patch("mi_video_studio.component_catalog._model_presence", return_value=(0, 0, False, False, 0)), \
                    patch.object(window, "_detect_tools", return_value=fake_tools):
                setup = SetupDialog(window)
                setup.show()
                self.assertTrue(setup.open_basic.isEnabled())
                self.assertFalse(setup.open_editor.isEnabled())
                self.assertIn("solo para editar", setup.status.text())
                setup.open_basic.click()
                self.assertEqual(setup.result(), QDialog.DialogCode.Accepted)
                self.assertTrue(setup.basic_mode)
                self.assertEqual(window.tools, fake_tools)
            window._controls()
            self.assertTrue(window.import_button.isEnabled())
            self.assertTrue(window.components_button.isEnabled())
            self.assertTrue(window.assistant_button.isEnabled())
            self.assertTrue(window.ai_button.isEnabled())
            with patch("mi_video_studio.ui.assistant_dialog.find_executable", return_value=None), \
                    patch.object(AssistantDialog, "exec", return_value=0) as execute:
                window.open_assistant()
                execute.assert_called_once()
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_startup_without_ffmpeg_keeps_basic_entry_disabled(self):
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio.models import Model
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.setup_dialog import SetupDialog

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        try:
            with patch("mi_video_studio.ai_runtime.ai_available", return_value=False), \
                    patch("mi_video_studio.component_catalog._model_presence", return_value=(0, 0, False, False, 0)), \
                    patch.object(window, "_detect_tools", return_value=None):
                setup = SetupDialog(window)
                setup.show()
                self.assertFalse(setup.open_basic.isEnabled())
                self.assertFalse(setup.open_editor.isEnabled())
                setup.open_basic.click()
                self.assertNotEqual(setup.result(), QDialog.DialogCode.Accepted)
                setup.accept_basic()
                self.assertNotEqual(setup.result(), QDialog.DialogCode.Accepted)
                self.assertFalse(setup.basic_mode)
                self.assertIsNone(window.tools)
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_startup_cancel_installation_keeps_basic_entry_available(self):
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio.media import Cancelled
        from mi_video_studio.models import HUMAN, WHISPER_BASE, Model
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.setup_dialog import SetupDialog

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        pending = {WHISPER_BASE, HUMAN}
        started = Event()
        cancelled = []

        def slow_install(model, cancel, progress):
            started.set()
            if not cancel.wait(5):
                raise AssertionError("La prueba no canceló la descarga")
            cancelled.append(model)
            raise Cancelled("Instalación cancelada.")

        def presence(model, directory):
            if model in pending:
                return 0, 0, False, False, 0
            total = sum(file.size for file in model.files)
            return len(model.files), len(model.files), True, False, total

        try:
            with patch("mi_video_studio.ai_runtime.ai_available", return_value=True), \
                    patch.object(window, "_detect_tools", return_value=self.fake_tools()), \
                    patch("mi_video_studio.component_catalog._model_presence", side_effect=presence), \
                    patch("mi_video_studio.ui.setup_dialog.install_model", side_effect=slow_install):
                setup = SetupDialog(window)
                setup.show()
                self.assertFalse(setup.open_editor.isEnabled())
                self.assertTrue(setup.open_basic.isEnabled())
                setup.install.click()
                wait_until(started.is_set, timeout=5)
                setup.cancel_button.click()
                wait_until(lambda: setup.jobs.cancel is None, timeout=5)
                self.assertEqual(cancelled, [WHISPER_BASE])
                self.assertIn("cancelada", setup.status.text())
                self.assertFalse(setup.open_editor.isEnabled())
                self.assertTrue(setup.open_basic.isEnabled())
                setup.open_basic.click()
                self.assertEqual(setup.result(), QDialog.DialogCode.Accepted)
                self.assertTrue(setup.basic_mode)
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_ready_for_ai_opens_focused_components_and_resumes_after_repair(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

        from mi_video_studio.models import WHISPER, Model
        from mi_video_studio.ui.components_dialog import ComponentsDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        window.show()
        ready = [False]
        dialogs = []

        def available(model):
            return ready[0] if model is WHISPER else False

        def presence(model, directory):
            if model is WHISPER:
                total = sum(file.size for file in model.files)
                return len(model.files), len(model.files), True, False, total
            return 0, 0, False, False, 0

        def repair(model, cancel, progress):
            self.assertIs(model, WHISPER)
            ready[0] = True
            progress(100)
            return "Whisper Small"

        def click_message():
            box = app.activeModalWidget()
            self.assertIsInstance(box, QMessageBox)
            buttons = {button.text(): button for button in box.buttons()}
            self.assertIn("Abrir Componentes", buttons)
            QTimer.singleShot(30, click_components)
            buttons["Abrir Componentes"].click()

        def click_components():
            dialog = app.activeModalWidget()
            self.assertIsInstance(dialog, ComponentsDialog)
            dialogs.append(dialog)
            self.assertIs(dialog.focus_model, WHISPER)
            action = next(button for button in dialog.findChildren(QPushButton)
                          if button.text().startswith("Reparar modelo"))
            action.click()

        try:
            with patch("mi_video_studio.ui.main_window.ai_available", return_value=True), \
                    patch("mi_video_studio.ui.components_dialog.ai_available", return_value=True), \
                    patch("mi_video_studio.ui.main_window.install_model", side_effect=repair) as install, \
                    patch.object(window, "_detect_tools", return_value=self.fake_tools()), \
                    patch.object(Model, "available", available), \
                    patch("mi_video_studio.component_catalog._model_presence", side_effect=presence):
                QTimer.singleShot(0, click_message)
                self.assertTrue(window._ready_for_ai(WHISPER))
                install.assert_called_once()
                self.assertEqual(dialogs[0].focus_model, WHISPER)
                self.assertEqual(window.component_reports["whisper"], "Whisper Small verificado y disponible.")
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_caption_position_and_remove_blocks_from_multiple_timeline_rows(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.models import WHISPER, WHISPER_BASE
        from mi_video_studio.projects import Project
        from mi_video_studio.render import AudioClip, Edit, Overlay
        from mi_video_studio.subtitles import Cue
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.dialogs import SpeechDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-pistas-") as name:
            root = Path(name).resolve()
            tools = Tools.detect()
            path = root / "clip.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac", path])
            media = tools.probe(path)
            cues = (Cue(0.1, 0.6, "Uno"), Cue(0.7, 1.3, "Dos"))
            overlays = tuple(Overlay(media, 0.1, 0.9, x=36 + i) for i in range(5))
            edit = Edit(media, 0, 2, edge=0, overlay=overlays[0], extra_overlays=overlays[1:],
                        sound=AudioClip(media, 0, 1.5), cues=cues, titles=(Title("Oferta", 0.2, 1.4),))
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()
            window.restore_project(Project((media,), edit))
            app.processEvents()

            def select_item(kind, time, lane=0):
                timeline = window.timeline
                number = next(i for i, row in enumerate(timeline._rows()) if row[:2] == (kind, lane))
                y = timeline.ruler_height + number * timeline.row_height + timeline.row_height // 2
                window.timeline_scroll.ensureVisible(0, y)
                QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, pos=QPoint(round(timeline._x(time)), y))

            try:
                speech = SpeechDialog(window, False)
                self.assertEqual(speech.model.currentData(), WHISPER)
                speech.model.setCurrentIndex(1)
                self.assertEqual(speech.model.currentData(), WHISPER_BASE)

                select_item("subtitle", 0.9)
                self.assertEqual(window.remove_button.text(), "Quitar subtítulo")

                dialog_rows = []

                def set_position():
                    dialog = app.activeModalWidget()
                    dialog_rows.append(dialog.table.currentRow())
                    dialog.height_from_bottom.setValue(30)
                    dialog.accept()

                QTimer.singleShot(0, set_position)
                window.captions_button.click()
                self.assertEqual(dialog_rows, [1])
                self.assertEqual(window.snapshot_edit().caption_height, 30)
                self.assertFalse(window.preview.caption_scope.isHidden())
                window.remove_button.click()
                self.assertEqual(window.cues, cues[:1])
                self.assertFalse(window.remove_button.isEnabled())

                select_item("overlay", 0.4, lane=2)
                self.assertEqual(window.remove_button.text(), "Quitar capa")
                window.remove_button.click()
                self.assertEqual(window.inspector.layers, overlays[:2] + overlays[3:])
                select_item("audio", 0.4)
                self.assertEqual(window.remove_button.text(), "Quitar audio")
                window.remove_button.click()
                self.assertIsNone(window.inspector.sound)
                select_item("title", 0.4)
                self.assertEqual(window.remove_button.text(), "Quitar texto")
                window.remove_button.click()
                self.assertFalse(window.titles)
                self.assertEqual(len(window.inspector.clips), 1)
                window.project_menu.undo()
                self.assertEqual(window.titles, edit.titles)
                self.assertEqual(window.snapshot_edit().caption_height, 30)
                select_item("title", 0.8)
                window.timeline.set_position(0.9)
                window.trim_selection[1].trigger()
                self.assertAlmostEqual(window.titles[0].end, 0.9)
                window.timeline.set_position(0.5)
                cut_all = next(action for action in window.trim_button.menu().actions()
                               if action.text() == "Recortar antes del cabezal en todas las pistas")
                cut_all.trigger()
                self.assertAlmostEqual(window.snapshot_edit().duration, 1.5)
                self.assertAlmostEqual(window.titles[0].end, 0.4)
            finally:
                discard_and_close(window)
                deadline = time.monotonic() + 5
                while window.isVisible() and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertFalse(window.isVisible())
                app.processEvents()

    def test_storage_dialog_inventory_selection_confirmation_and_partial_cleanup(self):
        import json
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
        from mi_video_studio.component_catalog import MODEL_SPECS
        from mi_video_studio.session_cleanup import SESSION_MARKER
        from mi_video_studio.storage_maintenance import StorageLocations
        from mi_video_studio.ui.storage_dialog import StorageDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-espacio-interfaz-") as directory:
            root = Path(directory).resolve()
            workspace = root / "perfil"
            components = workspace / "components"
            components.mkdir(parents=True)
            locations = StorageLocations(
                components=components, workspace=workspace,
                recovery=workspace / ".cache" / "recovery",
                backgrounds=workspace / ".cache" / "backgrounds",
                library=workspace / ".library", derived=workspace / ".derived", brand=workspace / ".brand",
                temp=root / "temp", shared_models=None, exports=())
            locations.temp.mkdir()
            locations.recovery.mkdir(parents=True)
            recovery = locations.recovery / "sesion.mvs"
            recovery.write_bytes(b"recuperacion")
            inactive = locations.temp / "mvs-vista-rapida-inactiva"
            inactive.mkdir()
            (inactive / SESSION_MARKER).write_text(json.dumps({"pid": 2_147_483_647}), encoding="utf-8")
            (inactive / "vista.mp4").write_bytes(b"temporal")
            spec = MODEL_SPECS[0]
            model_dir = (components / "models" / spec.model.repo.split("/")[-1] / spec.model.revision)
            model_dir.mkdir(parents=True)
            (model_dir / "modelo.bin").write_bytes(b"modelo")

            dialog = StorageDialog(None, locations=locations)
            dialog.show()
            wait_until(lambda: dialog.jobs.cancel is None and dialog.job_kind is None, timeout=10)
            try:
                self.assertEqual([dialog.table.horizontalHeaderItem(i).text() for i in range(6)],
                                 ["Liberar", "Categoría", "Ruta", "Tamaño", "Modificado", "Protección o aviso"])
                rows = {Path(dialog.table.item(row, 2).text()): row for row in range(dialog.table.rowCount())}
                self.assertIn(recovery, rows)
                self.assertIn(inactive, rows)
                self.assertIn(model_dir, rows)
                self.assertFalse(bool(dialog.table.item(rows[recovery], 0).flags() & Qt.ItemFlag.ItemIsUserCheckable))
                self.assertIn("recuperación", dialog.table.item(rows[recovery], 5).text())
                dialog.select_regenerable.click()
                self.assertEqual(dialog.table.item(rows[inactive], 0).checkState(), Qt.CheckState.Checked)
                self.assertEqual(dialog.table.item(rows[model_dir], 0).checkState(), Qt.CheckState.Unchecked)
                self.assertFalse(dialog.table.item(rows[recovery], 0).checkState() == Qt.CheckState.Checked)

                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as confirm:
                    dialog.release.click()
                    confirm.assert_called_once()
                self.assertTrue(inactive.exists())

                dialog.table.item(rows[model_dir], 0).setCheckState(Qt.CheckState.Checked)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as confirm:
                    dialog.release.click()
                text = confirm.call_args.args[2]
                self.assertIn(str(inactive), text)
                self.assertIn(str(model_dir), text)
                self.assertIn("Reinstalarlo", text)
                wait_until(lambda: dialog.jobs.cancel is None and dialog.job_kind is None, timeout=10)
                self.assertFalse(inactive.exists())
                self.assertFalse(model_dir.exists())
                self.assertTrue(recovery.is_file())
                self.assertIn("2 liberados", dialog.summary.text())
                self.assertEqual(dialog.table.rowCount(), 1)
            finally:
                dialog.reject()
                app.processEvents()

    def test_diagnostics_dialog_preview_copy_save_samples_and_preferences_reset(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        from mi_video_studio.diagnostics import DiagnosticCheck, DiagnosticReport, DiagnosticSamples
        from mi_video_studio.ui.diagnostics_dialog import DiagnosticsDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-diagnostico-interfaz-") as directory:
            root = Path(directory).resolve()
            settings_path = root / "perfil" / ".components" / "settings.ini"
            settings_path.parent.mkdir(parents=True)
            damaged = b"[General]\nrota=1\n[sin cerrar"
            settings_path.write_bytes(damaged)
            settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
            report = DiagnosticReport(
                "2026-12-26T12:00:00", (("Sistema operativo", "Windows 11"), ("Memoria", "8,0 GiB"),
                                         ("Espacio en disco", "20,0 GiB libres")),
                "Registro local activo.",
                (DiagnosticCheck("FFmpeg y FFprobe", "warn", "Falta el filtro ASS."),
                 DiagnosticCheck("Prueba de voz", "untested", "Sin probar: no hay muestra de voz autorizada.")),
                ("Error reciente <ruta>",), ("Abre Componentes y dependencias.",))

            def run(tools, *, cancel=None, progress=None, samples=None):
                progress(100)
                return report

            with patch("mi_video_studio.ui.diagnostics_dialog.diagnostics.run_diagnostics",
                       side_effect=run) as executed:
                dialog = DiagnosticsDialog(None, None, settings)
                dialog.show()
                wait_until(lambda: executed.call_count == 1 and dialog.jobs.cancel is None
                           and dialog.report is not None, timeout=10)
                try:
                    first = executed.call_args.kwargs["samples"]
                    self.assertEqual((first.speech, first.background, first.export), (None, None, None))
                    self.assertEqual(dialog.preview.toPlainText(), report.as_text())
                    self.assertIn("Falta el filtro ASS.", dialog.preview.toPlainText())
                    self.assertIn("Sin probar", dialog.preview.toPlainText())
                    self.assertIn("Correctos: 0", dialog.status.text())
                    self.assertTrue(dialog.copy_button.isEnabled() and dialog.save_button.isEnabled())
                    self.assertTrue(dialog.reset_button.isEnabled())

                    voice = root / "voz.mp4"
                    voice.write_bytes(b"muestra")
                    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(voice), "")):
                        dialog.sample_choose["speech"].click()
                    self.assertEqual(dialog.sample_edits["speech"].text(), str(voice.resolve()))
                    self.assertIn("Muestra autorizada", dialog.status.text())
                    dialog.run_button.click()
                    wait_until(lambda: executed.call_count == 2 and dialog.jobs.cancel is None, timeout=10)
                    selected = executed.call_args.kwargs["samples"]
                    self.assertEqual(selected.speech, voice.resolve())
                    self.assertIsNone(selected.background)
                    self.assertIsNone(selected.export)
                    self.assertNotIn(voice.name, dialog.preview.toPlainText())

                    dialog.copy_button.click()
                    self.assertEqual(QApplication.clipboard().text(), report.as_text())
                    self.assertIn("copiado", dialog.status.text())

                    target = root / "diagnostico.txt"
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                        dialog.save_button.click()
                    self.assertEqual(target.read_text(encoding="utf-8"), report.as_text())
                    self.assertIn("guardado", dialog.status.text())

                    resets = []
                    dialog.preferences_reset.connect(lambda path, backup: resets.append((path, backup)))
                    backups = root / "perfil" / ".cache" / "preferences-backups"
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as ask:
                        dialog.reset_button.click()
                    self.assertIn("copia de seguridad", ask.call_args.args[2])
                    self.assertEqual(settings_path.read_bytes(), damaged)
                    self.assertFalse(backups.exists())

                    with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
                          patch.object(QMessageBox, "information") as done):
                        dialog.reset_button.click()
                    self.assertEqual(settings_path.read_bytes(), b"")
                    self.assertEqual(settings.allKeys(), [])
                    self.assertEqual(len(resets), 1)
                    backup = Path(resets[0][1])
                    self.assertEqual(resets[0][0], str(settings_path))
                    self.assertEqual(backup.parent, backups)
                    self.assertEqual(backup.read_bytes(), damaged)
                    self.assertIn(str(backup), done.call_args.args[2])
                    self.assertTrue(dialog.reset_button.isEnabled())
                finally:
                    dialog.reject()
                    app.processEvents()

    def test_diagnostics_dialog_cancellation_and_jobs_logging(self):
        import json
        from PySide6.QtWidgets import QApplication
        from mi_video_studio import diagnostics
        from mi_video_studio.media import Cancelled, MediaError
        from mi_video_studio.ui.diagnostics_dialog import DiagnosticsDialog
        from mi_video_studio.ui.jobs import Jobs

        app = QApplication.instance() or QApplication([])
        started = Event()

        def slow(tools, *, cancel=None, progress=None, samples=None):
            started.set()
            while not cancel.is_set():
                time.sleep(0.01)
            raise Cancelled("Diagnóstico cancelado.")

        with patch("mi_video_studio.ui.diagnostics_dialog.diagnostics.run_diagnostics", side_effect=slow):
            dialog = DiagnosticsDialog(None, None)
            dialog.show()
            try:
                self.assertTrue(started.wait(2))
                wait_until(lambda: dialog.cancel_button.isVisible(), timeout=5)
                dialog.cancel_button.click()
                wait_until(lambda: dialog.jobs.cancel is None, timeout=5)
                self.assertEqual(dialog.status.text(), "Diagnóstico cancelado.")
                self.assertTrue(dialog.run_button.isEnabled())
                self.assertEqual(dialog.preview.toPlainText(), "")
            finally:
                dialog.reject()
                app.processEvents()

        diagnostics.close_logging()
        self.addCleanup(diagnostics.close_logging)
        with TemporaryDirectory(prefix="mvs-registro-trabajos-") as directory:
            root = Path(directory).resolve()
            target = diagnostics.configure_logging(root / "logs", max_bytes=100_000, backup_count=2)
            try:
                jobs = Jobs(None)
                completed = []
                jobs.finished.connect(lambda result, error: completed.append((result, error)))
                jobs.start(lambda cancel, progress: {"transcripcion": "contenido privado",
                                                     "instruccion": "no registrar"}, phase="Prueba correcta")
                wait_until(lambda: len(completed) == 1, timeout=5)
                jobs.start(lambda cancel, progress: (_ for _ in ()).throw(
                    MediaError("Falló C:\\Users\\Ana\\privado.txt " + "x" * 400)), phase="Fallo")
                wait_until(lambda: len(completed) == 2, timeout=5)
                jobs.start(lambda cancel, progress: (_ for _ in ()).throw(Cancelled("Cancelado por prueba")),
                           phase="Cancelación")
                wait_until(lambda: len(completed) == 3, timeout=5)
            finally:
                diagnostics.close_logging()
            text = target.read_text(encoding="utf-8")
            events = [json.loads(line) for line in text.splitlines() if line.strip()]
            self.assertEqual([event["phase"] for event in events[:3]], ["Prueba correcta", "Fallo", "Cancelación"])
            self.assertEqual([event["result"] for event in events[:3]], ["ok", "error", "cancelado"])
            self.assertTrue(all(event["duration_s"] >= 0 for event in events[:3]))
            self.assertTrue(all(len(event["detail"]) <= diagnostics.MAX_DETAIL for event in events[:3]))
            self.assertNotIn("contenido privado", text)
            self.assertNotIn("no registrar", text)
            self.assertNotIn("C:\\Users\\Ana", text)
            self.assertIn("<ruta>", text)

    def test_diagnostics_menu_action_opens_support_dialog(self):
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        window.show()
        try:
            labels = [action.text() for action in window.header_row.menu.actions()]
            self.assertIn("Espacio y mantenimiento…", labels)
            self.assertIn("Diagnóstico y soporte…", labels)
            self.assertIn("Traslado sin internet…", labels)
            self.assertIn("Actualización local…", labels)
            action = next(item for item in window.header_row.menu.actions()
                          if item.text() == "Diagnóstico y soporte…")
            self.assertTrue(action.isEnabled())
            with patch("mi_video_studio.ui.diagnostics_dialog.DiagnosticsDialog") as dialog_type:
                dialog_type.return_value.exec.return_value = 0
                action.trigger()
            dialog_type.assert_called_once_with(window, window.tools, window.settings)
            dialog_type.return_value.preferences_reset.connect.assert_called_once()

            transfer_action = next(item for item in window.header_row.menu.actions()
                                   if item.text() == "Traslado sin internet…")
            with patch("mi_video_studio.ui.transfer_dialog.TransferDialog") as transfer_type:
                transfer_type.return_value.exec.return_value = 0
                transfer_action.trigger()
            transfer_type.assert_called_once_with(window, window.settings)
            transfer_type.return_value.preferences_imported.connect.assert_called_once()
            transfer_type.return_value.models_changed.connect.assert_called_once()

            update_action = next(item for item in window.header_row.menu.actions()
                                 if item.text() == "Actualización local…")
            with patch("mi_video_studio.ui.update_dialog.UpdateDialog") as update_type:
                update_type.return_value.exec.return_value = 0
                update_action.trigger()
            update_type.assert_called_once_with(window)
            update_type.return_value.updated.connect.assert_called_once()
        finally:
            discard_and_close(window)
            app.processEvents()

    def test_model_folders_offers_transfer_dialog_and_forwards_changes(self):
        from PySide6.QtWidgets import QApplication
        from mi_video_studio.ui.model_folders import ModelFolders

        app = QApplication.instance() or QApplication([])
        widget = ModelFolders()
        self.assertEqual(widget.transfer.text(), "Traslado sin internet…")
        changed = []
        widget.changed.connect(lambda: changed.append(True))
        with patch("mi_video_studio.ui.transfer_dialog.TransferDialog") as dialog_type:
            dialog_type.return_value.exec.return_value = 0
            widget.transfer.click()
        dialog_type.assert_called_once_with(widget, None)
        dialog_type.return_value.models_changed.connect.assert_called_once()
        dialog_type.return_value.preferences_imported.connect.assert_called_once()

    def test_transfer_dialog_exports_and_imports_preferences_and_models_with_confirmation(self):
        import json
        from dataclasses import replace
        from types import SimpleNamespace
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        from mi_video_studio.subtitles import CaptionStyle
        from mi_video_studio.ui.transfer_dialog import TransferDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-traslado-interfaz-") as directory:
            root = Path(directory).resolve()
            settings_path = root / "perfil" / ".components" / "settings.ini"
            settings_path.parent.mkdir(parents=True)
            settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
            style = replace(CaptionStyle.from_base("Clásico"), name="Estilo de viaje")
            settings.setValue("captions/styles", json.dumps([style.to_record()], ensure_ascii=False))
            settings.setValue("assistant/model", "qwen3:4b")
            settings.sync()
            preferences = root / "preferencias-mvs.json"
            dialog = TransferDialog(None, settings)
            dialog.show()
            try:
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(preferences), "")):
                    dialog.export_preferences_button.click()
                    wait_until(lambda: dialog.jobs.cancel is None and "exportadas" in dialog.status.text())
                self.assertTrue(preferences.is_file())
                settings.setValue("assistant/model", "otro-modelo")
                settings.sync()
                imported = []
                dialog.preferences_imported.connect(lambda: imported.append(True))
                with (patch.object(QFileDialog, "getOpenFileName", return_value=(str(preferences), "")),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    dialog.import_preferences_button.click()
                    wait_until(lambda: dialog.jobs.cancel is None and "importadas" in dialog.status.text(), timeout=10)
                self.assertEqual(imported, [True])
                self.assertEqual(settings.value("assistant/model"), "qwen3:4b")
                self.assertEqual(len(list((root / "perfil" / ".cache" / "preferences-backups").glob("*"))), 1)

                models_dir = root / "destino-modelos"
                models_dir.mkdir()
                exported = []
                changed = []
                dialog.models_changed.connect(lambda: changed.append(True))
                import mi_video_studio.ui.transfer_dialog as transfer_ui
                with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(models_dir)),
                      patch.object(transfer_ui, "export_models",
                                   side_effect=lambda target, cancel, progress: exported.append(target) or target)):
                    dialog.export_models_button.click()
                    wait_until(lambda: dialog.jobs.cancel is None and "exportados" in dialog.status.text())
                self.assertEqual(exported, [models_dir / "modelos-mvs"])

                plan = SimpleNamespace(packages=(object(), object()), install=(object(),), skipped=(),
                                       total_bytes=2048)
                with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(models_dir)),
                      patch.object(transfer_ui, "plan_model_import", return_value=plan) as planned,
                      patch.object(transfer_ui, "import_models",
                                   return_value=SimpleNamespace(installed=("Modelo",), skipped=("Otro",))) as applying,
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
                    dialog.import_models_button.click()
                    wait_until(lambda: dialog.jobs.cancel is None and "Modelos importados" in dialog.status.text(),
                               timeout=10)
                planned.assert_called_once()
                applying.assert_called_once()
                self.assertEqual(changed, [True])
            finally:
                dialog.reject()
                app.processEvents()

    def test_update_dialog_shows_plan_and_applies_with_confirmation(self):
        import hashlib
        import json
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        from mi_video_studio.local_updates import UPDATE_FORMAT, UPDATE_MANIFEST
        from mi_video_studio.ui.update_dialog import UpdateDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-actualizacion-interfaz-") as directory:
            root = Path(directory).resolve()
            target = root / "portable"
            target.mkdir()
            (target / "portable.flag").write_text("Mi Video Studio\n", encoding="ascii")
            (target / "version.txt").write_text("0.14.0\n", encoding="ascii")
            (target / "programa.bin").write_bytes(b"anterior")
            data_root = target / "datos"
            (data_root / "components").mkdir(parents=True)
            (data_root / "components" / "settings.ini").write_text("[General]\n", encoding="utf-8")
            package = root / "paquete"
            package.mkdir()
            contents = {"version.txt": b"0.15.0\n", "programa.bin": b"nuevo"}
            records = []
            for relative, data in contents.items():
                path = package / relative
                path.write_bytes(data)
                records.append({"path": relative, "size": len(data),
                                "sha256": hashlib.sha256(data).hexdigest()})
            manifest = {"format": UPDATE_FORMAT, "version": 1, "kind": "aplicacion", "mode": "portable",
                        "new_version": "0.15.0", "min_version": "0.14.0",
                        "changes": ["Cambio visible de prueba"], "files": records}
            (package / UPDATE_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

            dialog = UpdateDialog(None, target=target, data_root=data_root)
            dialog.show()
            updated = []
            dialog.updated.connect(updated.append)
            try:
                with patch.object(QFileDialog, "getExistingDirectory", return_value=str(package)):
                    dialog.package_button.click()
                dialog.plan_button.click()
                wait_until(lambda: dialog.jobs.cancel is None and dialog.plan is not None, timeout=10)
                text = dialog.preview.toPlainText()
                for expected in ("Versión anterior: 0.14.0", "Versión nueva: 0.15.0", "Cambio visible de prueba",
                                 "Espacio requerido:", "Plan de recuperación:"):
                    self.assertIn(expected, text)
                self.assertTrue(dialog.apply_button.isEnabled())
                with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask,
                      patch.object(QMessageBox, "information") as done):
                    dialog.apply_button.click()
                    wait_until(lambda: dialog.jobs.cancel is None and "Actualización completada" in dialog.status.text(),
                               timeout=10)
                self.assertIn("0.14.0", ask.call_args.args[2])
                self.assertIn("respaldo recuperable", ask.call_args.args[2])
                done.assert_called_once()
                self.assertEqual(updated, ["0.15.0"])
                self.assertEqual((target / "version.txt").read_text(encoding="ascii").strip(), "0.15.0")
                self.assertEqual((target / "programa.bin").read_bytes(), b"nuevo")
                self.assertFalse(dialog.apply_button.isEnabled())
            finally:
                dialog.reject()
                app.processEvents()

    def test_multistream_audio_selector_applies_to_project_and_persists_version_35(self):
        import json
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
        from mi_video_studio.projects import load_project, save_project
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-selector-flujos-") as directory:
            root = Path(directory).resolve()
            multi = root / "dos-flujos.mkv"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                     "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                     "-c:a", "pcm_s16le", "-shortest", multi])
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "flujos.mvs"
            window.show()
            warning_patch = patch.object(QMessageBox, "warning")
            warning_patch.start()
            self.addCleanup(warning_patch.stop)
            question_patch = patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No)
            question_patch.start()
            self.addCleanup(question_patch.stop)
            try:
                window.import_media([multi])
                wait_until(lambda: window.jobs.cancel is None and bool(window.inspector.clips), timeout=15)
                clip_stream = window.inspector.clip_audio_stream
                self.assertFalse(clip_stream.isHidden())
                self.assertEqual([clip_stream.itemText(index) for index in range(clip_stream.count())],
                                 ["Audio 1 de 2", "Audio 2 de 2"])
                self.assertEqual(clip_stream.currentData(), 0)
                clip_stream.setCurrentIndex(1)
                wait_until(lambda: window.jobs.cancel is None and window.snapshot_edit().base.audio_index == 1,
                           timeout=15)
                self.assertEqual(window.inspector.clip_audio_stream.currentData(), 1)
                self.assertEqual(window.inspector.currentIndex(), 0)
                self.assertEqual(list(window.library.entries())[0].data(Qt.ItemDataRole.UserRole).audio_index, 1)
                window.show_original(position=0)
                wait_until(lambda: window.preview.audio_index == 1
                           and window.preview.player.activeAudioTrack() == 1, timeout=15)

                window.project_menu.undo()
                wait_until(lambda: window.jobs.cancel is None and window.snapshot_edit().base.audio_index == 0,
                           timeout=15)
                self.assertEqual(window.inspector.clip_audio_stream.currentData(), 0)
                self.assertEqual(list(window.library.entries())[0].data(Qt.ItemDataRole.UserRole).audio_index, 0)
                window.project_menu.redo()
                wait_until(lambda: window.jobs.cancel is None and window.snapshot_edit().base.audio_index == 1,
                           timeout=15)
                self.assertEqual(window.inspector.clip_audio_stream.currentData(), 1)
                self.assertEqual(list(window.library.entries())[0].data(Qt.ItemDataRole.UserRole).audio_index, 1)

                window.library.setCurrentRow(0)
                window.audio_button.click()
                self.assertEqual(len(window.inspector.audio_tracks), 1)
                window.select_audio(0)
                track_stream = window.inspector.track_audio_stream
                self.assertFalse(track_stream.isHidden())
                self.assertEqual(track_stream.currentData(), 1)
                track_stream.setCurrentIndex(0)
                wait_until(lambda: window.jobs.cancel is None
                           and window.snapshot_edit().base.audio_index == 0
                           and window.inspector.audio_tracks[0].media.audio_index == 0, timeout=15)
                self.assertEqual(window.inspector.currentIndex(), 2)
                self.assertEqual(window.inspector.track_audio_stream.currentData(), 0)

                window.inspector.track_audio_stream.setCurrentIndex(1)
                wait_until(lambda: window.jobs.cancel is None
                           and window.snapshot_edit().base.audio_index == 1
                           and window.inspector.audio_tracks[0].media.audio_index == 1, timeout=15)
                project = window.project_snapshot()
                saved = save_project(root / "flujos.mvs", project)
                record = json.loads(saved.read_text(encoding="utf-8"))
                self.assertEqual((record["version"], record["media_audio"]), (35, [1]))
                loaded = load_project(saved, tools, Event(), lambda _: None)
                self.assertEqual(loaded, project)
                self.assertEqual(loaded.edit.base.audio_index, 1)
                self.assertEqual(loaded.edit.audio_tracks[0].media.audio_index, 1)

                window.preview.detach()
                with patch.object(window.project_menu, "ask_pending_changes",
                                  return_value=QMessageBox.StandardButton.Discard):
                    window.project_menu.open(saved)
                wait_until(lambda: window.jobs.cancel is None and window.project_menu.path == saved, timeout=15)
                self.assertEqual(window.inspector.clip_audio_stream.currentData(), 1)
                self.assertEqual(window.inspector.track_audio_stream.currentData(), 1)
                self.assertEqual(window.snapshot_edit().base.audio_index, 1)
                self.assertEqual(window.snapshot_edit().audio_tracks[0].media.audio_index, 1)
                window.show_original(position=0)
                wait_until(lambda: window.preview.audio_index == 1
                           and window.preview.player.activeAudioTrack() == 1, timeout=15)

                window.timeline.select_item(None)
                window.select_clip(0)
                window.copy_selected()
                window.paste_selected(position=1)
                pasted = window.snapshot_edit()
                self.assertEqual(len(pasted.clips), 2)
                self.assertEqual(pasted.clips[1].media.audio_index, 1)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                app.processEvents()

    def test_multistream_selector_cancel_error_leave_confirmed_value(self):
        from dataclasses import replace
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
        from mi_video_studio.media import Cancelled
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.theme import STYLESHEET

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-selector-cancelar-") as directory:
            root = Path(directory).resolve()
            multi = root / "dos-flujos.mkv"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                     "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                     "-c:a", "pcm_s16le", "-shortest", multi])
            window = MainWindow()
            window.setStyleSheet(STYLESHEET)
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "flujos.mvs"
            window.show()
            try:
                window.import_media([multi])
                wait_until(lambda: window.jobs.cancel is None and bool(window.inspector.clips), timeout=15)
                original_probe = Tools.probe
                entered = Event()

                def blocking_probe(engine, source, cancel=None, *, audio_index=0):
                    if Path(source) == multi and audio_index == 1:
                        entered.set()
                        deadline = time.monotonic() + 8
                        while time.monotonic() < deadline and not (cancel is not None and cancel.is_set()):
                            time.sleep(0.01)
                        raise Cancelled("Comprobación de flujo cancelada.")
                    if audio_index:
                        return original_probe(engine, source, cancel, audio_index=audio_index)
                    return original_probe(engine, source, cancel)

                with patch.object(Tools, "probe", blocking_probe):
                    window.inspector.clip_audio_stream.setCurrentIndex(1)
                    wait_until(entered.is_set, timeout=10)
                    self.assertEqual(window.inspector.clip_audio_stream.currentData(), 0)
                    self.assertIsNotNone(window.jobs.cancel)
                    window.jobs.cancel.set()
                    wait_until(lambda: window.jobs.cancel is None, timeout=10)
                self.assertEqual(window.snapshot_edit().base.audio_index, 0)
                self.assertEqual(window.inspector.clip_audio_stream.currentData(), 0)
                self.assertEqual(list(window.library.entries())[0].data(Qt.ItemDataRole.UserRole).audio_index, 0)

                def changed_probe(engine, source, cancel=None, *, audio_index=0):
                    result = (original_probe(engine, source, cancel, audio_index=audio_index) if audio_index
                              else original_probe(engine, source, cancel))
                    if Path(source) == multi and audio_index == 1:
                        return replace(result, width=result.width + 2)
                    return result

                with patch.object(Tools, "probe", changed_probe), patch.object(QMessageBox, "warning") as warning:
                    window.inspector.clip_audio_stream.setCurrentIndex(1)
                    wait_until(lambda: window.jobs.cancel is None and warning.called, timeout=10)
                self.assertIn("cambió", warning.call_args.args[2])
                self.assertEqual(window.snapshot_edit().base.audio_index, 0)
                self.assertEqual(window.inspector.clip_audio_stream.currentData(), 0)
                self.assertEqual(list(window.library.entries())[0].data(Qt.ItemDataRole.UserRole).audio_index, 0)
            finally:
                window.project_menu.dirty = False
                discard_and_close(window)
                app.processEvents()

    def test_component_repair_replaces_selection_and_keeps_independent_reports(self):
        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton

        from mi_video_studio.models import Model, WHISPER
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory(prefix="mvs-panel-componentes-") as directory:
            root = Path(directory).resolve()
            managed = root / "ffmpeg" / "bin"
            external = root / "Copia seleccionada"
            managed.mkdir(parents=True)
            external.mkdir()
            for binary in ("ffmpeg.exe", "ffprobe.exe"):
                (external / binary).touch()
            (managed / "ffmpeg.exe").touch()
            with patch("mi_video_studio.media.components_root", return_value=root):
                window = MainWindow()
                window.settings = QSettings(str(root / "configuracion.ini"), QSettings.Format.IniFormat)
                window.settings.setValue("ffmpeg_folder", str(external))
                window.show()
                seen = []

                def open_and_click(label):
                    def choose():
                        dialog = app.activeModalWidget()
                        seen[:] = [record.text() for record in dialog.findChildren(QLabel)]
                        action = next((item for item in dialog.findChildren(QPushButton)
                                       if item.text() == label and item.isEnabled()), None)
                        if action:
                            action.click()
                        else:
                            seen.append(f"Falta botón habilitado {label}")
                            dialog.reject()

                    QTimer.singleShot(0, choose)
                    window.components_button.click()
                    deadline = time.monotonic() + 10
                    while window.jobs.cancel is not None and time.monotonic() < deadline:
                        QTest.qWait(20)
                    self.assertIsNone(window.jobs.cancel)
                    self.assertFalse(any(text.startswith("Falta botón") for text in seen))

                def repair(cancel, progress, *, repair):
                    self.assertTrue(repair)
                    (managed / "ffprobe.exe").touch()
                    progress(100)
                    return Tools.detect(managed)

                try:
                    with patch("mi_video_studio.ui.main_window.install_ffmpeg", side_effect=repair):
                        open_and_click("Reparar FFmpeg…")
                    self.assertTrue(any("copia administrada está incompleta" in label for label in seen))
                    combined = "\n".join(seen)
                    for marker in ("Estado:", "Ubicación:", "Categoría:", "Versión:", "Licencia registrada:",
                                   "Espacio requerido:", "Capacidades:", "Acciones:", "Última prueba:"):
                        self.assertIn(marker, combined)
                    self.assertEqual(window.tools.ffmpeg.parent, managed)
                    self.assertFalse(window.settings.contains("ffmpeg_folder"))
                    self.assertTrue((external / "ffprobe.exe").is_file())

                    with patch("mi_video_studio.ui.main_window.verify_ffmpeg", return_value="FFmpeg verificado."):
                        open_and_click("Verificar")
                    def presence(model, directory):
                        total = sum(file.size for file in model.files)
                        return len(model.files), len(model.files), True, False, total

                    with patch.object(Model, "available", return_value=True), \
                            patch("mi_video_studio.component_catalog._model_presence", side_effect=presence), \
                            patch("mi_video_studio.ui.main_window.check_model") as verify_model:
                        open_and_click("Verificar modelo")
                    self.assertEqual(verify_model.call_args.args[0], WHISPER)
                    self.assertEqual(window.component_reports["ffmpeg"], "FFmpeg verificado.")
                    self.assertIn("huellas coinciden", window.component_reports["whisper"])
                    open_and_click("Cerrar")
                    combined = "\n".join(seen)
                    self.assertIn("Estado: Verificado", combined)
                    last_lines = [line for line in combined.splitlines() if line.startswith("Última prueba:")]
                    self.assertTrue(last_lines)
                    self.assertTrue(any("sin registrar" not in line for line in last_lines), last_lines)
                finally:
                    discard_and_close(window)
                    app.processEvents()

    def test_canvas_edits_titles_without_an_overlay(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QInputDialog

        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.titles import Title
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-textos-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=2",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            title = Title("PRIMERO", 0, 1.5, x=32, y=34)
            other = Title("SEGUNDO", 0.5, 2, x=70, y=75, color="#00FF00")
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()
            canvas = window.preview.canvas

            def wait_for_title(index):
                deadline = time.monotonic() + 15
                while canvas.title_rect(index).isEmpty() and time.monotonic() < deadline:
                    QTest.qWait(30)
                self.assertFalse(canvas.title_rect(index).isEmpty(), canvas.feedback)

            def drag(point, delta):
                QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point)
                QTest.mouseMove(canvas, point + delta)
                QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point + delta)

            try:
                window.restore_project(Project((media,), Edit(media, 0, 2, edge=0, titles=(title, other))))
                window.select_track("title", 1)
                self.assertIs(window.inspector.currentWidget(), window.inspector.selection_panel)
                window.inspector.selection_canvas.click()
                wait_for_title(1)
                self.assertGreaterEqual(canvas.time, 0.5)
                self.assertFalse(canvas.title_rect(0).isEmpty())
                window.preview.guides.click()
                self.assertTrue(canvas.safe_area)
                drag(canvas.title_rect(1).center().toPoint(), QPoint(-25, -20))
                moved = window.titles[1]
                self.assertLess(moved.x, other.x)
                self.assertLess(moved.y, other.y)
                wait_for_title(1)
                drag(canvas.title_rect(1).bottomRight().toPoint(), QPoint(24, 20))
                resized = window.titles[1]
                self.assertGreater(resized.size, other.size)
                wait_for_title(1)
                QTest.keyClick(canvas, Qt.Key.Key_Left)
                self.assertEqual(window.titles[1].x, resized.x - 1)
                wait_for_title(1)
                with patch.object(QInputDialog, "getMultiLineText", return_value=("NUEVO TEXTO", True)):
                    QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.title_rect(1).center().toPoint())
                self.assertEqual(window.titles[1].text, "NUEVO TEXTO")
                self.assertEqual(window.duplicate_button.text(), "Duplicar texto")
                window.duplicate_button.click()
                self.assertEqual(len(window.titles), 3)
                self.assertEqual(len(window.inspector.clips), 1)
                window.project_menu.undo()
                self.assertTrue(window.preview.canvas_mode)
                self.assertEqual(len(window.titles), 2)
                self.assertEqual(window.snapshot_edit().titles[0], title)
                self.assertEqual(window.snapshot_edit().titles[1].text, "NUEVO TEXTO")
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_canvas_moves_resizes_and_reorders_overlays(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-capas-") as directory:
            root = Path(directory).resolve()
            source, red, green = [root / name for name in ("base.mp4", "roja.png", "verde.png")]
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=1",
                     "-c:v", "libx264", source])
            for color, target in (("red", red), ("lime", green)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=80x80",
                         "-frames:v", "1", "-threads", "1", target])
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()

            def until(condition):
                deadline = time.monotonic() + 15
                while not condition() and time.monotonic() < deadline:
                    QTest.qWait(30)
                self.assertTrue(condition(), window.preview.canvas.feedback)

            def drag(widget, point, delta):
                QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=point)
                QTest.mouseMove(widget, point + delta)
                QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=point + delta)

            try:
                window.import_media([str(path) for path in (source, red, green)])
                until(lambda: window.library.count() == 3 and window.jobs.cancel is None)
                for row in (1, 2):
                    window.library.setCurrentRow(row)
                    window.layer_button.click()
                self.assertEqual([layer.media.path for layer in window.inspector.layers], [red, green])
                window.preview.layers.click()
                canvas = window.preview.canvas
                until(lambda: not canvas.image.isNull() and not canvas.feedback)
                layer = window.inspector.layers[1]
                drag(canvas, canvas.layer_rect(layer).center().toPoint(), QPoint(-70, -35))
                moved = window.inspector.layers[1]
                self.assertLess(moved.x, layer.x)
                self.assertLess(moved.y, layer.y)
                corner = canvas.layer_rect(moved).bottomRight().toPoint()
                drag(canvas, corner, QPoint(32, 32))
                self.assertGreater(window.inspector.layers[1].scale, layer.scale)
                window.inspector.lower_layer.click()
                self.assertEqual([layer.media.path for layer in window.inspector.layers], [green, red])
                until(lambda: not canvas.feedback)
                self.assertEqual(window.project_snapshot().edit.overlays, window.inspector.layers)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_import_play_and_render_from_main_window(self):
        from PySide6.QtCore import QPoint, QSettings, QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.dialogs import CaptionDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        self.assertIsNotNone(tools)
        directory = TemporaryDirectory(prefix="mvs-ui-")
        self.addCleanup(directory.cleanup)
        source = Path(directory.name) / "demo.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=192x108:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac", source])
        window = MainWindow()
        window.settings = QSettings(str(Path(directory.name) / "config.ini"), QSettings.Format.IniFormat)
        window.project_menu.checkpoints = Path(directory.name) / "recovery"
        window.project_menu.checkpoint = window.project_menu.checkpoints / "temp.mvs"
        self.addCleanup(window.close)
        window.show()
        errors = []
        window.preview.player.errorOccurred.connect(lambda _, message: errors.append(message))

        def until(condition):
            timeout = time.monotonic() + 8
            while not condition() and time.monotonic() < timeout:
                QTest.qWait(30)
            self.assertTrue(condition(), f"Tiempo agotado. {errors}")

        window.import_media([str(source)])
        until(lambda: window.inspector.base is not None)
        until(lambda: window.preview.player.hasVideo())
        frames = []
        window.preview.video.videoSink().videoFrameChanged.connect(lambda frame: frames.append(frame.isValid()))
        window.preview.play.click()
        until(lambda: any(frames) and window.preview.player.position() > 0)
        window.preview.play.click()
        self.assertEqual(window.library.count(), 1)
        window.inspector.end.setValue(1.25)
        window.set_sound()
        window.inspector.sound_duration.setValue(0.4)
        width = window.timeline.track_width
        start = QPoint(window.timeline.label_width + round(width * 0.14),
                       window.timeline.ruler_height + 2 * window.timeline.row_height + 8)
        destination = QPoint(start.x() + round(width * 0.25), start.y())
        QTest.mousePress(window.timeline, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(window.timeline, destination)
        QTest.mouseRelease(window.timeline, Qt.MouseButton.LeftButton, pos=destination)
        self.assertAlmostEqual(window.inspector.sound_start.value(), 0.31, delta=0.02)
        captions = CaptionDialog(window, (), window.inspector.snapshot(()))
        captions._insert(0.1, 1.1, "Texto de prueba")
        captions.table.setCurrentCell(0, 2)

        def assign_words():
            dialog = app.activeModalWidget()
            for row, (start, end) in enumerate((("00:00.100", "00:00.470"), ("00:00.470", "00:00.650"),
                                                 ("00:00.650", "00:01.100"))):
                dialog.table.item(row, 0).setText(start)
                dialog.table.item(row, 1).setText(end)
            dialog.accept()

        QTimer.singleShot(0, assign_words)
        captions._edit_words()
        captions.accept()
        self.assertEqual(captions.cues, (Cue(0.1, 1.1, "Texto de prueba", (
            Word(0.1, 0.47, "Texto"), Word(0.47, 0.65, "de"), Word(0.65, 1.1, "prueba"))),))
        window.cues = captions.cues
        window.inspector.style.setCurrentText("Por palabra")
        target = Path(directory.name) / "exportacion.mp4"
        window.inspector.export_encoder.setCurrentText("Intel Quick Sync")
        summary = Mock(target=target, exec=Mock(return_value=True))
        with patch("mi_video_studio.ui.main_window.ExportSummaryDialog", return_value=summary), \
                patch("mi_video_studio.render.quick_sync_available", return_value=False):
            window.export_button.click()
            until(lambda: window.jobs.cancel is None and target.is_file())
        self.assertTrue(tools.probe(target).has_audio)
        self.assertAlmostEqual(tools.probe(target).duration, 1.25, delta=0.05)
        self.assertIsNone(window.proxy)
        self.assertIn("CPU tras fallo de Quick Sync", window.statusBar().currentMessage())
        self.assertEqual(window.settings.value("export_encoder"), "h264_qsv")
        window.render_button.click()
        until(lambda: window.proxy is not None and window.preview.edition)
        self.assertAlmostEqual(tools.probe(window.proxy).duration, 1.25, delta=0.05)
        self.assertEqual(window.preview.mode.text(), "Edición actual")
        cached = window.proxy
        window.inspector.volume.setValue(90)
        self.assertEqual(window.preview.mode.text(), "Preparando edición")
        window.inspector.volume.setValue(100)
        window.preview.play.click()
        self.assertFalse(window.preview.edition)
        self.assertEqual(window.preview.mode.text(), "Original")
        self.assertEqual(window.proxy, cached)
        self.assertEqual(window.inspector.end.value(), 1.25)
        window.project_menu.write_checkpoint()
        until(lambda: window.project_menu.active_recovery is None)
        self.assertTrue(window.project_menu.checkpoint.is_file())
        backup = window.project_menu.checkpoint
        window.project_menu._load(backup, True, {})
        until(lambda: window.project_menu.recovered == backup)
        self.assertEqual(window.cues, captions.cues)
        self.assertEqual(window.inspector.end.value(), 1.25)
        self.assertAlmostEqual(window.inspector.sound_start.value(), 0.31, delta=0.02)
        window.project_menu.path = Path(directory.name) / "prueba.mvs"
        self.assertTrue(window.project_menu.save())
        self.assertTrue(window.project_menu.path.is_file())
        self.assertFalse(backup.exists())
        window.inspector.volume.setValue(70)
        window.project_menu.undo()
        self.assertEqual(window.inspector.volume.value(), 100)
        self.assertEqual(window.library.count(), 1)
        window.project_menu.redo()
        self.assertEqual(window.inspector.volume.value(), 70)
        self.assertEqual(window.library.count(), 1)
        self.assertFalse(errors)
        discard_and_close(window)
        app.processEvents()

    def test_pista_principal_select_split_duplicate_reorder_and_export(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton

        from mi_video_studio.library import list_entries
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-edicion-") as directory:
            root = Path(directory).resolve()
            files = (root / "azul.mp4", root / "rojo.mp4")
            for color, target in zip(("blue", "red"), files):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=1.2",
                         "-c:v", "libx264", target])
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()

            def until(condition):
                timeout = time.monotonic() + 15
                while not condition() and time.monotonic() < timeout:
                    QTest.qWait(30)
                self.assertTrue(condition())

            try:
                window.import_media([str(path) for path in files])
                until(lambda: window.library.count() == 2 and window.jobs.cancel is None)
                window.library.setCurrentRow(1)
                window.append_button.click()
                self.assertEqual([clip.media.path for clip in window.inspector.clips], list(files))

                ruler = window.timeline
                point = QPoint(ruler.label_width + round(ruler.track_width * 0.75), ruler.ruler_height + 8)
                QTest.mouseClick(ruler, Qt.MouseButton.LeftButton, pos=point)
                self.assertEqual(window.inspector.clip_index, 1)
                self.assertAlmostEqual(window.timeline.time, 1.8, delta=0.02)
                window.split_button.click()
                self.assertEqual(len(window.inspector.clips), 3)
                self.assertAlmostEqual(window.inspector.clips[2].start, 0.6, delta=0.02)
                self.assertEqual(window.inspector.clips[1].end, window.inspector.clips[2].start)

                window.duplicate_button.click()
                self.assertEqual(window.inspector.clips[2], window.inspector.clips[3])
                window.previous_button.click()
                window.previous_button.click()
                self.assertEqual(window.inspector.clip_index, 1)
                self.assertAlmostEqual(window.inspector.clips[1].start, 0.6, delta=0.02)
                window.remove_button.click()
                self.assertEqual(len(window.inspector.clips), 3)
                window.inspector.volume.setValue(55)
                self.assertEqual(window.inspector.clips[1].volume, 55)
                self.assertEqual(window.inspector.clips[0].volume, 100)

                def add_price():
                    dialog = app.activeModalWidget()
                    button = next(widget for widget in dialog.findChildren(QPushButton) if widget.text() == "Añadir precio")
                    button.click()
                    preset = next(widget for widget in dialog.findChildren(QPushButton) if widget.text() == "Añadir plantilla")
                    preset.click()
                    dialog.accept()

                QTimer.singleShot(0, add_price)
                window.titles_button.click()
                self.assertEqual(window.titles[0].text, "$9.990")
                self.assertEqual(window.titles[1].text, "Oferta especial")
                self.assertAlmostEqual(window.titles[-1].end, window.timeline.duration, delta=0.002)

                with patch("mi_video_studio.library.library_root", return_value=root / "biblioteca"):
                    def save_meme():
                        def name_meme():
                            metadata = app.activeModalWidget()
                            metadata.name.setText("Meme rojo")
                            metadata.tags.setText("precio")
                            metadata.accept()

                        library_dialog = app.activeModalWidget()
                        QTimer.singleShot(0, name_meme)
                        save = next(widget for widget in library_dialog.findChildren(QPushButton)
                                    if widget.text().startswith("Guardar medio seleccionado"))
                        save.click()

                    drive_library(window, save_meme,
                                  lambda: until(lambda: window.jobs.cancel is None and len(list_entries()) == 1))

                    def reuse_meme():
                        library_dialog = app.activeModalWidget()
                        library_dialog.search.setText("precio")
                        library_dialog.use.click()

                    drive_library(window, reuse_meme, lambda: until(lambda: window.inspector.layer is not None))
                    self.assertIn("biblioteca", window.inspector.layer.path.parts)

                window.render(True)
                until(lambda: window.proxy is not None)
                self.assertAlmostEqual(tools.probe(window.proxy).duration, 2.4, delta=0.05)
                window.seek_timeline(1.65)
                self.assertAlmostEqual(window.timeline.time, 1.65, delta=0.02)
                window.select_clip(0)

                def adjust_clip():
                    dialog = app.activeModalWidget()
                    dialog.saturation.setValue(0)
                    dialog.transition.setCurrentIndex(dialog.transition.findData("fade"))
                    dialog.duration.setValue(0.2)
                    dialog.accept()

                QTimer.singleShot(0, adjust_clip)
                window.inspector.clip_adjustments.click()
                self.assertEqual(window.inspector.clips[0].look.saturation, 0)
                self.assertAlmostEqual(window.snapshot_edit().duration, 2.2, delta=0.02)
                previous = window.proxy
                window.render(True)
                until(lambda: window.proxy is not None and window.proxy != previous)
                self.assertAlmostEqual(tools.probe(window.proxy).duration, 2.2, delta=0.05)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_freeze_and_reverse_clip_use_persistent_derived_media(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio import ai_runtime
        from mi_video_studio.ui.derived_dialogs import FreezeDialog, ReverseDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e03-interfaz-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mkv"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", source])
            derived = root / ".derived"
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()

            def until(condition):
                timeout = time.monotonic() + 20
                while not condition() and time.monotonic() < timeout:
                    QTest.qWait(30)
                self.assertTrue(condition())

            try:
                with patch.object(ai_runtime, "derived_media_root", return_value=derived):
                    window.import_media([str(source)])
                    until(lambda: window.inspector.base is not None and window.jobs.cancel is None)

                    def accept_freeze(dialog):
                        dialog.moment.setValue(0.5)
                        dialog.duration.setValue(1.25)
                        self.assertIn("no tendrá sonido", dialog.summary.text())
                        self.assertIn("demás pistas", dialog.summary.text())
                        dialog.accept()
                        return QDialog.DialogCode.Accepted

                    with patch.object(FreezeDialog, "exec", accept_freeze):
                        window.freeze_clip()
                        until(lambda: window.jobs.cancel is None and len(window.inspector.clips) == 2)
                    clips = window.inspector.clips
                    self.assertTrue(clips[1].media.still)
                    self.assertEqual(clips[1].duration, 1.25)
                    self.assertEqual(clips[1].media.path.parent, derived.resolve())
                    self.assertEqual(window.inspector.clip_index, 1)
                    self.assertEqual(clips[0].media.path, source.resolve())

                    window.select_clip(0)

                    def accept_reverse(dialog):
                        dialog.audio.setCurrentIndex(dialog.audio.findData(True))
                        self.assertIn("audio del clip también se invertirá", dialog.summary.text())
                        dialog.audio.setCurrentIndex(dialog.audio.findData(False))
                        self.assertIn("no tendrá sonido", dialog.summary.text())
                        dialog.audio.setCurrentIndex(dialog.audio.findData(True))
                        dialog.accept()
                        return QDialog.DialogCode.Accepted

                    with patch.object(ReverseDialog, "exec", accept_reverse):
                        window.reverse_clip()
                        until(lambda: window.jobs.cancel is None
                              and window.inspector.clips[0].media.path != source.resolve())
                    reversed_clip = window.inspector.clips[0]
                    self.assertFalse(reversed_clip.media.still)
                    self.assertAlmostEqual(reversed_clip.duration, 2.0, delta=0.06)
                    self.assertEqual(reversed_clip.start, 0)
                    self.assertEqual(reversed_clip.media.path.parent, derived.resolve())
                    self.assertEqual(len(window.inspector.clips), 2)

                    window.project_menu.undo()
                    self.assertEqual(window.inspector.clips[0].media.path, source.resolve())
                    self.assertEqual(len(window.inspector.clips), 2)
                    window.project_menu.redo()
                    self.assertEqual(window.inspector.clips[0].media.path, reversed_clip.media.path)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_clip_effects_transition_and_layer_animation_controls(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.media import Media
        from mi_video_studio.overlay_geometry import OverlayAnimation
        from mi_video_studio.render import Edit, Overlay
        from mi_video_studio.sequence import ClipLook, VideoClip
        from mi_video_studio.ui.clip_dialog import ClipDialog
        from mi_video_studio.ui.inspector import Inspector

        app = QApplication.instance() or QApplication([])
        video = Media(Path("video.mp4"), 4, 160, 90, 30, True)
        clip = VideoClip(video, 0, 2, look=ClipLook(effect="blur", effect_intensity=70))
        edit = Edit.from_clips((clip,))
        dialog = ClipDialog(None, edit, 0, None, 0)
        self.assertGreaterEqual(dialog.transition.findData("slideleft"), 0)
        self.assertEqual(dialog.transition.itemText(dialog.transition.findData("slideleft")),
                         "Deslizar a la izquierda")
        self.assertEqual(dialog.effect.currentData(), "blur")
        self.assertEqual(dialog.effect_intensity.value(), 70)
        self.assertTrue(dialog.effect_intensity.isEnabled())
        dialog._reset()
        self.assertEqual(dialog._draft().look, ClipLook())
        self.assertFalse(dialog.effect_intensity.isEnabled())
        dialog.deleteLater()

        changes = []
        inspector = Inspector(lambda: changes.append("change"), lambda: None, lambda: None,
                              lambda *_: None, lambda *_: None)
        still = Media(Path("capa.png"), 0, 40, 40, 0, False, still=True)
        editor = Edit(video, 0, 2, overlay=Overlay(still, 0, 1))
        inspector.set_clips(editor.clips)
        inspector.set_layers(editor.overlays)
        inspector.set_audio_tracks(())
        inspector.layer_animation.setChecked(True)
        self.assertIsInstance(inspector.layers[0].animation, OverlayAnimation)
        self.assertFalse(inspector.animation_options.isHidden())
        self.assertTrue(changes)
        inspector.animate_x.setValue(80)
        self.assertEqual(inspector.layers[0].animation.x, 80)
        inspector.layer_animation.setChecked(False)
        self.assertIsNone(inspector.layers[0].animation)
        self.assertTrue(inspector.animation_options.isHidden())
        inspector.deleteLater()
        app.processEvents()

    def test_export_audio_dialog_and_separate_audio_action(self):
        from dataclasses import replace

        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

        from mi_video_studio.audio_tracks import AudioClip
        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.export_audio_dialog import ExportAudioDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        base = Media(Path("base.mp4"), 4, 160, 90, 30, False)
        tone = Media(Path("tono.wav"), 4, 0, 0, 0, True)
        edit = Edit(base, 0, 2).with_audio_tracks((AudioClip(tone, 0, 2, volume=30, name="Música"),))
        dialog = ExportAudioDialog(None, edit)
        labels = [dialog.source.itemText(index) for index in range(dialog.source.count())]
        self.assertEqual(labels, ["Mezcla completa", "Pista 1 · Música"])
        self.assertIn("limitador", dialog.explanation.text())
        dialog.source.setCurrentIndex(dialog.source.findData(0))
        self.assertIn("volumen", dialog.explanation.text())
        self.assertIn("fundidos", dialog.explanation.text())
        muted = edit.with_audio_tracks((replace(edit.sound, muted=True),))
        muted_dialog = ExportAudioDialog(None, muted)
        muted_dialog.source.setCurrentIndex(muted_dialog.source.findData(0))
        self.assertIn("silencio", muted_dialog.explanation.text())
        muted_dialog.deleteLater()
        dialog.first.setValue(0.5)
        dialog.last.setValue(1)
        dialog._refresh()
        self.assertTrue(dialog.valid)
        self.assertEqual(dialog.fragment(), (0.5, 1))
        dialog.accept()
        dialog.deleteLater()

        with TemporaryDirectory(prefix="mvs-e05-interfaz-") as directory:
            root = Path(directory).resolve()
            source = root / "clip.mkv"
            target = root / "salida.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=1",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", source])
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()

            def until(condition):
                timeout = time.monotonic() + 20
                while not condition() and time.monotonic() < timeout:
                    QTest.qWait(30)
                self.assertTrue(condition())

            try:
                window.import_media([str(source)])
                until(lambda: window.inspector.base is not None and window.jobs.cancel is None)

                def accept_export(audio_dialog):
                    self.assertEqual(audio_dialog.source.currentData(), "mix")
                    audio_dialog.first.setValue(0)
                    audio_dialog.last.setValue(0.5)
                    audio_dialog._refresh()
                    audio_dialog.accept()
                    return QDialog.DialogCode.Accepted

                with patch.object(ExportAudioDialog, "exec", accept_export), \
                        patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                    window.export_audio()
                    until(lambda: window.jobs.cancel is None and target.is_file())
                self.assertAlmostEqual(tools.probe(target).duration, 0.5, delta=0.03)
                self.assertEqual(window.inspector.clips[0].volume, 100)
                self.assertTrue(window.separate_clip_audio(0))
                self.assertEqual(window.inspector.clips[0].volume, 0)
                self.assertEqual(len(window.inspector.audio_tracks), 1)
                self.assertEqual(window.inspector.audio_tracks[0].clips[0].media.path, source.resolve())
                window.project_menu.undo()
                self.assertEqual(window.inspector.clips[0].volume, 100)
                self.assertEqual(len(window.inspector.audio_tracks), 0)
                window.project_menu.redo()
                self.assertEqual(window.inspector.clips[0].volume, 0)
                self.assertEqual(len(window.inspector.audio_tracks), 1)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_audio_mixer_meter_saturation_normalization_and_denoise_comparison(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.audio_tracks import AudioClip
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.audio_mixer import AudioMixer

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e06-interfaz-") as directory:
            root = Path(directory).resolve()
            base = root / "base.mp4"
            normal = root / "tono.wav"
            hot = root / "caliente.wav"
            silent = root / "silencio.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:d=1",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", base])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "sine=frequency=440:sample_rate=48000:duration=1",
                     "-af", "aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s16le", normal])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "sine=frequency=440:sample_rate=48000:duration=1",
                     "-af", "volume=20,aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s16le", hot])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "anullsrc=channel_layout=stereo:sample_rate=48000:d=1", "-c:a", "pcm_s16le", silent])
            base_media = tools.probe(base)

            def until(condition, timeout=12):
                deadline = time.monotonic() + timeout
                while not condition() and time.monotonic() < deadline:
                    QTest.qWait(30)
                self.assertTrue(condition())

            def open_mixer(media_path):
                edit = Edit(base_media, 0, 1, edge=0, fps=30,
                            sound=AudioClip(tools.probe(media_path), 0, 1))
                dialog = AudioMixer(None, tools, edit, 0)
                dialog.show()
                dialog.listen.output.setMuted(True)
                return dialog

            def close_mixer(dialog):
                dialog.reject()
                until(lambda: (dialog._meter_future is None or dialog._meter_future.done())
                      and dialog.listen.jobs.cancel is None)
                dialog.deleteLater()
                app.processEvents()

            dialog = open_mixer(normal)
            try:
                until(lambda: "dBFS" in dialog.meter_label.text())
                self.assertIn("LUFS", dialog.meter_label.text())
                self.assertIn("Sin saturación", dialog.warning_label.text())
                self.assertNotIn("inf", (dialog.meter_label.text() + dialog.warning_label.text()).lower())
                self.assertNotIn("nan", (dialog.meter_label.text() + dialog.warning_label.text()).lower())
                dialog.noise.setValue(60)
                self.assertEqual(dialog.edit.noise_reduction, 60)
                self.assertTrue(dialog.denoise_before.isEnabled())
                dialog.denoise_before.setChecked(True)
                self.assertEqual(dialog.listen.edit.noise_reduction, 0)
                self.assertEqual(dialog.edit.noise_reduction, 60)
                dialog.denoise_before.setChecked(False)
                self.assertEqual(dialog.listen.edit.noise_reduction, 60)
                dialog.normalize.setChecked(True)
                self.assertTrue(dialog.edit.normalize_audio)
                self.assertTrue(dialog.apply.isEnabled())
            finally:
                close_mixer(dialog)

            dialog = open_mixer(hot)
            try:
                until(lambda: "Posible saturación" in dialog.warning_label.text())
                self.assertNotIn("inf", dialog.warning_label.text().lower())
            finally:
                close_mixer(dialog)

            dialog = open_mixer(silent)
            try:
                until(lambda: "Sin señal" in dialog.meter_label.text())
                text = (dialog.meter_label.text() + " " + dialog.warning_label.text()).lower()
                self.assertNotIn("inf", text)
                self.assertNotIn("nan", text)
                self.assertIn("Sin saturación", dialog.warning_label.text())
            finally:
                close_mixer(dialog)

    def test_audio_mixer_ducking_controls_and_before_comparison(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.audio_tracks import AudioClip, AudioDucking
        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.audio_mixer import AudioMixer

        app = QApplication.instance() or QApplication([])
        video = Media(Path("video.mp4"), 3, 160, 90, 30, True)
        music = Media(Path("music.wav"), 3, 0, 0, 0, True)
        voice = Media(Path("voice.wav"), 1, 0, 0, 0, True)
        edit = Edit(video, 0, 3, edge=0, sound=AudioClip(music, 0, 3, name="Música"),
                    extra_audio=(AudioClip(voice, 1, 1, name="Voz"),))
        dialog = AudioMixer(None, None, edit, 0)
        self.assertTrue(dialog.ducking_enabled.isEnabled())
        self.assertIn("Sin atenuación", dialog.ducking_status.text())
        dialog.ducking_enabled.setChecked(True)
        dialog.ducking_voice.setCurrentIndex(dialog.ducking_voice.findData(1))
        dialog.ducking_target.setCurrentIndex(dialog.ducking_target.findData(0))
        dialog.ducking_intensity.setValue(75)
        dialog.ducking_attack.setValue(100)
        dialog.ducking_release.setValue(350)
        self.assertEqual(dialog.edit.ducking, AudioDucking(1, 0, 75, 100, 350))
        self.assertTrue(dialog.apply.isEnabled())
        self.assertIn("no se suma dos veces", dialog.ducking_status.text())
        dialog.ducking_before.setChecked(True)
        self.assertIsNone(dialog.listen.edit.ducking)
        self.assertEqual(dialog.edit.ducking, AudioDucking(1, 0, 75, 100, 350))
        dialog.ducking_before.setChecked(False)
        self.assertEqual(dialog.listen.edit.ducking, dialog.edit.ducking)
        dialog.ducking_voice.setCurrentIndex(dialog.ducking_voice.findData(0))
        dialog.ducking_target.setCurrentIndex(dialog.ducking_target.findData(0))
        self.assertIn("distintos", dialog.ducking_status.text())
        self.assertFalse(dialog.apply.isEnabled())
        dialog.reject()
        dialog.deleteLater()
        app.processEvents()

    def test_silence_dialog_detection_and_main_window_atomic_markers_undo(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio.audio_tracks import AudioClip
        from mi_video_studio.projects import Marker, Project
        from mi_video_studio.render import Edit
        from mi_video_studio.silence import apply_silence_removals, detect_silences
        from mi_video_studio.subtitles import Cue, Word
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.silence_dialog import RemoveSilencesDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e07-interfaz-") as directory:
            root = Path(directory).resolve()
            video, source = root / "base.mp4", root / "voz.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=4",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", video])
            capture([tools.ffmpeg, "-v", "error",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.8",
                     "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.2",
                     "-filter_complex",
                     "[0:a]aresample=48000,aformat=channel_layouts=stereo[a];"
                     "[1:a]aresample=48000,aformat=channel_layouts=stereo[b];"
                     "[2:a]aresample=48000,aformat=channel_layouts=stereo[c];"
                     "[a][b][c]concat=n=3:v=0:a=1[out]",
                     "-map", "[out]", "-c:a", "pcm_s16le", source])
            video_media, audio_media = tools.probe(video), tools.probe(source)
            cue = Cue(2.9, 3.4, "Después", (Word(2.9, 3.4, "Después"),))
            edit = Edit(video_media, 0, 4, edge=0, fps=30, sound=AudioClip(audio_media, 0, 4, name="Voz"),
                        cues=(cue,))
            markers = (Marker(1000, "Uno"), Marker(3000, "Dos"))
            dialog = RemoveSilencesDialog(None, tools, edit)
            dialog.show()

            def until(condition, timeout=12):
                deadline = time.monotonic() + timeout
                while not condition() and time.monotonic() < deadline:
                    QTest.qWait(30)
                self.assertTrue(condition())

            try:
                dialog._detect()
                until(lambda: dialog.jobs.cancel is None and dialog.table.rowCount() > 0)
                self.assertEqual(dialog.table.rowCount(), 1)
                self.assertIn("Margen de seguridad", dialog.summary.text())
                self.assertIn("Duración resultante", dialog.summary.text())
                self.assertTrue(dialog.apply.isEnabled())
                dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
                self.assertFalse(dialog.apply.isEnabled())
                self.assertIn("Marca al menos", dialog.status.text())
                dialog.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
                self.assertTrue(dialog.apply.isEnabled())
                candidate = dialog.result_edit
                self.assertLess(candidate.duration, edit.duration - 1.5)
            finally:
                dialog.reject()
                until(lambda: dialog.jobs.cancel is None)
                dialog.deleteLater()
                app.processEvents()

            project = Project((video_media, audio_media), edit, markers=markers)
            window = MainWindow()
            window.project_menu.checkpoints = root / "recovery"
            window.project_menu.checkpoint = root / "recovery" / "check.mvs"
            window.show()
            try:
                window.restore_project(project)

                def accept(dialog):
                    dialog.result_edit = apply_silence_removals(
                        edit, detect_silences(tools, edit, -45, 0.8, Event()), margin=0.08)
                    return QDialog.DialogCode.Accepted

                with patch.object(RemoveSilencesDialog, "exec", accept):
                    window.remove_silences()
                changed = window.project_snapshot()
                self.assertAlmostEqual(changed.edit.duration, candidate.duration, places=3)
                self.assertEqual(changed.markers, markers)
                self.assertNotEqual(changed.edit.cues, edit.cues)
                self.assertAlmostEqual(changed.edit.cues[0].start, candidate.cues[0].start, places=3)
                window.project_menu.undo()
                self.assertEqual(window.project_snapshot(), project)
                window.project_menu.redo()
                self.assertEqual(window.project_snapshot().edit.duration, changed.edit.duration)
                self.assertEqual(window.project_snapshot().markers, markers)
            finally:
                discard_and_close(window)
                app.processEvents()

    def test_brand_profile_editor_and_template_dialog_preview(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio import brand_profiles
        from mi_video_studio.brand_templates import BRAND_TEMPLATES
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.brand_templates_dialog import BrandProfileEditDialog, BrandTemplateDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e08-interfaz-") as directory:
            root = Path(directory).resolve()
            brand = root / ".brand"
            base, logo = root / "base.mp4", root / "logo.png"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", base])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=32x32",
                     "-frames:v", "1", logo])
            with patch.object(brand_profiles, "brand_root", return_value=brand):
                editor = BrandProfileEditDialog(None)
                editor.name.setText("Café Uno")
                editor.set_color("primary", "#123456")
                editor.style.setCurrentText("Editorial")
                self.assertEqual(editor.font.text(), "Georgia")
                editor.logo_source = logo
                editor.accept()
                self.assertIsNotNone(editor.profile)
                self.assertEqual((editor.profile.name, editor.profile.font, editor.profile.palette.primary),
                                 ("Café Uno", "Georgia", "#123456"))
                self.assertIsNotNone(editor.profile.logo)
                editor.deleteLater()
                app.processEvents()
                profiles = brand_profiles.list_profiles()
                self.assertEqual(len(profiles), 1)
                second = brand_profiles.new_profile("Estudio Dos", style="Clásico")
                brand_profiles.save_profile(second)
                edit = Edit(tools.probe(base), 0, 2, edge=360, fps=30)
                dialog = BrandTemplateDialog(None, tools, edit, duration=2)
                dialog.show()
                try:
                    self.assertEqual(dialog.profile_choice.count(), 2)
                    self.assertEqual(dialog.template_choice.count(), len(BRAND_TEMPLATES))
                    dialog.profile_choice.setCurrentIndex(
                        dialog.profile_choice.findData(editor.profile.identifier))
                    dialog.template_choice.setCurrentIndex(dialog.template_choice.findData("producto"))
                    self.assertEqual(dialog.result.titles[0].text, "Producto")
                    dialog.fields["product"].setText("Café molido")
                    self.assertEqual(dialog.result.titles[0].text, "Café molido")
                    self.assertIsNotNone(dialog.preview_edit)
                    self.assertTrue(any(layer.media.path == brand_profiles.logo_path(editor.profile)
                                        for layer in dialog.preview_edit.overlays))
                    self.assertIn("logo gestionado", dialog.summary.text())
                    dialog.template_choice.setCurrentIndex(dialog.template_choice.findData("descuento"))
                    self.assertIn("discount", dialog.fields)
                    self.assertIn("Etiqueta turquesa", [title.design for title in dialog.result.titles])
                    dialog.template_choice.setCurrentIndex(dialog.template_choice.findData("producto"))
                    self.assertEqual(dialog.fields["product"].text(), "Café molido")
                    dialog.profile_choice.setCurrentIndex(dialog.profile_choice.findData(second.identifier))
                    self.assertIsNone(dialog.result.logo)
                    self.assertIn("sin logo", dialog.summary.text())
                    self.assertTrue(dialog.confirm.isEnabled())
                finally:
                    dialog.reject()
                    deadline = time.monotonic() + 8
                    while (dialog.preview is not None and dialog.preview.jobs.cancel is not None
                           and time.monotonic() < deadline):
                        QTest.qWait(20)
                    dialog.deleteLater()
                    app.processEvents()

    def test_brand_template_inserts_titles_and_logo_atomically_with_undo(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from mi_video_studio import brand_profiles
        from mi_video_studio.brand_templates import build_brand_template
        from mi_video_studio.projects import Project
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.brand_templates_dialog import BrandTemplateDialog
        from mi_video_studio.ui.main_window import MainWindow
        from mi_video_studio.ui.title_dialog import TitleDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e08-insertar-") as directory:
            root = Path(directory).resolve()
            brand = root / ".brand"
            base, logo = root / "base.mp4", root / "logo.png"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", base])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=32x32",
                     "-frames:v", "1", logo])
            with patch.object(brand_profiles, "brand_root", return_value=brand):
                profile = brand_profiles.new_profile("Marca Prueba", logo=brand_profiles.store_logo(logo))
                brand_profiles.save_profile(profile)
                result = build_brand_template("producto", profile,
                                              {"product": "Café", "price": "$1.000", "action": "Pide ya"}, 2.0)
                source_media = tools.probe(base)
                edit = Edit(source_media, 0, 2, edge=0, fps=30)
                title_dialog = TitleDialog(None, (), 2, 0, tools=tools, edit=edit)

                def fake_brand_exec(dialog):
                    dialog.result, dialog.profile = result, profile
                    dialog.done(QDialog.DialogCode.Accepted)
                    return QDialog.DialogCode.Accepted

                with patch.object(BrandTemplateDialog, "exec", fake_brand_exec):
                    title_dialog._brand_template()
                self.assertEqual([title_dialog.table.item(row, 0).text()
                                  for row in range(title_dialog.table.rowCount())],
                                 [title.text for title in result.titles])
                title_dialog.accept()
                self.assertEqual([title.text for title in title_dialog.titles],
                                 [title.text for title in result.titles])
                self.assertEqual(len(title_dialog.brand_logos), 1)
                title_dialog.deleteLater()

                window = MainWindow()
                window.project_menu.checkpoints = root / "recovery"
                window.project_menu.checkpoint = root / "recovery" / "check.mvs"
                window.show()

                def fake_title_exec(dialog):
                    dialog.titles = result.titles
                    dialog.brand_logos = [(profile, result.logo)]
                    dialog.table.setCurrentCell(0, 0)
                    return QDialog.DialogCode.Accepted

                try:
                    window.restore_project(Project((source_media,), edit))
                    with patch.object(TitleDialog, "exec", fake_title_exec):
                        window.edit_titles()
                    changed = window.project_snapshot()
                    self.assertEqual(changed.edit.titles, result.titles)
                    self.assertIsNotNone(changed.edit.overlay)
                    self.assertEqual(changed.edit.overlay.media.path, brand_profiles.logo_path(profile).resolve())
                    self.assertIn(changed.edit.overlay.media.path, [item.path for item in changed.media])
                    window.project_menu.undo()
                    self.assertEqual(window.snapshot_edit().titles, ())
                    self.assertIsNone(window.snapshot_edit().overlay)
                    window.project_menu.redo()
                    self.assertEqual(window.snapshot_edit().titles, result.titles)
                    self.assertIsNotNone(window.snapshot_edit().overlay)
                finally:
                    discard_and_close(window)
                    QTest.qWait(50)
                    app.processEvents()

    def test_export_summary_shows_rescale_space_and_exclusive_quality_options(self):
        from types import SimpleNamespace

        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog

        from mi_video_studio.edit_settings import ExportOptions, H264Encoder, estimate_export_bytes
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.export_dialog import ExportSummaryDialog, size_text

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e09-interfaz-") as directory:
            root = Path(directory).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", source])
            media = tools.probe(source)
            edit = Edit(media, 0, 2, edge=0, fps=30, custom_width=1080, custom_height=1920)
            dialog = ExportSummaryDialog(None, edit, H264Encoder.CPU, tools)
            dialog.show()

            def wait_review():
                deadline = time.monotonic() + 10
                while dialog.jobs.cancel is not None and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertIsNone(dialog.jobs.cancel)

            try:
                wait_review()
                self.assertTrue(dialog.ready)
                self.assertIn("160 × 90", dialog.rescale.text())
                self.assertIn("1080 × 1920", dialog.rescale.text())
                self.assertIn("no añade detalle", dialog.rescale.text())
                self.assertFalse(dialog.confirm.isEnabled())
                self.assertEqual(dialog.export_options, ExportOptions())
                self.assertFalse(dialog.quality_value.isEnabled())
                self.assertFalse(dialog.bitrate.isEnabled())

                target = root / "exportar.mp4"
                with patch("mi_video_studio.ui.export_dialog.shutil.disk_usage",
                           return_value=SimpleNamespace(free=1000)), \
                        patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                    dialog._choose_target()
                    self.assertIn("No hay espacio libre suficiente", dialog.size_label.text())
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.rate_control.setCurrentIndex(dialog.rate_control.findData("bitrate"))
                    self.assertEqual(dialog.export_options.mode, "bitrate")
                    self.assertFalse(dialog.quality_value.isEnabled())
                    self.assertTrue(dialog.bitrate.isEnabled())
                    dialog.bitrate.setValue(4000)
                    self.assertEqual(dialog.export_options.bitrate_kbps, 4000)
                    self.assertIn("Estimación para bitrate fijo", dialog.size_label.text())
                    self.assertIn("No hay espacio libre suficiente", dialog.size_label.text())
                with patch("mi_video_studio.ui.export_dialog.shutil.disk_usage",
                           return_value=SimpleNamespace(free=10 * 1024 * 1024 * 1024)):
                    dialog._refresh_space()
                estimate = estimate_export_bytes(2, 4000, 160)
                self.assertIn(size_text(estimate), dialog.size_label.text())
                self.assertTrue(dialog.confirm.isEnabled())
                target.write_bytes(b"archivo anterior")
                dialog._refresh_space()
                self.assertIn("archivo anterior", dialog.size_label.text())

                dialog.rate_control.setCurrentIndex(dialog.rate_control.findData("quality"))
                self.assertEqual(dialog.export_options.mode, "quality")
                self.assertTrue(dialog.quality_value.isEnabled())
                self.assertFalse(dialog.bitrate.isEnabled())
                dialog.quality_value.setValue(18)
                self.assertEqual(dialog.export_options, ExportOptions("quality", crf=18))
                self.assertIn("Calidad variable", dialog.size_label.text())
                self.assertIn("depende del contenido", dialog.size_label.text())
                dialog.rate_control.setCurrentIndex(dialog.rate_control.findData("default"))
                self.assertFalse(dialog.quality_value.isEnabled())
                self.assertFalse(dialog.bitrate.isEnabled())
                self.assertEqual(dialog.export_options, ExportOptions())
            finally:
                dialog.reject()
                wait_review()
                dialog.deleteLater()
                app.processEvents()

    def test_inspector_custom_size_validates_odd_values_and_scales_preview(self):
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.media import Media
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.inspector import Inspector

        app = QApplication.instance() or QApplication([])
        media = Media(Path("video.mp4"), 2, 160, 90, 30, True)
        messages = []
        inspector = Inspector(lambda: None, lambda: None, lambda: None, lambda *_: None, lambda *_: None)
        inspector.validation_failed.connect(messages.append)
        editor = Edit(media, 0, 2, edge=0, fps=30, custom_width=1080, custom_height=1920)
        inspector.set_clips(editor.clips)
        inspector.set_canvas(editor)
        self.assertTrue(inspector.custom_size.isChecked())
        self.assertFalse(inspector.aspect.isEnabled())
        self.assertEqual(inspector.snapshot(()).dimensions(), (1080, 1920))
        preview = inspector.snapshot((), preview=True)
        self.assertEqual(preview.dimensions(), (360, 640))
        inspector.custom_width.setValue(1081)
        self.assertTrue(messages)
        self.assertEqual(inspector.custom_width.value(), 1080)
        self.assertEqual(inspector.snapshot(()).dimensions(), (1080, 1920))
        inspector.custom_size.setChecked(False)
        self.assertTrue(inspector.aspect.isEnabled())
        self.assertEqual(inspector.custom_size_values(), (0, 0))
        inspector.deleteLater()
        app.processEvents()

    def test_export_summary_reports_small_photo_scaling_without_promising_new_detail(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from mi_video_studio.edit_settings import H264Encoder
        from mi_video_studio.render import Edit
        from mi_video_studio.ui.export_dialog import ExportSummaryDialog

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-e09-foto-") as directory:
            root = Path(directory).resolve()
            photo = root / "foto pequena.png"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=green:s=160x90",
                     "-frames:v", "1", photo])
            media = tools.probe(photo)
            self.assertTrue(media.still)
            edit = Edit(media, 0, 2, edge=0, fps=30, custom_width=1080, custom_height=1920)
            dialog = ExportSummaryDialog(None, edit, H264Encoder.QUICK_SYNC, tools)
            dialog.show()

            def wait_review():
                deadline = time.monotonic() + 10
                while dialog.jobs.cancel is not None and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertIsNone(dialog.jobs.cancel)

            try:
                wait_review()
                self.assertTrue(dialog.ready)
                self.assertIn("160 × 90", dialog.rescale.text())
                self.assertIn("1080 × 1920", dialog.rescale.text())
                self.assertIn("Ampliar no añade detalle", dialog.rescale.text())
                self.assertEqual(dialog.quality_value.minimum(), 1)
                self.assertEqual(dialog.quality_value.value(), 23)
                self.assertIn("Quick Sync", dialog.quality_label.text())
                self.assertIn("no son equivalentes", dialog.quality_value.toolTip())
                dialog.rate_control.setCurrentIndex(dialog.rate_control.findData("quality"))
                dialog.quality_value.setValue(17)
                self.assertEqual(dialog.export_options.qsv_quality, 17)
                self.assertEqual(dialog.export_options.crf, 20)
            finally:
                dialog.reject()
                wait_review()
                dialog.deleteLater()
                app.processEvents()
