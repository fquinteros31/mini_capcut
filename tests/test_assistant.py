import json
import hashlib
import io
import os
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch
from zipfile import ZipFile

from mi_video_studio.assistant_plan import (PLAN_SCHEMA, AudioReviewRequired, bind_voice_selection, evaluate,
                                            model_context, parse_plan)
from mi_video_studio.audio_tracks import AudioPart
from mi_video_studio.local_assistant import MODELS, Ollama
from mi_video_studio.media import Cancelled, Media, MediaError, Tools, capture
from mi_video_studio.ollama_install import Release, install_release
try:
    from tests.qt_test_support import QtWindowTestCase
except ModuleNotFoundError:
    from qt_test_support import QtWindowTestCase
from mi_video_studio.overlay_geometry import OverlayLoop, overlay_span
from mi_video_studio.projects import Project
from mi_video_studio.render import AudioClip, Edit
from mi_video_studio.sequence import VideoClip
from mi_video_studio.subtitles import Cue
from mi_video_studio.trim import split_audio_at


def response(*steps):
    return json.dumps({"operaciones": steps, "pregunta": ""})


class AssistantPlanTests(unittest.TestCase):
    def setUp(self):
        video = Media(Path("base.mp4"), 8, 320, 180, 30, True)
        music = Media(Path("musica.wav"), 8, 0, 0, 0, True)
        self.project = Project((video, music), Edit(video, 0, 8, cues=(Cue(2, 3, "Prueba"),)))

    def test_assistant_can_propose_a_bounded_overlay_loop(self):
        source = Media(Path("capa.mp4"), 0.8, 320, 180, 30, True)
        project = replace(self.project, media=(*self.project.media, source))
        step = {"accion": "superponer", "medio": "M3", "inicio": 2, "duracion": 3.5, "ciclo": 0.6}
        result, _ = evaluate(project, parse_plan(response(step)))
        layer, = result.edit.overlays
        self.assertEqual(layer.loop, OverlayLoop(0.6))
        self.assertEqual(overlay_span(layer, result.edit.duration), 3.5)
        with self.assertRaisesRegex(MediaError, "Duración del ciclo"):
            evaluate(project, parse_plan(response(step | {"ciclo": 1})))

    def test_plan_changes_a_copy_and_compiles_editor_operations_in_order(self):
        plan = parse_plan(response(
            {"accion": "recortar", "inicio": 1, "fin": 6},
            {"accion": "superponer", "medio": "M1", "inicio": 1},
            {"accion": "posicionar_capa", "capa": 1, "x": 50, "escala": 25},
            {"accion": "agregar_audio", "medio": "M2", "inicio": 0, "duracion": 4},
            {"accion": "ajustar_audio", "pista": "musica", "volumen": 35, "entrada": 1},
            {"accion": "estilo_subtitulos", "estilo": "Minimalista", "altura": 35},
            {"accion": "exportar"},
        ))
        result, summary = evaluate(self.project, plan)
        self.assertEqual(self.project.edit.duration, 8)
        self.assertFalse(self.project.edit.overlays)
        self.assertEqual(result.edit.duration, 5)
        self.assertEqual((result.edit.overlays[0].x, result.edit.overlays[0].scale), (50, 25))
        self.assertEqual((result.edit.sound.volume, result.edit.sound.fade_in), (35, 1))
        self.assertEqual((result.edit.style, result.edit.caption_height, result.edit.cues[0].start),
                         ("Minimalista", 35, 1))
        self.assertEqual(len(summary), 7)
        self.assertTrue(plan.exports)

    def test_audio_adjustment_resets_only_the_explicit_fade(self):
        edit = replace(self.project.edit, sound=AudioClip(self.project.media[1], 0, 5, fade_in=4, fade_out=4))
        edit = split_audio_at(edit, 0, 2)
        project = replace(self.project, edit=edit)
        base = {"accion": "ajustar_audio", "pista": "musica"}
        result, _ = evaluate(project, parse_plan(response(base | {"volumen": 35})))
        self.assertEqual(result.edit.sound, replace(edit.sound, volume=35))
        for key, field, other in (("entrada", "fade_in", "fade_out"), ("salida", "fade_out", "fade_in")):
            result, _ = evaluate(project, parse_plan(response(base | {key: 0.5, "clip": 1})))
            self.assertEqual(getattr(result.edit.sound, field), 0.5)
            self.assertIsNone(getattr(result.edit.sound, f"{field}_phase"))
            self.assertEqual(getattr(result.edit.sound, f"{other}_phase"), getattr(edit.sound, f"{other}_phase"))
            self.assertEqual(result.edit.sound.following_clips, edit.sound.following_clips)

    def test_audio_part_requires_a_target_and_respects_selection_and_lock(self):
        music = self.project.media[1]
        track = AudioClip(music, 0, 2, name="Narración", following_clips=(AudioPart(music, 4, 2, fade_out=0.5),))
        project = replace(self.project, edit=self.project.edit.with_audio_tracks((track,)))
        step = {"accion": "ajustar_audio", "pista": "musica", "origen": 1, "entrada": 0.5, "volumen": 60}
        plan = parse_plan(response(step))
        with self.assertRaisesRegex(AudioReviewRequired, "Narración.*2 segmentos"):
            evaluate(project, plan)
        context = model_context(project, None, 4, block=("audio", 1))
        self.assertEqual(context["pistas_de_audio"][0]["segmentos"][1], {"clip": 2, "inicio": 4, "fin": 6})
        selection = context["bloque_seleccionado"]
        result, summary = evaluate(project, plan, selected_audio=(selection["audio"], selection["clip"]))
        changed = result.edit.sound
        self.assertEqual(changed.volume, 60)
        self.assertEqual(changed.clips[0], track.clips[0])
        self.assertEqual(changed.clips[1], replace(track.clips[1], source_start=1, fade_in=0.5))
        for text in ("Volumen de pista 100 % → 60 %", "Segmento 2", "Origen en el archivo 0 s → 1 s"):
            self.assertIn(text, summary[0])
        explicit = parse_plan(response(step | {"clip": 1}))
        self.assertEqual(evaluate(project, explicit, selected_audio=(1, 2), prefer_selection=True)[0], result)
        locked = replace(project, edit=project.edit.with_audio_tracks((replace(track, locked=True),)))
        with self.assertRaisesRegex(AudioReviewRequired, "Narración.*bloqueada"):
            evaluate(locked, explicit)
        with self.assertRaisesRegex(AudioReviewRequired, "recorte cambia la selección"):
            evaluate(project, parse_plan(response({"accion": "recortar", "inicio": 3, "fin": 8}, step)),
                     selected_audio=(1, 2))

    def test_review_reports_moved_video_and_replaced_cues(self):
        video, _ = self.project.media
        clips = (VideoClip(video, 0, 4), VideoClip(video, 4, 8))
        edit = self.project.edit.with_clips(clips)
        project = replace(self.project, edit=edit)
        trim = {"accion": "recortar", "inicio": 1, "fin": 8}
        captions = {"accion": "generar_subtitulos"}
        _, summary = evaluate(project, parse_plan(response(trim, captions)))
        self.assertIn("Clip de video 2 · base.mp4 00:00:04.000–00:00:08.000 → 00:00:03.000–00:00:07.000", summary[0])
        self.assertIn("Se reemplaza 1 fila de subtítulos de 00:00:01.000–00:00:02.000", summary[1])

    def test_cancelled_or_invalid_later_step_does_not_modify_project(self):
        project = self.project
        trim = {"accion": "recortar", "inicio": 1, "fin": 8}
        broken = {"accion": "posicionar_capa", "capa": 1, "x": 50}
        with self.assertRaisesRegex(MediaError, "Capa 1"):
            evaluate(project, parse_plan(response(trim, broken)))
        cancel = Event()
        with self.assertRaises(Cancelled):
            evaluate(project, parse_plan(response(trim)), cancel=cancel, progress=lambda _: cancel.set())
        self.assertEqual(project.edit.duration, 8)
        self.assertEqual(project.edit.cues, (Cue(2, 3, "Prueba"),))

    def test_rejects_unknown_actions_paths_parameters_and_invalid_ranges(self):
        for step in ({"accion": "comando", "comando": "dir"},
                     {"accion": "exportar", "archivo": "original.mp4"},
                     {"accion": "recortar", "inicio": False, "fin": 3},
                     {"accion": "recortar", "inicio": float("nan"), "fin": 3}):
            with self.subTest(step=step), self.assertRaises(MediaError):
                parse_plan(response(step))
        for step in ({"accion": "superponer", "medio": "C:/video.mp4"},
                     {"accion": "superponer", "medio": "M9"},
                     {"accion": "recortar", "inicio": 5, "fin": 3},
                     {"accion": "estilo_subtitulos", "altura": 500}):
            with self.subTest(step=step), self.assertRaises(MediaError):
                evaluate(self.project, parse_plan(response(step)))
        with self.assertRaises(MediaError):
            parse_plan('{"operaciones":[{"accion":"exportar"}],"pregunta":"¿Qué destino?"}')
        guide = parse_plan('{"operaciones":[],"pregunta":"Pulsa Mover subtítulos en el monitor."}')
        self.assertFalse(guide.operations)
        self.assertIn("Mover subtítulos", guide.question)

    def test_ai_operations_are_proposed_without_running_models(self):
        plan = parse_plan(response({"accion": "quitar_fondo", "medio": "M1"},
                                   {"accion": "generar_subtitulos", "modelo": "tiny", "idioma": "es"}))
        draft, _ = evaluate(self.project, plan)
        self.assertEqual(len(draft.edit.overlays), 1)
        self.assertEqual(draft.edit.cues, self.project.edit.cues)
        self.assertTrue(plan.needs_ai)

    def test_plan_can_propose_subtitles_from_a_named_audio_track(self):
        plan = parse_plan(response({"accion": "agregar_audio", "medio": "M2"},
                                   {"accion": "generar_subtitulos", "fuente": "pista", "audio": 1}))
        draft, summary = evaluate(self.project, plan)
        self.assertEqual(draft.edit.audio_tracks[0].media, self.project.media[1])
        self.assertIn("Pista 1", summary[1])
        invalid = parse_plan(response({"accion": "generar_subtitulos", "fuente": "pista", "audio": 2}))
        with self.assertRaises(MediaError):
            evaluate(draft, invalid)

    def test_explicit_voice_selection_uses_the_selected_track(self):
        add = {"accion": "agregar_audio", "medio": "M2"}
        project, _ = evaluate(self.project, parse_plan(response(add, add)))
        instruction = "Genera subtítulos de esta pista"
        context = model_context(project, None, 1, instruction, block=("audio", 1))
        proposal = parse_plan(response({"accion": "generar_subtitulos", "audio": 1}))
        plan = bind_voice_selection(proposal, instruction, context["bloque_seleccionado"])
        self.assertEqual(plan.operations[0]["audio"], 2)
        self.assertIn("Pista 2", evaluate(project, plan)[1][0])
        self.assertTrue(bind_voice_selection(proposal, instruction, None).question)
        self.assertEqual(bind_voice_selection(proposal, "Usa la pista 1", None), proposal)

    def test_ollama_uses_local_generation_with_schema_and_rejects_cloud(self):
        calls = []
        remote = [False]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def packet(self, data):
                records = data if isinstance(data, list) else [data]
                payload = b"".join(json.dumps(item).encode() + b"\n" for item in records)
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self.packet({"version": "0.40.22"} if self.path == "/api/version"
                            else {"models": [{"name": "qwen3:4b", "size": 2500000000}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, payload))
                if self.path == "/api/show":
                    self.packet({"remote_host": "cloud" if remote[0] else "", "details": {"format": "gguf"},
                                 "model_info": {"general.architecture": "qwen3"}})
                else:
                    self.packet([{"response": '{"operaciones":', "done": False},
                                 {"response": '[{"accion":"exportar"}],"pregunta":""}', "done": True}])

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                engine = Ollama()
                engine.port = server.server_port
                self.assertTrue(parse_plan(engine.generate("qwen3:4b", "Sistema", "Exporta",
                                                           PLAN_SCHEMA, Event())).exports)
                self.assertEqual(calls[-1][0], "/api/generate")
                self.assertEqual(calls[-1][1]["format"], PLAN_SCHEMA)
                self.assertFalse(calls[-1][1]["think"])
                remote[0] = True
                with self.assertRaisesRegex(MediaError, "local GGUF"):
                    engine.generate("qwen3:4b", "Sistema", "Exporta", PLAN_SCHEMA, Event())
                self.assertEqual(calls[-1][0], "/api/show")
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(os.name == "nt", "El instalador portable administrado está previsto para Windows")
    def test_portable_install_uses_the_checksum_and_protects_the_active_copy(self):
        def archive(members):
            stream = io.BytesIO()
            with ZipFile(stream, "w") as saved:
                for name, data in members.items():
                    saved.writestr(name, data)
            return stream.getvalue()

        def install(blob, checksum):
            release = Release("v0.40.22", len(blob), checksum, "https://example.invalid/ollama.zip")
            with patch("mi_video_studio.ollama_install.urlopen", return_value=io.BytesIO(blob)):
                install_release(release, Event(), lambda _: None, lambda _: None)

        with TemporaryDirectory(prefix="mvs-ollama-package-") as folder:
            root = Path(folder)
            active = root / "engine" / "ollama.exe"
            active.parent.mkdir()
            active.write_bytes(b"previous")
            with patch("mi_video_studio.ollama_install.managed_root", return_value=root), \
                    patch("mi_video_studio.ollama_install.capture", return_value="ollama test"):
                good = archive({"ollama.exe": b"verified"})
                with self.assertRaisesRegex(MediaError, "SHA-256"):
                    install(good, "0" * 64)
                self.assertEqual(active.read_bytes(), b"previous")
                traversal = archive({"../outside.exe": b"blocked", "ollama.exe": b"invalid"})
                with self.assertRaisesRegex(MediaError, "ruta no permitida"):
                    install(traversal, hashlib.sha256(traversal).hexdigest())
                self.assertEqual(active.read_bytes(), b"previous")
                install(good, hashlib.sha256(good).hexdigest())
                self.assertEqual(active.read_bytes(), b"verified")
                self.assertEqual((active.parent / "mvs-version.txt").read_text(), "v0.40.22")


@unittest.skipUnless(os.getenv("MVS_TEST_UI") == "1", "Prueba gráfica opcional con MVS_TEST_UI=1")
class AssistantInterfaceTests(QtWindowTestCase):
    def test_preview_confirm_and_undo_with_a_real_video(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.ui.assistant_dialog import AssistantDialog
        from mi_video_studio.ui.main_window import MainWindow

        class Engine:
            name = "Motor de prueba"
            models = MODELS
            attempts = 0

            def status(self, cancel, *, start=True):
                return "1", {MODELS[0].name: {"size": 2500000000}}

            def generate(self, model, system, prompt, schema, cancel):
                if "respuesta" in schema.get("properties", {}):
                    assert "Mover subtítulos" in system
                    return '{"respuesta":"Pulsa Mover subtítulos en el monitor."}'
                self.attempts += 1
                if self.attempts == 1:
                    return response({"accion": "recortar", "inicio": 0, "fin": 30})
                if self.attempts == 2:
                    assert "validacion_anterior" in json.loads(prompt)
                return response({"accion": "recortar", "inicio": 0, "fin": 1},
                                {"accion": "ajustar_audio", "pista": "video", "volumen": 35})

            def stop(self):
                pass

        app = QApplication.instance() or QApplication([])
        tools = Tools.detect()
        with TemporaryDirectory(prefix="mvs-asistente-") as folder:
            root = Path(folder).resolve()
            source = root / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-c:v", "libx264", source])
            media = tools.probe(source)
            window = MainWindow()
            window.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            window.project_menu.checkpoint = root / "recovery.mvs"
            window.assistant_engines["Ollama"] = Engine()
            window.show()
            window.restore_project(Project((media,), Edit(media, 0, 2, edge=0)))
            dialog = AssistantDialog(window)
            dialog.show()

            def wait():
                deadline = time.monotonic() + 15
                while dialog.jobs.cancel is not None and time.monotonic() < deadline:
                    QTest.qWait(25)
                self.assertIsNone(dialog.jobs.cancel, dialog.status.text())

            try:
                QTest.qWait(60)
                wait()
                self.assertFalse(dialog.enabled.isChecked())
                self.assertTrue(dialog.instruction.isEnabled())
                dialog.instruction.setPlainText("Conserva el primer segundo y baja el volumen al 35%.")
                self.assertFalse(dialog.propose.isEnabled())
                self.assertIn("Activar asistente local", dialog.edit_hint.text())
                dialog.enabled.click()
                dialog.instruction.setPlainText("¿Cómo subo los subtítulos?")
                dialog.help.click()
                wait()
                self.assertIn("Mover subtítulos", dialog.review.toPlainText())
                self.assertFalse(dialog.apply.isEnabled())
                dialog.instruction.setPlainText("Conserva el primer segundo y baja el volumen al 35%.")
                dialog.propose.click()
                wait()
                self.assertTrue(dialog.apply.isEnabled(), dialog.status.text())
                self.assertTrue(dialog.image.isVisible())
                self.assertEqual(window.assistant_engines["Ollama"].attempts, 2)
                self.assertEqual(window.snapshot_edit().duration, 2)
                self.assertIn("Volumen 100 % → 35 %", dialog.review.toPlainText())
                project = window.project_snapshot()
                changed = replace(project, edit=replace(project.edit, volume=70))
                with patch.object(window, "project_snapshot", side_effect=[project, changed]):
                    dialog.apply.click()
                    wait()
                self.assertIn("cambió durante", dialog.status.text())
                self.assertFalse(dialog.apply.isEnabled())
                self.assertEqual(window.snapshot_edit().duration, 2)
                dialog.propose.click()
                wait()
                with patch.object(window, "project_snapshot", return_value=changed):
                    dialog.apply.click()
                self.assertIn("proyecto cambió", dialog.status.text())
                self.assertFalse(dialog.apply.isEnabled())
                dialog.propose.click()
                wait()
                dialog.apply.click()
                wait()
                self.assertEqual(window.snapshot_edit().duration, 1)
                self.assertEqual(window.snapshot_edit().volume, 35)
                window.project_menu.undo()
                self.assertEqual(window.snapshot_edit().duration, 2)
                self.assertEqual(window.snapshot_edit().volume, 100)
                with patch.object(window.assistant_engines["Ollama"], "generate", side_effect=MediaError("Motor no disponible")):
                    dialog.propose.click()
                    wait()
                self.assertIn("Motor no disponible", dialog.status.text())
                self.assertFalse(dialog.apply.isEnabled())
            finally:
                dialog.close()
                with patch.object(window.project_menu, "ask_pending_changes",
                                  return_value=QMessageBox.StandardButton.Discard):
                    window.close()
                    deadline = time.monotonic() + 5
                    while window.isVisible() and time.monotonic() < deadline:
                        QTest.qWait(20)
                    self.assertFalse(window.isVisible())
                app.processEvents()

    def test_ollama_install_button_shows_size_and_requires_confirmation(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from mi_video_studio.ui.assistant_dialog import AssistantDialog
        from mi_video_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        with patch.object(Ollama, "status", return_value=("", {})), \
                patch("mi_video_studio.ui.assistant_dialog.latest_release",
                      return_value=Release("v0.40.22", 1770695005, "0" * 64, "https://example.invalid")) as metadata, \
                patch("mi_video_studio.ui.assistant_dialog.install_release") as install, \
                patch("mi_video_studio.ui.assistant_dialog.QMessageBox.question",
                      return_value=QMessageBox.StandardButton.No) as consent:
            dialog = AssistantDialog(window)
            dialog.show()

            def wait():
                deadline = time.monotonic() + 5
                QTest.qWait(30)
                while dialog.jobs.cancel is not None and time.monotonic() < deadline:
                    QTest.qWait(20)
                self.assertIsNone(dialog.jobs.cancel)

            try:
                wait()
                self.assertTrue(dialog.install.isEnabled())
                self.assertIsNone(dialog.release)
                dialog.install.click()
                wait()
                metadata.assert_called_once()
                consent.assert_called_once()
                self.assertIn("1.77 GB", consent.call_args.args[2])
                install.assert_not_called()
                self.assertTrue(dialog.official.isEnabled())
            finally:
                dialog.close()
                window.close()
                app.processEvents()
