import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio import diagnostics
from mi_video_studio.diagnostics import (DiagnosticCheck, DiagnosticReport, DiagnosticSamples, run_diagnostics)
from mi_video_studio.media import Cancelled, Media, MediaError, Tools
from mi_video_studio.subtitles import Cue


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="mvs-diagnostico-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        diagnostics.close_logging()
        self.addCleanup(diagnostics.close_logging)

    def fake_tools(self):
        return Tools(self.root / "ffmpeg.exe", self.root / "ffprobe.exe")

    def test_ffmpeg_without_ass_and_missing_model_are_reported_with_repairs(self):
        log_dir = self.root / "logs"
        components = self.root / "components"
        captured = []

        def capture(args, *unused, **options):
            captured.append(tuple(args))
            if len(args) > 1 and args[1] == "-version":
                return "ffmpeg version 9.1 Copyright (c) ejemplo\n"
            return ""

        media = Media(self.root / "cpu.mp4", 0.25, 160, 90, 24, True)
        with (patch.object(diagnostics, "components_root", return_value=components),
              patch.object(diagnostics, "capture", side_effect=capture),
              patch.object(Tools, "verify", return_value=False) as verify,
              patch.object(Tools, "probe", return_value=media),
              patch.object(diagnostics, "quick_sync_available", return_value=True) as quick_sync,
              patch.object(diagnostics, "ai_available", return_value=True),
              patch.object(diagnostics, "verify_ai", return_value="Faster Whisper 1.2.1") as verify_ai,
              patch.object(diagnostics, "check_model",
                           side_effect=[MediaError("Faltan archivos completos de Whisper Small."),
                                         *[self.root / "m"] * 4]) as check_model):
            self.assertEqual(diagnostics.configure_logging(log_dir), log_dir / "mi-video-studio.log")
            diagnostics.record_event("Exportación", 1.5, "error",
                                     r"No se pudo abrir C:\Users\Ana\privado.mp4")
            report = run_diagnostics(self.fake_tools())

        verify.assert_called_once()
        quick_sync.assert_called_once()
        verify_ai.assert_called_once()
        self.assertEqual(check_model.call_count, len(diagnostics.MODEL_SPECS))
        checks = {check.name: check for check in report.checks}
        self.assertEqual(len(report.checks), 13)
        self.assertEqual(checks["FFmpeg y FFprobe"].status, "warn")
        self.assertIn("falta el filtro ASS", checks["FFmpeg y FFprobe"].detail)
        self.assertEqual(checks["Codificación CPU"].status, "ok")
        self.assertEqual(checks["Intel Quick Sync"].status, "ok")
        self.assertEqual(checks["Motor de IA local"].status, "ok")
        self.assertEqual(checks["Whisper Small"].status, "error")
        self.assertIn("Faltan archivos completos", checks["Whisper Small"].detail)
        for name in ("Whisper Base", "Whisper Tiny", "Whisper Medium", "PP-HumanSeg"):
            self.assertEqual(checks[name].status, "ok")
        for name in ("Prueba de voz", "Alineación", "Prueba de fondo", "Prueba de exportación"):
            self.assertEqual(checks[name].status, "untested")
            self.assertIn("Sin probar", checks[name].detail)

        self.assertIn("Registro local activo.", report.log_status)
        self.assertTrue(report.recent_errors)
        self.assertIn("<ruta>", report.recent_errors[0])
        self.assertNotIn("C:\\Users\\Ana", report.recent_errors[0])
        self.assertNotIn("C:/Users/Ana", diagnostics.sanitize_shareable("Error en C:/Users/Ana/video.mp4"))
        self.assertNotIn("C:\\Users\\Ana Pérez", diagnostics.sanitize_shareable(
            "Error en C:\\Users\\Ana Pérez\\video.mp4"))
        repairs = "\n".join(report.repairs)
        self.assertIn("filtro ASS", repairs)
        self.assertIn("Whisper Small", repairs)
        text = report.as_text()
        self.assertIn("INFORME DE DIAGNÓSTICO", text)
        self.assertIn("SISTEMA", text)
        self.assertIn("Memoria:", text)
        self.assertIn("Espacio en disco:", text)
        self.assertIn("PySide6:", text)
        self.assertIn("Sin probar", text)
        self.assertIn("ACCIONES DE REPARACIÓN", text)
        self.assertNotIn("C:\\Users\\Ana", text)
        self.assertTrue(any("-f" in item and "lavfi" in item for item in captured))

    def test_rotating_log_bounds_detail_sanitizes_paths_and_reports_unwritable_folder(self):
        log_dir = self.root / "logs"
        target = diagnostics.configure_logging(log_dir, max_bytes=320, backup_count=2)
        self.assertEqual(target, log_dir / "mi-video-studio.log")
        try:
            for index in range(10):
                detail = "Detalle " + "x" * 500 + r" C:\Users\Ana\Documents\privado.txt"
                diagnostics.record_event("Fase con ruta C:\\Users\\Ana\\x", 0.123456, "error" if index == 9 else "ok",
                                         detail)
            self.assertEqual(diagnostics.log_status(), "Registro local activo.")
            files = sorted(log_dir.glob("mi-video-studio.log*"))
            self.assertGreaterEqual(len(files), 2)
            self.assertLessEqual(len(files), 4)
            events = []
            for path in files:
                self.assertLessEqual(path.stat().st_size, 700)
                for line in path.read_text(encoding="utf-8").splitlines():
                    event = json.loads(line)
                    events.append(event)
                    self.assertLessEqual(len(event["detail"]), diagnostics.MAX_DETAIL)
                    self.assertLessEqual(len(event["phase"]), 80)
                    self.assertNotIn("C:\\Users\\Ana", line)
                    self.assertNotIn("privado.txt", line)
            self.assertTrue(any(event["result"] == "error" for event in events))
            recent = diagnostics.recent_errors()
            self.assertTrue(recent)
            self.assertIn("error", recent[0])
            self.assertNotIn("C:\\Users\\Ana", "\n".join(recent))
        finally:
            diagnostics.close_logging()
        self.assertEqual(diagnostics.log_status(), "Registro local sin configurar en esta sesión.")

        blocker = self.root / "archivo-sin-carpeta"
        blocker.write_text("no es una carpeta", encoding="utf-8")
        self.assertIsNone(diagnostics.configure_logging(blocker / "logs"))
        self.assertIn("no disponible", diagnostics.log_status())
        diagnostics.record_event("prueba", 1, "error", "detalle")
        report = DiagnosticReport("2026-01-01T00:00:00", (("Python", "3.12"),), diagnostics.log_status(),
                                  (DiagnosticCheck("FFmpeg y FFprobe", "error", "No detectados."),), (),
                                  diagnostics._repair_actions(()))
        self.assertIn("permisos de escritura", "\n".join(report.repairs))
        diagnostics.close_logging()
        self.assertEqual(diagnostics.log_status(), "Registro local sin configurar en esta sesión.")

    def test_damaged_preferences_reset_requires_verified_backup(self):
        from PySide6.QtCore import QSettings

        profile = self.root / "perfil"
        settings_path = profile / ".components" / "settings.ini"
        settings_path.parent.mkdir(parents=True)
        damaged = b"[General]\nrota=\x00\xff\xfe\n[incompleta"
        settings_path.write_bytes(damaged)
        backup = diagnostics.reset_preferences(settings_path)
        self.assertEqual(backup.parent, profile / ".cache" / "preferences-backups")
        self.assertEqual(backup.read_bytes(), damaged)
        self.assertEqual(settings_path.read_bytes(), b"")
        settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
        self.assertEqual(settings.status(), QSettings.Status.NoError)
        self.assertEqual(settings.allKeys(), [])

        missing = self.root / "no-existe.ini"
        with self.assertRaises(FileNotFoundError):
            diagnostics.reset_preferences(missing)
        self.assertFalse(missing.exists())

        second = profile / ".components" / "segunda.ini"
        second.write_bytes(b"[rota]\x00sin cerrar")
        with patch("mi_video_studio.diagnostics.shutil.copy2", side_effect=OSError("sin escritura")):
            with self.assertRaisesRegex(OSError, "sin escritura"):
                diagnostics.reset_preferences(second)
        self.assertEqual(second.read_bytes(), b"[rota]\x00sin cerrar")

        def incorrect_copy(source, target):
            Path(target).write_bytes(b"otro contenido")

        with patch("mi_video_studio.diagnostics.shutil.copy2", side_effect=incorrect_copy):
            with self.assertRaisesRegex(OSError, "no coincide"):
                diagnostics.reset_preferences(second)
        self.assertEqual(second.read_bytes(), b"[rota]\x00sin cerrar")
        self.assertEqual(len(list((profile / ".cache" / "preferences-backups").iterdir())), 1)

    def test_diagnostic_cancel_before_start_and_from_progress(self):
        cancel = Event()
        cancel.set()
        with patch.object(diagnostics, "_ffmpeg_check", side_effect=AssertionError("No debe iniciar")):
            with self.assertRaises(Cancelled):
                run_diagnostics(self.fake_tools(), cancel=cancel)

        cancel.clear()
        updates = []

        def progress(value):
            updates.append(value)
            cancel.set()

        with (patch.object(diagnostics, "_ffmpeg_check",
                           return_value=DiagnosticCheck("FFmpeg y FFprobe", "ok", "correcto")),
              patch.object(diagnostics, "_cpu_encode_check",
                           return_value=DiagnosticCheck("Codificación CPU", "ok", "correcto"))):
            with self.assertRaises(Cancelled):
                run_diagnostics(self.fake_tools(), cancel=cancel, progress=progress)
        self.assertTrue(updates)
        self.assertLess(updates[0], 100)

    def test_extended_tests_require_available_authorized_samples_and_hide_paths(self):
        fake_tools = self.fake_tools()
        media = Media(self.root / "muestra.mp4", 2.0, 320, 180, 30, True)
        basic_checks = {
            "_ffmpeg_check": DiagnosticCheck("FFmpeg y FFprobe", "ok", "FFmpeg listo."),
            "_cpu_encode_check": DiagnosticCheck("Codificación CPU", "ok", "CPU lista."),
            "_quick_sync_check": DiagnosticCheck("Intel Quick Sync", "untested", "Sin probar: FFmpeg no disponible."),
            "_ai_check": DiagnosticCheck("Motor de IA local", "ok", "IA lista."),
            "_model_check": DiagnosticCheck("Modelo", "ok", "Modelo verificado."),
        }

        with patch.object(diagnostics, "_ffmpeg_check", return_value=basic_checks["_ffmpeg_check"]), \
                patch.object(diagnostics, "_cpu_encode_check", return_value=basic_checks["_cpu_encode_check"]), \
                patch.object(diagnostics, "_quick_sync_check", return_value=basic_checks["_quick_sync_check"]), \
                patch.object(diagnostics, "_ai_check", return_value=basic_checks["_ai_check"]), \
                patch.object(diagnostics, "_model_check", return_value=basic_checks["_model_check"]), \
                patch.object(diagnostics, "subtitles_from_audio") as speech, \
                patch.object(diagnostics, "preview_background") as background, \
                patch.object(diagnostics, "export_mp4") as export:
            report = run_diagnostics(fake_tools)
            self.assertEqual({check.name: check.status for check in report.checks}[
                                 "Prueba de voz"], "untested")
            for name in ("Prueba de voz", "Alineación", "Prueba de fondo", "Prueba de exportación"):
                check = next(check for check in report.checks if check.name == name)
                self.assertEqual(check.status, "untested")
                self.assertIn("Sin probar", check.detail)
            speech.assert_not_called()
            background.assert_not_called()
            export.assert_not_called()

            missing = DiagnosticSamples(speech=self.root / "no-existe.mp4")
            report = run_diagnostics(fake_tools, samples=missing)
            self.assertFalse(any(check.name == "Prueba de voz" and check.status != "untested"
                                 for check in report.checks))
            speech.assert_not_called()

        speech = self.root / "voz-autorizada.mp4"
        background = self.root / "fondo-autorizado.mp4"
        export_sample = self.root / "salida-autorizada.png"
        for sample in (speech, background, export_sample):
            sample.write_bytes(b"muestra de prueba")
        samples = DiagnosticSamples(speech=speech, background=background, export=export_sample)
        cues = (Cue(0.0, 1.0, "Hola mundo"),)
        matte = Media(self.root / "fondo.webm", 1.0, 160, 90, 24, False, alpha=True)
        with patch.object(diagnostics, "_ffmpeg_check", return_value=basic_checks["_ffmpeg_check"]), \
                patch.object(diagnostics, "_cpu_encode_check", return_value=basic_checks["_cpu_encode_check"]), \
                patch.object(diagnostics, "_quick_sync_check", return_value=basic_checks["_quick_sync_check"]), \
                patch.object(diagnostics, "_ai_check", return_value=basic_checks["_ai_check"]), \
                patch.object(diagnostics, "_model_check", return_value=basic_checks["_model_check"]), \
                patch.object(Tools, "probe", return_value=media), \
                patch.object(diagnostics, "capture", return_value=""), \
                patch.object(diagnostics, "subtitles_from_audio", side_effect=[(cues, ""), (cues, "")]) as speech_run, \
                patch.object(diagnostics, "preview_background", return_value=matte) as background_run, \
                patch.object(diagnostics, "export_mp4", return_value=self.root / "exportado.mp4") as export_run:
            report = run_diagnostics(fake_tools, samples=samples)
        statuses = {check.name: check.status for check in report.checks}
        self.assertEqual({name: statuses[name] for name in
                          ("Prueba de voz", "Alineación", "Prueba de fondo", "Prueba de exportación")},
                         {name: "ok" for name in ("Prueba de voz", "Alineación", "Prueba de fondo",
                                                  "Prueba de exportación")})
        self.assertEqual(speech_run.call_count, 2)
        self.assertEqual(speech_run.call_args_list[1].kwargs["transcript"], "Hola mundo")
        background_run.assert_called_once()
        export_run.assert_called_once()
        text = report.as_text()
        for sample in samples.speech, samples.background, samples.export:
            self.assertNotIn(sample.name, text)
            self.assertNotIn(str(sample), text)

    def test_audio_only_voice_sample_is_prepared_in_a_temporary_video(self):
        speech = self.root / "voz.wav"
        speech.write_bytes(b"wav de prueba")
        audio = Media(speech, 2.0, 0, 0, 0, True)
        video = Media(self.root / "temporal.mp4", 2.0, 320, 180, 24, True)
        cues = (Cue(0.0, 1.0, "Hola mundo"),)
        with patch.object(Tools, "probe", side_effect=[audio, video]), \
                patch.object(diagnostics, "capture") as capture, \
                patch.object(diagnostics, "subtitles_from_audio", side_effect=[(cues, ""), (cues, "")]) as run:
            voice, alignment = diagnostics._voice_alignment_checks(
                DiagnosticSamples(speech=speech), self.fake_tools(), Event(), lambda _: None)
        self.assertEqual((voice.status, alignment.status), ("ok", "ok"))
        self.assertTrue(any("color=c=black" in " ".join(map(str, call.args[0])) for call in capture.call_args_list))
        self.assertEqual(run.call_count, 2)

    def test_real_cpu_encoding_probe_when_ffmpeg_is_available(self):
        tools = Tools.detect()
        if tools is None:
            self.skipTest("FFmpeg local no disponible")
        check = diagnostics._cpu_encode_check(tools, Event(), lambda _: None)
        self.assertEqual(check.status, "ok", check.detail)
        ffmpeg = diagnostics._ffmpeg_check(tools, Event())
        self.assertIn(ffmpeg.status, ("ok", "warn"), ffmpeg.detail)
        if ffmpeg.status == "warn":
            self.assertIn("falta el filtro ASS", ffmpeg.detail)


if __name__ == "__main__":
    unittest.main()
