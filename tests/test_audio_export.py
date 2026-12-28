import json
import math
import struct
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.audio_export import export_wav
from mi_video_studio.audio_tracks import AudioClip, audio_items
from mi_video_studio.media import Cancelled, Media, MediaError, Tools, capture
from mi_video_studio.projects import Project, load_project, replace_media, save_project
from mi_video_studio.render import Edit, Overlay, export_mp4, extract_edit_voice
from mi_video_studio.sequence import Transition, VideoClip
from mi_video_studio.trim import remove_blocks, separate_audio
from mi_video_studio.waveforms import read_waveform


def pcm_frequency(tools, path, start=0.2, duration=0.2):
    raw = capture([tools.ffmpeg, "-v", "error", "-ss", str(start), "-i", path, "-t", str(duration),
                   "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True)
    values = [value for value, in struct.iter_unpack("<h", raw)]
    crossings = sum(1 for first, second in zip(values, values[1:]) if (first < 0) != (second < 0))
    return crossings / (2 * duration)


def pcm_rms(tools, path, start=0.2, duration=0.2):
    raw = capture([tools.ffmpeg, "-v", "error", "-ss", str(start), "-i", path, "-t", str(duration),
                   "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True)
    values = [value for value, in struct.iter_unpack("<h", raw)]
    return math.sqrt(sum(value * value for value in values) / max(1, len(values)))


class AudioExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-audio-export-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        tools = cls.tools
        cls.base = cls.root / "base.mp4"
        cls.clip = cls.root / "clip.mkv"
        cls.photo = cls.root / "foto.png"
        cls.low = cls.root / "tono-bajo.wav"
        cls.high = cls.root / "tono-alto.wav"
        cls.tone = cls.root / "tono.wav"
        cls.multi = cls.root / "dos-flujos.mkv"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.base])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=green:s=160x90:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-ac", "2", "-shortest", cls.clip])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=80x80",
                 "-frames:v", "1", cls.photo])
        for frequency, target, extra in ((440, cls.low, "volume=0.25,"), (880, cls.high, ""),
                                         (440, cls.tone, "")):
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     f"sine=frequency={frequency}:sample_rate=48000:duration=2",
                     "-af", f"{extra}aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s16le", target])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=64x64:r=30:d=1",
                 "-i", cls.low, "-i", cls.high, "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", cls.multi])

    def test_probe_enumerates_streams_and_consumers_use_the_selected_index(self):
        first = self.tools.probe(self.multi)
        second = self.tools.probe(self.multi, audio_index=1)
        self.assertTrue(first.has_audio)
        self.assertEqual((first.audio_index, first.audio_streams), (0, 2))
        self.assertEqual((second.audio_index, second.audio_streams), (1, 2))
        for index in (-1, True, 2):
            with self.subTest(index=index), self.assertRaises(MediaError):
                self.tools.probe(self.multi, audio_index=index)
        peaks_first = max(read_waveform(self.tools, first, Event()).peaks)
        peaks_second = max(read_waveform(self.tools, second, Event()).peaks)
        self.assertLess(peaks_first, peaks_second * 0.6)
        with TemporaryDirectory(prefix="mvs-flujos-") as directory:
            root = Path(directory)
            for media, expected in ((first, 440), (second, 880)):
                edit = Edit(media, 0, 1, edge=0, fps=30)
                voice = root / f"principal-{media.audio_index}.wav"
                extract_edit_voice(self.tools, edit, None, voice, Event(), stereo=True)
                self.assertAlmostEqual(pcm_frequency(self.tools, voice), expected, delta=45)
                exported = root / f"exportado-{media.audio_index}.wav"
                export_wav(self.tools, edit, None, exported, Event(), lambda _: None)
                self.assertAlmostEqual(pcm_frequency(self.tools, exported), expected, delta=45)
                movie = root / f"video-{media.audio_index}.mp4"
                export_mp4(self.tools, edit, movie, Event(), lambda _: None)
                self.assertAlmostEqual(pcm_frequency(self.tools, movie), expected, delta=45)

    def test_selected_audio_stream_persists_in_version_35_and_replaces_all_references(self):
        first = self.tools.probe(self.multi)
        second = self.tools.probe(self.multi, audio_index=1)
        self.assertEqual((first.audio_index, second.audio_index), (0, 1))
        edit = Edit(first, 0, 1, edge=0, overlay=Overlay(first, 0, 1), sound=AudioClip(first, 0, 1))
        project = Project((first,), edit)
        with TemporaryDirectory(prefix="mvs-flujo-persistente-") as directory:
            root = Path(directory)
            manifest = root / "flujos.mvs"
            save_project(manifest, project)
            original = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(original["version"], 1)
            self.assertNotIn("media_audio", original)

            updated = replace_media(project, second)
            self.assertIs(updated.media[0], second)
            self.assertIs(updated.edit.base, second)
            self.assertIs(updated.edit.overlay.media, second)
            self.assertIs(updated.edit.sound.media, second)
            self.assertEqual(updated.edit.overlay, replace(edit.overlay, media=second))
            self.assertEqual(updated.edit.sound, replace(edit.sound, media=second))
            with self.assertRaisesRegex(MediaError, "no pertenece"):
                replace_media(project, Media(root / "ajeno.mkv", 2, 160, 90, 30, True))

            save_project(manifest, updated, overwrite=True)
            record = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(record["version"], 35)
            self.assertEqual(record["media_audio"], [1])
            self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None), updated)

            for broken in ([], [1, 0], [-1], [True], ["1"]):
                with self.subTest(audio=broken):
                    damaged = record | {"version": 35, "media_audio": broken}
                    if len(broken) == 1 and broken and not isinstance(broken[0], bool):
                        damaged["version"] = 34
                    manifest.write_text(json.dumps(damaged), encoding="utf-8")
                    with self.assertRaisesRegex(MediaError, "flujos de audio|versión 35"):
                        load_project(manifest, self.tools, Event(), lambda _: None)
            for version in (34, 35):
                with self.subTest(version=version, audio=None):
                    manifest.write_text(json.dumps(record | {"version": version, "media_audio": None}),
                                        encoding="utf-8")
                    with self.assertRaisesRegex(MediaError, "flujos de audio|versión 35"):
                        load_project(manifest, self.tools, Event(), lambda _: None)
            manifest.write_text(json.dumps(record), encoding="utf-8")
            missing = root / "flujo-inexistente.mvs"
            missing.write_text(json.dumps(record | {"media_audio": [2]}), encoding="utf-8")
            with self.assertRaisesRegex(MediaError, "flujo de audio"):
                load_project(missing, self.tools, Event(), lambda _: None)

    def test_export_wav_is_stereo_48k_respects_interval_adjustments_and_protects_destinations(self):
        base, tone = self.tools.probe(self.base), self.tools.probe(self.tone)
        edit = Edit(base, 0, 2, edge=0, fps=30, sound=AudioClip(tone, 0, 2, volume=25, fade_in=1))
        with TemporaryDirectory(prefix="mvs-wav-export-") as directory:
            root = Path(directory)
            full = root / "completo.wav"
            updates = []
            result = export_wav(self.tools, edit, 0, full, Event(), updates.append)
            self.assertEqual(result, full.resolve())
            self.assertEqual(updates[-1], 100)
            with wave.open(str(full), "rb") as exported:
                self.assertEqual((exported.getnchannels(), exported.getsampwidth(), exported.getframerate()),
                                 (2, 2, 48000))
                self.assertAlmostEqual(exported.getnframes() / exported.getframerate(), 2.0, delta=0.02)
            self.assertAlmostEqual(pcm_frequency(self.tools, full, 1.0, 0.2), 440, delta=45)
            early, late = pcm_rms(self.tools, full, 0.05, 0.1), pcm_rms(self.tools, full, 1.2, 0.2)
            self.assertLess(early, late * 0.35)
            self.assertGreater(late, 500)
            partial = root / "tramo.wav"
            export_wav(self.tools, edit, "mix", partial, Event(), lambda _: None, fragment=(0.5, 1.1))
            with wave.open(str(partial), "rb") as exported:
                self.assertAlmostEqual(exported.getnframes() / exported.getframerate(), 0.6, delta=0.02)
            loud = replace(edit, sound=replace(edit.sound, volume=100, fade_in=0))
            loud_wav = root / "fuerte.wav"
            export_wav(self.tools, loud, 0, loud_wav, Event(), lambda _: None)
            self.assertAlmostEqual(pcm_rms(self.tools, full, 1.2, 0.2) * 4,
                                   pcm_rms(self.tools, loud_wav, 1.2, 0.2), delta=120)
            muted = replace(edit, sound=replace(edit.sound, muted=True))
            silent = root / "silencio.wav"
            export_wav(self.tools, muted, 0, silent, Event(), lambda _: None)
            with wave.open(str(silent), "rb") as exported:
                self.assertGreater(exported.getnframes(), 0)
            self.assertLess(pcm_rms(self.tools, silent), 3)

            existing = root / "existente.wav"
            existing.write_bytes(b"contenido previo")
            with self.assertRaisesRegex(MediaError, "existe"):
                export_wav(self.tools, edit, 0, existing, Event(), lambda _: None)
            self.assertEqual(existing.read_bytes(), b"contenido previo")
            with self.assertRaises(MediaError):
                export_wav(self.tools, edit, 0, self.tone, Event(), lambda _: None, overwrite=True)
            self.assertTrue(self.tone.is_file())

            work = root / "temporal"
            work.mkdir()
            cancel = Event()

            def progress(value):
                if value >= 90:
                    cancel.set()

            with patch("mi_video_studio.audio_export.TemporaryDirectory",
                       side_effect=lambda **options: tempfile.TemporaryDirectory(**(options | {"dir": work}))):
                with self.assertRaises(Cancelled):
                    export_wav(self.tools, edit, 0, existing, cancel, progress, overwrite=True)
            self.assertEqual(existing.read_bytes(), b"contenido previo")
            self.assertEqual(tuple(work.iterdir()), ())
            export_wav(self.tools, edit, 0, existing, Event(), lambda _: None, overwrite=True)
            self.assertGreater(existing.stat().st_size, 1000)

    def test_separate_audio_is_atomic_silences_source_and_preserves_locked_tracks(self):
        clip = self.tools.probe(self.clip)
        music = self.tools.probe(self.tone)
        locked = AudioClip(music, 0, 1.5, volume=20, name="Música", locked=True)
        edit = replace(Edit(clip, 0, 1.2, edge=0, volume=80), sound=locked)
        with TemporaryDirectory(prefix="mvs-separar-audio-") as directory:
            root = Path(directory)
            before = root / "antes.wav"
            after = root / "despues.wav"
            extract_edit_voice(self.tools, edit, "mix", before, Event(), stereo=True)
            updated, lane = separate_audio(edit, 0)
            self.assertEqual(lane, 1)
            self.assertEqual(updated.clips[0].volume, 0)
            self.assertEqual(updated.audio_tracks[0], locked)
            separated = updated.audio_tracks[lane]
            self.assertEqual((separated.media, separated.start, separated.source_start, separated.duration,
                              separated.volume, separated.locked), (clip, 0.0, 0.0, 1.2, 80, False))
            self.assertEqual(separated.clips[0], updated.audio_tracks[lane].clips[0])
            updated.validate()
            extract_edit_voice(self.tools, updated, "mix", after, Event(), stereo=True)
            for position in (0.2, 0.8):
                level = pcm_rms(self.tools, before, position, 0.2)
                self.assertGreater(level, 100)
                self.assertAlmostEqual(pcm_rms(self.tools, after, position, 0.2), level, delta=level * 0.08)
            part = next(index for index, (part_lane, _, _) in enumerate(audio_items(updated.audio_tracks))
                        if part_lane == lane)
            removed = remove_blocks(updated, {("audio", part)})
            self.assertEqual(len(removed.audio_tracks), 1)
            self.assertEqual(removed.audio_tracks[0], locked)
            self.assertEqual(removed.clips[0].volume, 0)
            self.assertEqual(updated.audio_tracks[0].locked, True)

        photo = self.tools.probe(self.photo)
        base = self.tools.probe(self.base)
        for candidate, message in (
            (Edit(photo, 0, 1), "no tiene audio"),
            (Edit(base, 0, 1), "no tiene audio"),
            (Edit(clip, 0, 1, speed=2), "velocidad"),
            (Edit(clip, 0, 1, transition=Transition("fade", 0.2), following_clips=(VideoClip(clip, 1, 2),)),
             "transición"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(MediaError, message):
                separate_audio(candidate, 0)


if __name__ == "__main__":
    unittest.main()
