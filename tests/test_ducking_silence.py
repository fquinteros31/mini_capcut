import json
import math
import struct
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from mi_video_studio.audio_export import export_wav
from mi_video_studio.audio_tracks import AudioClip, AudioDucking
from mi_video_studio.media import MediaError, Tools, capture
from mi_video_studio.projects import Project, load_project, save_project
from mi_video_studio.render import Edit
from mi_video_studio.sequence import Transition, VideoClip
from mi_video_studio.silence import SilenceInterval, apply_silence_removals, detect_silences
from mi_video_studio.subtitles import Cue, Word


def tone_amplitude(tools, path, frequency, start, duration, rate=48000):
    raw = capture([tools.ffmpeg, "-v", "error", "-ss", str(start), "-i", path, "-t", str(duration),
                   "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"], binary=True)
    values = [value for value, in struct.iter_unpack("<h", raw)]
    omega = 2 * math.pi * frequency / rate
    cosine = sum(value * math.cos(omega * index) for index, value in enumerate(values))
    sine = sum(value * math.sin(omega * index) for index, value in enumerate(values))
    return math.hypot(cosine, sine) * 2 / max(1, len(values)) / 32768


class DuckingSilenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-pato-silencio-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name).resolve()
        tools = cls.tools
        cls.base = cls.root / "base.mp4"
        cls.music_clip = cls.root / "musica.mp4"
        cls.music = cls.root / "musica.wav"
        cls.voice = cls.root / "voz.wav"
        cls.sequence = cls.root / "secuencia.wav"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=5",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.base])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=220:sample_rate=48000:duration=3",
                 "-af", "aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s16le", cls.music])
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=880:sample_rate=48000:duration=1",
                 "-af", "aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s16le", cls.voice])
        capture([tools.ffmpeg, "-v", "error", "-i", cls.base, "-i", cls.music, "-map", "0:v:0", "-map", "1:a:0",
                 "-c:v", "copy", "-c:a", "pcm_s16le", "-shortest", cls.music_clip])
        pieces = (
            ("sine=frequency=440:sample_rate=48000:duration=0.8", None),
            ("anullsrc=channel_layout=stereo:sample_rate=48000", 0.2),
            ("sine=frequency=660:sample_rate=48000:duration=0.15", None),
            ("anullsrc=channel_layout=stereo:sample_rate=48000", 1.5),
            ("sine=frequency=440:sample_rate=48000:duration=1.0", None),
            ("anullsrc=channel_layout=stereo:sample_rate=48000", 1.35),
        )
        inputs, labels = [], []
        for index, (source, duration) in enumerate(pieces):
            if duration is not None:
                if "anullsrc" in source:
                    source += f":d={duration}"
                else:
                    source = source.split(":duration")[0] + f":duration={duration}"
            inputs.extend(["-f", "lavfi", "-i", source])
            labels.append(f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo[a{index}]")
        graph = ";".join(labels) + ";" + "".join(f"[a{i}]" for i in range(len(labels))) + \
                f"concat=n={len(labels)}:v=0:a=1[out]"
        capture([tools.ffmpeg, "-v", "error", *inputs, "-filter_complex", graph, "-map", "[out]",
                 "-c:a", "pcm_s16le", cls.sequence])

    def test_ducking_attenuates_only_the_destination_and_restores_between_phrases(self):
        tools = self.tools
        base, music, voice = (tools.probe(path) for path in (self.base, self.music, self.voice))
        dry = Edit(base, 0, 3, edge=0, fps=30, sound=AudioClip(music, 0, 3),
                   extra_audio=(AudioClip(voice, 1, 1),))
        ducked = replace(dry, ducking=AudioDucking(voice=1, target=0, intensity=80,
                                                   attack_ms=20, release_ms=100))
        ducked.validate()
        with TemporaryDirectory(prefix="mvs-ducking-wav-") as directory:
            root = Path(directory)
            dry_track, wet_track = root / "seco.wav", root / "atenuado.wav"
            export_wav(tools, dry, 0, dry_track, Event(), lambda _: None)
            export_wav(tools, ducked, 0, wet_track, Event(), lambda _: None)
            for start, expect in ((0.2, "same"), (1.3, "lower"), (2.4, "same")):
                before = tone_amplitude(tools, dry_track, 220, start, 0.4)
                after = tone_amplitude(tools, wet_track, 220, start, 0.4)
                if expect == "lower":
                    self.assertLess(after, before * 0.65)
                else:
                    self.assertAlmostEqual(after, before, delta=before * 0.08)
            self.assertLess(tone_amplitude(tools, wet_track, 880, 1.2, 0.4), 0.01)
            dry_mix, wet_mix = root / "mezcla-seca.wav", root / "mezcla-atenuada.wav"
            export_wav(tools, dry, "mix", dry_mix, Event(), lambda _: None)
            export_wav(tools, ducked, "mix", wet_mix, Event(), lambda _: None)
            music_dry = tone_amplitude(tools, dry_mix, 220, 1.3, 0.4)
            music_wet = tone_amplitude(tools, wet_mix, 220, 1.3, 0.4)
            self.assertLess(music_wet, music_dry * 0.65)
            voice_dry = tone_amplitude(tools, dry_mix, 880, 1.2, 0.4)
            voice_wet = tone_amplitude(tools, wet_mix, 880, 1.2, 0.4)
            self.assertGreater(voice_wet, 0.02)
            self.assertAlmostEqual(voice_wet, voice_dry, delta=voice_dry * 0.08)
            self.assertAlmostEqual(tone_amplitude(tools, wet_mix, 220, 2.4, 0.4),
                                   tone_amplitude(tools, dry_mix, 220, 2.4, 0.4),
                                   delta=tone_amplitude(tools, dry_mix, 220, 2.4, 0.4) * 0.1)
            movie = root / "atenuado.mp4"
            from mi_video_studio.render import export_mp4
            export_mp4(tools, ducked, movie, Event(), lambda _: None)
            result = tools.probe(movie)
            self.assertTrue(result.has_audio)
            self.assertLess(tone_amplitude(tools, movie, 220, 1.3, 0.4),
                            tone_amplitude(tools, dry_mix, 220, 1.3, 0.4) * 0.75)

            main_clip = tools.probe(self.music_clip)
            main_dry = Edit(main_clip, 0, 3, edge=0, fps=30, sound=AudioClip(voice, 1, 1))
            main_duck = replace(main_dry, ducking=AudioDucking(voice=0, target=None, intensity=80,
                                                               attack_ms=20, release_ms=100))
            main_dry_wav, main_duck_wav = root / "principal-seco.wav", root / "principal-atenuado.wav"
            export_wav(tools, main_dry, None, main_dry_wav, Event(), lambda _: None)
            export_wav(tools, main_duck, None, main_duck_wav, Event(), lambda _: None)
            self.assertLess(tone_amplitude(tools, main_duck_wav, 220, 1.3, 0.4),
                            tone_amplitude(tools, main_dry_wav, 220, 1.3, 0.4) * 0.65)
            self.assertAlmostEqual(tone_amplitude(tools, main_duck_wav, 220, 0.2, 0.4),
                                   tone_amplitude(tools, main_dry_wav, 220, 0.2, 0.4), delta=0.02)

    def test_ducking_validation_versions_and_locked_destination(self):
        tools = self.tools
        base, music, voice = (tools.probe(path) for path in (self.base, self.music, self.voice))
        edit = Edit(base, 0, 3, edge=0, fps=30, sound=AudioClip(music, 0, 3),
                    extra_audio=(AudioClip(voice, 1, 1),))
        for kwargs in ({"voice": 0, "target": 0}, {"voice": 1, "target": 0, "intensity": 0},
                       {"voice": 1, "target": 0, "attack_ms": 0}, {"voice": 1, "target": 0, "release_ms": 9001}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                AudioDucking(**kwargs)
        locked = edit.with_audio_tracks((replace(edit.sound, locked=True), edit.sound))
        with self.assertRaisesRegex(MediaError, "Desbloquea"):
            replace(edit, sound=replace(edit.sound, locked=True),
                    ducking=AudioDucking(voice=1, target=0)).validate()
        self.assertEqual(len(locked.audio_tracks), 2)
        ducking = AudioDucking(voice=1, target=0, intensity=70, attack_ms=80, release_ms=300)
        self.assertIn("sidechaincompress", ducking.filter())
        self.assertIn("attack=80", ducking.filter())
        self.assertIn("release=300", ducking.filter())
        ducked = replace(edit, ducking=ducking)
        with TemporaryDirectory(prefix="mvs-ducking-version-") as directory:
            root = Path(directory)
            manifest = root / "pato.mvs"
            save_project(manifest, Project((base, music, voice), ducked))
            record = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(record["version"], 33)
            self.assertEqual(record["edit"]["ducking"]["voice"], 1)
            self.assertEqual(load_project(manifest, tools, Event(), lambda _: None).edit, ducked)
            record["version"] = 32
            manifest.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(MediaError, "versión 33"):
                load_project(manifest, tools, Event(), lambda _: None)
            save_project(manifest, Project((base, music, voice), edit), overwrite=True)
            self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["version"], 7)

    def test_detect_silences_preserves_short_syllables_and_shifts_subtitles_without_touching_originals(self):
        tools = self.tools
        base, audio = tools.probe(self.base), tools.probe(self.sequence)
        edit = Edit(base, 0, 5, edge=0, fps=30, sound=AudioClip(audio, 0, 5, name="Voz"),
                    cues=(Cue(1.0, 1.15, "Ya", (Word(1.0, 1.15, "Ya"),)),
                          Cue(2.8, 3.2, "Después", (Word(2.8, 3.2, "Después"),))))
        intervals = detect_silences(tools, edit, -45, 0.8, Event())
        self.assertEqual(len(intervals), 2)
        self.assertAlmostEqual(intervals[0].start, 1.15, delta=0.06)
        self.assertAlmostEqual(intervals[0].end, 2.65, delta=0.06)
        self.assertAlmostEqual(intervals[1].start, 3.65, delta=0.06)
        self.assertAlmostEqual(intervals[1].end, 5.0, delta=0.06)
        self.assertFalse(any(item.start <= 1.0 and item.end >= 0.9 for item in intervals))
        candidate = apply_silence_removals(edit, intervals, margin=0.1)
        self.assertLess(candidate.duration, 2.8)
        self.assertGreater(candidate.duration, 2.3)
        self.assertEqual(candidate.cues[0], edit.cues[0])
        shift = 1.3
        self.assertAlmostEqual(candidate.cues[1].start, 2.8 - shift, delta=0.12)
        self.assertAlmostEqual(candidate.cues[1].end, 3.2 - shift, delta=0.12)
        self.assertAlmostEqual(candidate.cues[1].words[0].start, 2.8 - shift, delta=0.12)
        with TemporaryDirectory(prefix="mvs-silencio-wav-") as directory:
            extracted = Path(directory) / "resultado.wav"
            from mi_video_studio.render import extract_edit_voice
            extract_edit_voice(tools, candidate, "mix", extracted, Event(), stereo=True)
            self.assertGreater(tone_amplitude(tools, extracted, 660, 1.0, 0.12), 0.02)
        only_tail = apply_silence_removals(edit, intervals[1:], margin=0.1)
        self.assertGreater(only_tail.duration, candidate.duration + 1.0)
        with self.assertRaises(MediaError):
            apply_silence_removals(edit, (), margin=0.1)
        with self.assertRaises(MediaError):
            apply_silence_removals(edit, intervals, margin=10)

        first = Edit(base, 0, 3, edge=0, fps=30, transition=Transition("fade", 1.0),
                     following_clips=(VideoClip(base, 0, 3),), sound=AudioClip(audio, 0, 5))
        with self.assertRaisesRegex(MediaError, "transición"):
            apply_silence_removals(first, (SilenceInterval(1.1, 2.6),), margin=0.0)
        locked = replace(edit, sound=replace(edit.sound, locked=True))
        with self.assertRaisesRegex(MediaError, "Desbloquea"):
            apply_silence_removals(locked, (SilenceInterval(1.15, 2.65),), margin=0.0)
        self.assertEqual(edit.duration, 5)
        self.assertEqual(audio.path, self.sequence)
        self.assertTrue(audio.path.is_file())


if __name__ == "__main__":
    unittest.main()
