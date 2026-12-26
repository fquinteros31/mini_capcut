import json
import sys
from pathlib import Path

from mi_video_studio.__main__ import main


def _report(path, fixture=None):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from mi_video_studio.ai_runtime import ai_available, subtitles_from_audio, verify_ai
    from mi_video_studio.audio_tracks import AudioPart, audio_items
    from mi_video_studio.batch import BatchState, export_batch, plan_batch
    from mi_video_studio.media import components_root
    from mi_video_studio.models import WHISPER
    from mi_video_studio.projects import Project, save_project
    from mi_video_studio.render import AudioClip, Edit, H264Encoder, export_mp4
    from mi_video_studio.titles import Title
    from mi_video_studio.ui.main_window import MainWindow
    from mi_video_studio.ui.setup_dialog import component_status

    from threading import Event
    from tempfile import TemporaryDirectory

    app = QApplication([])
    window = MainWindow()
    report = {"packaged": bool(getattr(sys, "frozen", False)), "window": window.windowTitle(),
              "data": str(components_root()), "ffmpeg_detected": window.tools is not None,
              "ai_detected": ai_available(), "components_ready": all(component_status(window.tools).values())}

    def check():
        try:
            cancelled = Event()
            if window.tools is not None:
                report["ffmpeg_ass"] = window.tools.verify(cancelled)
            if report["ai_detected"]:
                report["ai_runtime"] = verify_ai(cancelled, lambda _: None)
            if fixture and window.tools is not None:
                source = window.tools.probe(fixture, cancelled)
                duration = min(source.duration, 8)
                edit = Edit(source, 0, duration, edge=0, caption_height=30,
                            titles=(Title("Prueba", 0, duration, size=7, design="Etiqueta turquesa"),))
                if report["ai_detected"] and WHISPER.available():
                    from dataclasses import replace

                    cues, _ = subtitles_from_audio(window.tools, edit, "es", cancelled, lambda _: None)
                    report["subtitles"] = len(cues)
                    report["whisper_model"] = WHISPER.label
                    edit = replace(edit, cues=cues)
                if source.has_audio:
                    edit = edit.with_audio_tracks((
                        AudioClip(source, 0, duration * 0.3, volume=25, name="Voz",
                                  following_clips=(AudioPart(source, duration * 0.5, duration * 0.4),)),
                        AudioClip(source, 0, duration, volume=15, name="Música"),
                    ))
                report["audio_tracks"] = len(edit.audio_tracks)
                report["audio_clips"] = len(audio_items(edit.audio_tracks))
                with TemporaryDirectory() as directory:
                    target = Path(directory) / "prueba.mp4"
                    encoders = []
                    export_mp4(window.tools, edit, target, cancelled, lambda _: None,
                               encoder=H264Encoder.QUICK_SYNC, on_encoder=encoders.append)
                    rendered = window.tools.probe(target, cancelled)
                    report["mp4"] = {"width": rendered.width, "height": rendered.height, "audio": rendered.has_audio,
                                     "encoder": encoders[-1].value}
                    project = Project((source,), edit)
                    paths = [save_project(Path(directory) / f"lote-{number}.mvs", project) for number in (1, 2)]
                    entries = plan_batch(paths, directory)
                    states = export_batch(window.tools, entries, H264Encoder.CPU, cancelled,
                                          lambda _: None, lambda *_: None)
                    report["batch"] = states.count(BatchState.EXPORTED)
                    if report["batch"] != len(paths) or not all(window.tools.probe(entry.output).has_audio
                                                               for entry in entries):
                        raise RuntimeError("Falló la exportación por lotes del ejecutable.")
        except Exception as error:
            report["error"] = str(error)
        finally:
            Path(path).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            window.close()
            app.quit()

    window.show()
    QTimer.singleShot(0, check)
    app.exec()
    return int("error" in report)


if __name__ == "__main__":
    if 3 <= len(sys.argv) <= 4 and sys.argv[1] == "--verificar-instalacion":
        raise SystemExit(_report(*sys.argv[2:]))
    raise SystemExit(main())
