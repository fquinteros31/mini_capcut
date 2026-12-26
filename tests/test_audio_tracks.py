import json
import math
import struct
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from mi_video_studio.audio_tracks import AudioPart
from mi_video_studio.block_copy import copy_blocks, paste_blocks
from mi_video_studio.media import MediaError, Tools, capture
from mi_video_studio.projects import Project, load_project, save_project
from mi_video_studio.render import AudioClip, Edit, export_mp4, extract_edit_voice
from mi_video_studio.titles import Title
from mi_video_studio.trim import cut_at_head, remove_interval, split_audio_at
from mi_video_studio.waveforms import read_waveform


class AudioTracksTests(unittest.TestCase):
    def test_splitting_inside_a_fade_preserves_audio_level(self):
        tools = Tools.detect()
        if tools is None or not tools.verify():
            self.skipTest("Se necesita FFmpeg con libass")
        with TemporaryDirectory(prefix="mvs-fundido-") as folder:
            root = Path(folder)
            base, tone = root / "base.mp4", root / "tono.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=3",
                     "-c:v", "libx264", base])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "sine=frequency=440:sample_rate=48000:duration=4", tone])
            video, audio = tools.probe(base), tools.probe(tone)
            cancel, noop = Event(), lambda _: None

            def rms(path, start):
                with wave.open(str(path), "rb") as pcm:
                    pcm.setpos(round(start * pcm.getframerate()))
                    values = [left for left, _ in struct.iter_unpack("<hh", pcm.readframes(2400))]
                return math.sqrt(sum(value ** 2 for value in values) / len(values))

            def same_level(reference, start, actual, position, tolerance=0.02):
                level = rms(reference, start)
                self.assertGreater(level, 300)
                self.assertAlmostEqual(rms(actual, position), level, delta=level * tolerance,
                                       msg=f"Referencia {start}, muestra {position}")

            reference, divided, fragment = (root / name for name in ("referencia.wav", "dividido.wav", "tramo.wav"))
            for fade_in, fade_out, source_start, duration in ((2, 0, 0, 3), (0, 2.5, 0, 3), (4, 4, 0.25, 3.5)):
                with self.subTest(fade_in=fade_in, fade_out=fade_out, source_start=source_start):
                    edit = Edit(video, 0, 3, edge=0,
                                sound=AudioClip(audio, 0, duration, source_start, fade_in=fade_in, fade_out=fade_out))
                    split = split_audio_at(split_audio_at(edit, 0, 1), 1, 2)
                    extract_edit_voice(tools, edit, "mix", reference, cancel, stereo=True)
                    extract_edit_voice(tools, split, "mix", divided, cancel, stereo=True)
                    for start in (0.95, 1.0, 1.95, 2.0):
                        same_level(reference, start, divided, start)
            extract_edit_voice(tools, split, "mix", fragment, cancel, fragment=(1.4, 2.4), stereo=True)
            for start in (0.0, 0.55, 0.6):
                same_level(reference, 1.4 + start, fragment, start)

            for revised, windows in (
                (cut_at_head(split, 1.4, from_left=True, selection=("audio", 1)), ((1.4, 1.4), (1.95, 1.95))),
                (cut_at_head(split, 1.4, from_left=True), ((1.4, 0), (1.95, 0.55))),
                (remove_interval(split, 1.4, 1.8), ((1.35, 1.35), (1.8, 1.4), (2.0, 1.6))),
            ):
                extract_edit_voice(tools, revised, "mix", fragment, cancel, stereo=True)
                for original_time, position in windows:
                    same_level(reference, original_time, fragment, position)

            extracted = root / "aislado.wav"
            extract_edit_voice(tools, split, 0, extracted, cancel, stereo=True)
            self.assertGreater(rms(extracted, 1.4), 2 * rms(reference, 1.4))

            manifest = save_project(root / "fundidos.mvs", Project((video, audio), split))
            record = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(record["version"], 13)
            self.assertEqual(record["edit"]["sound"]["fade_in_phase"], 0)
            self.assertEqual(load_project(manifest, tools, cancel, noop).edit, split)
            record["version"] = 12
            manifest.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(MediaError, "versión 13"):
                load_project(manifest, tools, cancel, noop)

            full, preview = root / "salida.mp4", root / "previa.mp4"
            export_mp4(tools, split, full, cancel, noop)
            export_mp4(tools, split, preview, cancel, noop, preview=True, fragment=(1.4, 2.4))
            for movie, windows in ((full, ((0.95, 0.95), (1, 1), (1.95, 1.95), (2, 2))),
                                   (preview, ((1.4, 0), (1.95, 0.55), (2, 0.6)))):
                capture([tools.ffmpeg, "-v", "error", "-y", "-i", movie, "-ac", "2", "-ar", "48000", fragment])
                for original_time, position in windows:
                    same_level(reference, original_time, fragment, position, tolerance=0.08)

            locked = edit.with_audio_tracks((replace(edit.sound, locked=True),))
            with self.assertRaises(MediaError):
                split_audio_at(locked, 0, 1)
            with self.assertRaises(MediaError):
                remove_interval(locked, 1.4, 1.8)

            part = cut_at_head(split, 1.4, from_left=True, selection=("audio", 1)).sound.clips[1]
            sparse = edit.with_audio_tracks((edit.sound.with_clips((part,)),))
            pasted, _ = paste_blocks(sparse, copy_blocks(sparse, (("audio", 0),)), 0.3)
            self.assertEqual(pasted.sound.clips[1], replace(part, start=0.3))
            extract_edit_voice(tools, pasted, "mix", fragment, cancel, stereo=True)
            same_level(reference, 1.4, fragment, 0.3)

    def test_audio_tracks_mix_mute_and_roundtrip_with_styled_titles(self):
        tools = Tools.detect()
        if tools is None or not tools.verify():
            self.skipTest("Se necesita FFmpeg con libass")
        with TemporaryDirectory(prefix="mvs-varias-pistas-") as folder:
            root = Path(folder)
            base, speech, music = (root / name for name in ("base.mp4", "voz.wav", "musica.wav"))
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=3",
                     "-c:v", "libx264", base])
            for source, frequency in ((speech, 420), (music, 670)):
                capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                         f"sine=frequency={frequency}:duration=3", source])
            media = tuple(tools.probe(path) for path in (base, speech, music))
            voice = AudioClip(media[1], 0, 2.8, name="Voz", locked=True)
            background = AudioClip(media[2], 0.5, 2.1, volume=40, name="Música")
            title = Title("TITULO", 0, 2, size=12, design="Etiqueta turquesa")
            edit = Edit(media[0], 0, 3, edge=0, titles=(title,)).with_audio_tracks((voice, background))
            cancel = Event()
            noop = lambda _: None
            project = save_project(root / "prueba.mvs", Project(media, edit))
            loaded = load_project(project, tools, cancel, noop).edit
            self.assertEqual(loaded, edit)
            self.assertEqual(len(read_waveform(tools, media[2], cancel).peaks), 150)
            with self.assertRaises(MediaError):
                cut_at_head(loaded, 1.2, from_left=True, selection=("audio", 0))
            with self.assertRaises(MediaError):
                cut_at_head(loaded, 1.2, from_left=True, selection=None)
            revised = cut_at_head(loaded, 1.2, from_left=True, selection=("audio", 1))
            self.assertEqual(revised.audio_tracks[0], voice)
            self.assertAlmostEqual(revised.audio_tracks[1].start, 1.2)
            unlocked = loaded.with_audio_tracks((replace(voice, locked=False), background))
            trimmed = cut_at_head(unlocked, 1.2, from_left=True, selection=None)
            self.assertEqual([sound.name for sound in trimmed.audio_tracks], ["Voz", "Música"])
            self.assertAlmostEqual(trimmed.audio_tracks[1].source_start, 0.7)

            loud, muted = root / "mezcla.mp4", root / "voz-silenciada.mp4"
            export_mp4(tools, loaded, loud, cancel, noop)
            export_mp4(tools, loaded.with_audio_tracks((replace(voice, muted=True), background)), muted, cancel, noop)

            def amplitudes(path, time="1"):
                pcm = root / "muestra.pcm"
                capture([tools.ffmpeg, "-v", "error", "-y", "-ss", time, "-i", path, "-t", "0.2",
                         "-ac", "1", "-ar", "8000", "-f", "s16le", pcm])
                data = tuple(value for value, in struct.iter_unpack("<h", pcm.read_bytes()))
                return tuple(abs(sum(value * complex(math.cos(angle * i), math.sin(angle * i))
                                     for i, value in enumerate(data))) / len(data)
                             for angle in (2 * math.pi * frequency / 8000 for frequency in (420, 670)))

            voice_level, music_level = amplitudes(loud)
            silent_voice, still_music = amplitudes(muted)
            self.assertGreater(voice_level, 300)
            self.assertGreater(music_level, 100)
            self.assertLess(silent_voice, voice_level / 15)
            self.assertAlmostEqual(still_music, music_level, delta=music_level / 5)

            sequential = replace(voice, locked=False).with_clips((
                AudioPart(media[1], 0, 0.65),
                AudioPart(media[1], 1.5, 1.2, source_start=0.6),
            ))
            combined = loaded.with_audio_tracks((sequential, background))
            combined_path = save_project(root / "clips.mvs", Project(media, combined))
            self.assertEqual(json.loads(combined_path.read_text(encoding="utf-8"))["version"], 8)
            self.assertEqual(load_project(combined_path, tools, cancel, noop).edit, combined)
            split = split_audio_at(combined, 1, 2)
            self.assertEqual(len(split.audio_tracks[0].clips), 3)
            self.assertAlmostEqual(split.audio_tracks[0].clips[2].source_start, 1.1)
            self.assertEqual(split.audio_tracks[1], background)
            audio_path = root / "por-clips.mp4"
            export_mp4(tools, split, audio_path, cancel, noop)
            gap, playing_music = amplitudes(audio_path)
            self.assertLess(gap, voice_level / 15)
            self.assertGreater(playing_music, 100)
            self.assertGreater(amplitudes(audio_path, "1.7")[0], 300)

            frame = root / "texto.rgb"
            capture([tools.ffmpeg, "-v", "error", "-ss", "1", "-i", loud, "-frames:v", "1",
                     "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", frame])
            self.assertGreater(sum(blue > red + 25 and green > red + 35
                                   for red, green, blue in struct.iter_unpack("BBB", frame.read_bytes())), 150)
