import hashlib
import json
import os
import struct
import subprocess
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.composition import extract_primary_voice
from mi_video_studio.library import (MemeSettings, asset_path, list_entries, remove_entry, save_asset, thumbnail_path,
                                     update_entry, verify_asset)
from mi_video_studio.media import Cancelled, MediaError, Tools, capture, windows_command_units
from mi_video_studio.overlay_geometry import OverlayLoop
from mi_video_studio.render import (AudioClip, ChromaSettings, Edit, H264Encoder, Overlay, command, export_mp4,
                                    caption_frame_time, extract_edit_voice, quick_sync_available, render_frame)
from mi_video_studio.sequence import ClipLook, ClipTransform, Transition, VideoClip
from mi_video_studio.subtitles import CaptionStyle, Cue, Word
from mi_video_studio.titles import Title


def raw_video(tools, file, time):
    return subprocess.check_output([tools.ffmpeg, "-v", "error", "-ss", str(time), "-i", file,
                                    "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])


class ExportTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Límite de argumentos de Windows")
    def test_oversized_export_fails_before_spawning_ffmpeg(self):
        source = self.tools.probe(self.source)
        clip = VideoClip(source, 0, 0.1)
        edit = Edit(source, 0, 0.1, following_clips=(clip,) * 599)
        target = self.root / "demasiadas entradas.mp4"
        self.assertEqual(windows_command_units(["ffmpeg", "📽.mp4"]), 14)
        with patch("mi_video_studio.render.popen") as launch:
            with self.assertRaisesRegex(MediaError, "límite de Windows.*600 entradas"):
                export_mp4(self.tools, edit, target, Event(), lambda _: None)
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_split_at_edge_frames_preserves_picture_audio_and_roundtrip(self):
        from array import array
        from math import sqrt
        from mi_video_studio.projects import Project, load_project, save_project
        from mi_video_studio.sequence import VideoClip, split_clips

        tools = self.tools
        with TemporaryDirectory(prefix="mvs-dividir-fotograma-") as directory:
            root = Path(directory)
            pixels = root / "fotogramas.rgb"
            colors = [(220, 20, 20), (20, 220, 20), (20, 20, 220)]
            dimensions = 64 * 64
            pixels.write_bytes(b"".join(bytes(colors[i % 3]) * dimensions for i in range(30)))
            source = root / "original.mkv"
            capture([tools.ffmpeg, "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
                     "-video_size", "64x64", "-framerate", "30", "-i", pixels, "-f", "lavfi", "-i",
                     "sine=frequency=440:sample_rate=48000:duration=1", "-c:v", "libx264",
                     "-c:a", "pcm_s16le", source])
            original = hashlib.sha256(source.read_bytes()).digest()
            media = tools.probe(source)
            clips = split_clips((VideoClip(media, 0, 1),), 0, 1 / 30, 30)
            clips = split_clips(clips, 1, 28 / 30, 30)
            whole = Edit(media, 0, 1, edge=0)
            divided = replace(whole, end=clips[0].end, following_clips=clips[1:])
            manifest = save_project(root / "dividido.mvs", Project((media,), divided))
            reopened = load_project(manifest, tools, Event(), lambda _: None).edit
            self.assertEqual(reopened, divided)
            self.assertEqual(reopened.duration, whole.duration)

            def render(edit, name):
                target = root / name
                export_mp4(tools, edit, target, Event(), lambda _: None)
                rgb = capture([tools.ffmpeg, "-v", "error", "-i", target, "-an", "-f", "rawvideo",
                               "-pix_fmt", "rgb24", "-"], binary=True)
                self.assertEqual(len(rgb), 30 * dimensions * 3)
                center = 3 * (32 * 64 + 32)
                indices = [max(range(3), key=lambda channel: rgb[i + center + channel])
                           for i in range(0, len(rgb), dimensions * 3)]
                pcm = capture([tools.ffmpeg, "-v", "error", "-i", target, "-vn", "-ac", "1", "-ar", "48000",
                               "-f", "s16le", "-"], binary=True)
                samples = array("h", pcm)

                def rms(start):
                    section = samples[start:start + 400]
                    self.assertEqual(len(section), 400)
                    return sqrt(sum(value * value for value in section) / len(section))

                return indices, [rms(sample) for sample in (1200, 1600, 46000, 46400)]

            before, original_levels = render(whole, "entero.mp4")
            after, levels = render(reopened, "dividido.mp4")
            self.assertEqual(before, [i % 3 for i in range(30)])
            self.assertEqual(after, before)
            for level, original_level in zip(levels, original_levels):
                self.assertAlmostEqual(level, original_level, delta=original_level * 0.20)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original)

    def test_video_speed_keeps_flash_and_tone_in_sync_in_export_preview_and_voice(self):
        from array import array

        from mi_video_studio.sequence import split_clips

        tools = self.tools
        root = self.root / "velocidad"
        root.mkdir()
        source = root / "destello.mkv"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "color=blue:s=80x64:r=30:d=3,drawbox=color=red:t=fill:enable='gte(t,1)*lt(t,1.4)'",
                 "-f", "lavfi", "-i", "aevalsrc='if(gte(t,1)*lt(t,1.4),0.4*sin(2*PI*500*t),0)':s=48000:d=3",
                 "-c:v", "libx264", "-c:a", "pcm_s16le", source])
        media = tools.probe(source)
        original = source.read_bytes()

        def flash_frame(path):
            rgb = capture([tools.ffmpeg, "-v", "error", "-i", path, "-an", "-f", "rawvideo",
                           "-pix_fmt", "rgb24", "-"], binary=True)
            stride = media.width * media.height * 3
            return next(frame for frame, red in enumerate(rgb[::stride]) if red > 180)

        def beep_time(path):
            pcm = capture([tools.ffmpeg, "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
                           "-f", "s16le", "-"], binary=True)
            samples = array("h", pcm)
            return next(index / 16000 for index, value in enumerate(samples) if abs(value) > 2100)

        for speed in (0.5, 1, 2):
            with self.subTest(speed=speed):
                edit = Edit(media, 0.25, 2.75, edge=0, speed=speed)
                expected = 0.75 / speed
                whole, part, divided = (root / f"{name}-{speed}.mp4" for name in ("completo", "tramo", "dividido"))
                voice = root / f"voz-{speed}.wav"
                still = root / f"monitor-{speed}.png"
                fragment = ((round(expected * 30) - 3) / 30, (round(expected * 30) + 4) / 30)
                export_mp4(tools, edit, whole, Event(), lambda _: None)
                export_mp4(tools, edit, part, Event(), lambda _: None, preview=True, fragment=fragment)
                clips = split_clips(edit.clips, 0, (round(expected * 30) - 5) / 30, edit.fps)
                export_mp4(tools, edit.with_clips(clips), divided, Event(), lambda _: None)
                extract_edit_voice(tools, edit, None, voice, Event(), fragment=fragment)
                observed = flash_frame(whole)
                self.assertAlmostEqual(observed / 30, expected, delta=1 / 30)
                self.assertAlmostEqual(tools.probe(whole).duration, edit.duration, delta=1 / 30)
                for path, origin in ((whole, 0), (part, fragment[0]), (divided, 0)):
                    flash = flash_frame(path) / 30 + origin
                    self.assertAlmostEqual(flash, observed / 30, delta=1 / 30 + 1e-8)
                    self.assertAlmostEqual(beep_time(path) + origin, flash, delta=1 / 30 + 1e-8, msg=path.name)
                self.assertAlmostEqual(beep_time(voice) + fragment[0], observed / 30, delta=1 / 30 + 1e-8)
                still.write_bytes(render_frame(tools, edit, (observed + 1) / 30, Event()))
                self.assertGreater(raw_video(tools, still, 0)[0], 180)
        outgoing = VideoClip(media, 0.9, 1.4, transition=Transition("fade", 0.2), speed=0.5)
        incoming = VideoClip(media, 1.4, 2.4, speed=2)
        transition = Edit.from_clips((outgoing, incoming), edge=0)
        whole, part, still = (root / name for name in ("fundido.mp4", "fundido-tramo.mp4", "fundido.png"))
        export_mp4(tools, transition, whole, Event(), lambda _: None)
        export_mp4(tools, transition, part, Event(), lambda _: None, preview=True, fragment=(26 / 30, 1.2))
        still.write_bytes(render_frame(tools, transition, 0.9, Event()))
        for path, time in ((whole, 0.9), (part, 1 / 30), (still, 0)):
            red, green, blue = raw_video(tools, path, time)[:3]
            self.assertTrue(95 < red < 160 and green < 20 and 95 < blue < 160,
                            (path.name, red, green, blue))
        self.assertEqual(source.read_bytes(), original)

    def test_photo_primary_with_transition_video_audio_preview_and_split(self):
        from mi_video_studio.sequence import split_clips
        photo = self.tools.probe(self.layer)
        video = self.tools.probe(self.source)
        original = self.layer.read_bytes()
        edit = Edit(photo, 0, 2, edge=0, fps=24, aspect="16:9", transition=Transition("fade", 0.5),
                    following_clips=(VideoClip(video, 0, 1.5),))
        target = self.root / "foto-video.mp4"
        export_mp4(self.tools, edit, target, Event(), lambda _: None)
        output = self.tools.probe(target)
        self.assertAlmostEqual(output.duration, 3, delta=0.05)
        self.assertTrue(output.has_audio)
        pixel = 3 * ((output.height // 2) * output.width + output.width // 2)
        def center(t):
            return raw_video(self.tools, target, t)[pixel:pixel+3]
        self.assertGreater(center(1)[0], 190)
        self.assertGreater(center(2.5)[2], 190)
        self.assertGreater(min(center(1.75)[::2]), 65)
        part = self.root / "foto-tramo.mp4"
        export_mp4(self.tools, edit, part, Event(), lambda _: None, preview=True, fragment=(0.5, 1.25))
        self.assertFalse(self.tools.probe(part).has_audio)
        self.assertGreater(raw_video(self.tools, part, 0.5)[pixel], 190)
        clips = split_clips((VideoClip(photo, 0, 3),), 0, 1, 60)
        split = Edit(photo, clips[0].start, clips[0].end, following_clips=clips[1:], fps=60, edge=0)
        image = self.root / "foto-tardia.png"
        image.write_bytes(render_frame(self.tools, split, 2.5, Event()))
        self.assertGreater(raw_video(self.tools, image, 0)[0], 190)
        self.assertEqual(self.layer.read_bytes(), original)

    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        cls.has_ass = cls.tools.verify()
        directory = TemporaryDirectory(prefix="mvs-fixture-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.source = cls.root / "fuente con ñ.mp4"
        cls.layer = cls.root / "capa.png"
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=192x108:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=frequency=330:duration=2", "-c:v", "libx264", "-c:a", "aac",
                 "-shortest", cls.source])
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=42x42",
                 "-frames:v", "1", "-threads", "1", cls.layer])

    def test_render_trim_audio_overlay_and_captions(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        tools = self.tools
        original_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        source = tools.probe(self.source)
        overlay = tools.probe(self.layer)
        self.assertTrue(overlay.still)
        target = self.root / "exportado.mp4"
        plain = self.root / "sin subtitulos.mp4"
        layer = Overlay(overlay, 0.25, 0.65, 30, 50, 50)
        args = (source, 0.25, 1.75, "1:1", 0)
        updates = []
        export_mp4(tools, Edit(*args, overlay=layer, cues=(Cue(0.25, 1.25, "OFERTA"),)),
                   target, Event(), updates.append)
        export_mp4(tools, Edit(*args, overlay=layer), plain, Event(), lambda _: None)
        info = json.loads(capture([tools.ffprobe, "-v", "error", "-show_streams", "-of", "json", target]))
        self.assertEqual([stream["codec_name"] for stream in info["streams"]], ["h264", "aac"])
        self.assertAlmostEqual(tools.probe(target).duration, 1.5, delta=0.05)
        self.assertEqual(updates[-1], 100)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), original_hash)

        uncapt = raw_video(tools, plain, 0.5)
        capt = raw_video(tools, target, 0.5)
        center = (54 * 108 + 54) * 3
        self.assertGreater(capt[center], 180)
        self.assertLess(raw_video(tools, target, 0.1)[center], 50)
        self.assertLess(raw_video(tools, target, 1.1)[center], 50)
        self.assertNotEqual(capt[-108 * 35 * 3:], uncapt[-108 * 35 * 3:])

    def test_preview_interval_transition_overlay_text_and_locked_audio(self):
        from mi_video_studio.media import MediaError
        from mi_video_studio.render import preview_bounds
        tools = self.tools
        source = tools.probe(self.source)
        red = self.root / "segundo.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=192x108:r=30:d=2",
                 "-c:v", "libx264", red])
        edit = Edit(source, 0, 2, edge=0, volume=0, transition=Transition("fade", 1),
                    following_clips=(VideoClip(tools.probe(red), 0, 2),),
                    sound=AudioClip(source, 0.5, 2, fade_in=1.8, locked=True),
                    overlay=Overlay(tools.probe(self.layer), 0.5, 1, 25, 0, 0),
                    cues=(Cue(1.1, 1.5, "OFERTA"),), titles=(Title("HOY", 1.5, 1.9),))
        with self.assertRaises(MediaError):
            preview_bounds(edit, 1.5, 1.501)
        full, part = self.root / "completo.mp4", self.root / "tramo.mp4"
        with self.assertRaises(MediaError):
            export_mp4(tools, edit, part, Event(), lambda _: None, fragment=(1.2, 1.8))
        export_mp4(tools, edit, full, Event(), lambda _: None, preview=True)
        export_mp4(tools, edit, part, Event(), lambda _: None, preview=True, fragment=(1.2, 1.8))
        self.assertAlmostEqual(tools.probe(part).duration, 0.6, delta=0.04)
        self.assertAlmostEqual(tools.probe(full).duration, 3, delta=0.04)
        for t in (0.1, 0.4):
            expected = raw_video(tools, full, round(t + 1.2, 2))
            actual = raw_video(tools, part, t)
            self.assertEqual(len(actual), 192 * 108 * 3)
            self.assertLess(sum(abs(a-b) for a, b in zip(actual, expected)) / len(actual), 5)
            self.assertGreater(max(min(actual[i:i+3]) for i in range(0, len(actual), 3)), 180)

        def amplitude(path, t):
            data = capture([tools.ffmpeg, "-v", "error", "-ss", str(t), "-i", path, "-t", "0.08",
                            "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True)
            return max(abs(sample) for sample, in struct.iter_unpack("<h", data))

        self.assertGreater(amplitude(part, 0.1), 900)
        self.assertAlmostEqual(amplitude(part, 0.1), amplitude(full, 1.3), delta=350)
        self.assertGreater(amplitude(part, 0.4), amplitude(part, 0.1))

    def test_preview_interval_skips_outside_inputs_and_seeks_late_clip(self):
        source = self.tools.probe(self.source)
        missing = replace(source, path=self.root / "no-usar.mp4")
        edit = Edit(missing, 0, 2, edge=0, following_clips=(VideoClip(missing, 0, 2),) * 499
                    + (VideoClip(source, 0, 2),), sound=AudioClip(missing, 0, 2),
                    overlay=Overlay(missing, 0, 2))
        target = self.root / "final.mp4"
        args = command(self.tools, edit, target, True, fragment=(1001, 1002))
        self.assertEqual(args.count("-i"), 1)
        self.assertEqual(args[args.index("-ss") + 1], "1.000000")
        export_mp4(self.tools, edit, target, Event(), lambda _: None, preview=True, fragment=(1001, 1002))
        self.assertAlmostEqual(self.tools.probe(target).duration, 1, delta=0.05)

    def test_audio_fragment_opens_only_audible_inputs_and_crossfade_neighbors(self):
        source = self.tools.probe(self.source)
        missing = replace(source, path=self.root / "fuera.mp4")
        outgoing = replace(source, path=self.root / "saliente.mp4")
        clips = (VideoClip(missing, 0, 2),) * 498 + (
            VideoClip(outgoing, 0, 2, transition=Transition("fade", 0.5)), VideoClip(source, 0, 2))
        edit = Edit(missing, 0, 2, following_clips=clips, overlay=Overlay(missing, 0, 2),
                    sound=AudioClip(missing, 0, 2))
        end = edit.duration
        output = self.root / "final.wav"
        with patch("mi_video_studio.render.capture") as capture_command:
            extract_edit_voice(self.tools, edit, "mix", output, Event(), fragment=(end - 2, end), stereo=True)
        args = capture_command.call_args.args[0]
        self.assertEqual([args[i + 1] for i, arg in enumerate(args) if arg == "-i"], [outgoing.path, source.path])
        graph = output.with_suffix(".ffgraph").read_text(encoding="utf-8")
        self.assertIn("acrossfade=ns=24000", graph)
        self.assertTrue(all(float(args[i + 1]) < 3 for i, arg in enumerate(args[:-1]) if arg == "-ss"))
        real_clips = (*clips[:-2], replace(clips[-2], media=source), clips[-1])
        extract_edit_voice(self.tools, replace(edit, following_clips=real_clips), "mix", output, Event(),
                           fragment=(end - 2, end), stereo=True)
        with wave.open(str(output)) as audio:
            self.assertEqual(audio.getnframes(), 96000)

    def test_audio_fragment_matches_full_mix_at_sample_boundaries(self):
        from array import array
        from math import sqrt

        from mi_video_studio.trim import split_audio_at

        def media_file(name, frequency):
            path = self.root / name
            args = ["-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration=3"]
            capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=3",
                     *args, "-c:v", "libx264", "-c:a", "pcm_s16le", path])
            return self.tools.probe(path)

        video = media_file("voz.mov", 440)
        alternate = media_file("musica.mov", 780)
        silent_path = self.root / "silencioso.mp4"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=1",
                 "-c:v", "libx264", silent_path])
        silent = self.tools.probe(silent_path)
        edit = Edit(video, 0.1, 1.3, edge=0, volume=65, transition=Transition("fade", 0.3),
                    following_clips=(VideoClip(alternate, 0.1, 1.3), VideoClip(silent, 0, 1),
                                     VideoClip(video, 0.2, 1)),
                    overlay=Overlay(alternate, 0.21123, 0.7, source_start=0.15125, volume=55),
                    sound=AudioClip(alternate, 1.20325, 1.2, source_start=0.125, volume=60, fade_in=0.8, fade_out=0.55),
                    extra_audio=(AudioClip(video, 0, 2.8, muted=True),))
        edit = split_audio_at(edit, 0, 1.75)
        cancel = Event()

        def pcm(path):
            with wave.open(str(path)) as stream:
                rate, channels = stream.getframerate(), stream.getnchannels()
                values = array("h", stream.readframes(stream.getnframes()))
            return rate, channels, values

        full, partial = self.root / "entero.wav", self.root / "tramo.wav"
        cases = (("mix", True, ((0, 0.197125), (0.317125, 0.548875), (0.973125, 1.101875),
                                (1.61125, 1.893125), (2.637125, 2.813125), (3.73125, edit.duration))),
                 (None, False, ((1.093125, 1.246875), (2.637125, 2.813125))),
                 (0, False, ((0.1125, 0.2375), (1.56125, 1.663125))),
                 (1, False, ((0.1125, 0.2375),)))
        for source, stereo, ranges in cases:
            extract_edit_voice(self.tools, edit, source, full, cancel, stereo=stereo)
            rate, channels, total = pcm(full)
            self.assertEqual((rate, channels), (48000, 2) if stereo else (16000, 1))
            for start, end in ranges:
                with self.subTest(source=source, start=start, end=end):
                    extract_edit_voice(self.tools, edit, source, partial, cancel, fragment=(start, end), stereo=stereo)
                    actual_rate, actual_channels, samples = pcm(partial)
                    expected = total[round(start * rate) * channels:round(end * rate) * channels]
                    self.assertEqual((actual_rate, actual_channels, len(samples)), (rate, channels, len(expected)))
                    error = sqrt(sum((a - b) ** 2 for a, b in zip(samples, expected, strict=True)) / len(samples))
                    level = sqrt(sum(value ** 2 for value in expected) / len(expected))
                    self.assertLessEqual(error, level * 0.03 if level else 0)
                    if source == 1:
                        self.assertGreater(level, 1000)
        with self.assertRaisesRegex(MediaError, "Selecciona una pista"):
            extract_edit_voice(self.tools, edit, 5, partial, cancel, fragment=(0, 0.3))

        loud_path = self.root / "tono-fuerte.wav"
        capture([self.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000:duration=1", "-af", "volume=7", loud_path])
        loud = self.tools.probe(loud_path)
        limited = Edit(silent, 0, 1, sound=AudioClip(loud, 0, 1), extra_audio=(AudioClip(loud, 0, 0.9),))
        extract_edit_voice(self.tools, limited, "mix", full, cancel, stereo=True)
        _, _, total = pcm(full)
        start, end = 0.92, 0.98
        extract_edit_voice(self.tools, limited, "mix", partial, cancel, fragment=(start, end), stereo=True)
        _, _, samples = pcm(partial)
        expected = total[round(start * 96000):round(end * 96000)]
        self.assertLess(max(abs(a - b) for a, b in zip(samples, expected, strict=True)), 3)

    def test_chroma_and_overlay_audio_follow_layer_timing(self):
        tools = self.tools
        source = tools.probe(self.source)
        green = self.root / "verde.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "color=lime:s=108x108:r=30:d=1,drawbox=34:34:40:40:red:fill",
                 "-f", "lavfi", "-i", "sine=frequency=880:duration=1", "-c:v", "libx264", "-c:a", "aac", green])
        layer = Overlay(tools.probe(green), 0.35, 0.6, 65, 50, 50, 100, True)
        target = self.root / "chroma.mp4"
        export_mp4(tools, Edit(source, 0, 1.5, "1:1", 0, volume=0, overlay=layer), target, Event(), lambda _: None)
        frame = raw_video(tools, target, 0.55)
        red = (54 * 108 + 54) * 3
        blue = (30 * 108 + 30) * 3
        self.assertGreater(frame[red], 180)
        self.assertGreater(frame[blue + 2], 180)

        def amplitude(time):
            data = subprocess.check_output([tools.ffmpeg, "-v", "error", "-ss", str(time), "-i", target,
                                            "-t", "0.06", "-vn", "-f", "s16le", "-"])
            return max(abs(sample) for (sample,) in struct.iter_unpack("<h", data))

        self.assertLess(amplitude(0.1), 40)
        self.assertGreater(amplitude(0.55), 1000)
        self.assertLess(amplitude(1.12), 40)

    def test_custom_chroma_preserves_original_alpha_and_multiplies_opacity_in_frame_and_mp4(self):
        tools = self.tools
        base = tools.probe(self.source)
        raw, foreground = self.root / "chroma.rgba", self.root / "chroma alfa.png"
        raw.write_bytes((bytes((255, 0, 255, 255)) * 32 + bytes((255, 0, 0, 128)) * 32
                         + bytes((0, 0, 0, 0)) * 32) * 54)
        capture([tools.ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "96x54",
                 "-i", raw, "-frames:v", "1", "-threads", "1", foreground])
        layer = Overlay(tools.probe(foreground), 0, 1, scale=100, chroma=True, opacity=80,
                        chroma_settings=ChromaSettings("#FF00FF", 9, 4))
        self.assertTrue(layer.media.alpha)
        edit = Edit(base, 0, 1, edge=0, overlay=layer)
        still = self.root / "chroma monitor.png"
        still.write_bytes(render_frame(tools, edit, 0.3, Event()))
        mp4 = export_mp4(tools, edit, self.root / "chroma alfa.mp4", Event(), lambda _: None)

        def pixels(path, time):
            frame = raw_video(tools, path, time)
            center = base.height // 2 * base.width
            return tuple(frame[(center + x) * 3:(center + x + 1) * 3] for x in (32, 96, 160))

        monitor, output = pixels(still, 0), pixels(mp4, 0.3)
        for removed, mixed, transparent in (monitor, output):
            self.assertLess(removed[0], 20)
            self.assertGreater(removed[2], 225)
            self.assertTrue(80 <= mixed[0] <= 120 and 135 <= mixed[2] <= 175, mixed)
            self.assertLess(transparent[0], 20)
            self.assertGreater(transparent[2], 225)
        self.assertTrue(all(abs(a - b) <= 8 for pixel_a, pixel_b in zip(monitor, output)
                            for a, b in zip(pixel_a, pixel_b)))

    def test_overlay_loop_keeps_picture_and_audio_phase_in_preview_export_and_trim(self):
        from mi_video_studio.trim import cut_at_head

        tools = self.tools
        cancel, progress = Event(), lambda _: None
        base, source = self.root / "loop base.mp4", self.root / "loop fuente.nut"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                 "-c:v", "libx264", base])
        capture([tools.ffmpeg, "-v", "error", "-filter_complex_threads", "1", "-f", "lavfi", "-i",
                 "color=red@0.5:s=96x54:r=25:d=0.4,format=yuva420p", "-f", "lavfi", "-i",
                 "color=lime@0.5:s=96x54:r=25:d=0.4,format=yuva420p", "-f", "lavfi", "-i",
                 "sine=frequency=330:r=48000:d=0.4", "-f", "lavfi", "-i", "sine=frequency=660:r=48000:d=0.4",
                 "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a]concat=n=2:v=0:a=1[a]",
                 "-map", "[v]", "-map", "[a]", "-c:v", "ffv1", "-threads", "1", "-c:a", "pcm_s16le", source])
        original = source.read_bytes()
        foreground = tools.probe(source)
        self.assertTrue(foreground.alpha)
        layer = Overlay(foreground, 0.3, 1.1, scale=60, x=50, y=50, source_start=0.2, loop=OverlayLoop(0.4))
        edit = Edit(tools.probe(base), 0, 2, edge=0, overlay=layer)
        full = export_mp4(tools, edit, self.root / "loop mp4.mp4", cancel, progress)
        fragment = export_mp4(tools, edit, self.root / "loop tramo.mp4", cancel, progress,
                              preview=True, fragment=(0.6, 1.3))

        def color(path, time):
            frame = raw_video(tools, path, time)
            at = (45 * 160 + 80) * 3
            return frame[at:at + 3]

        for time, expected in ((0.40, 0), (0.57, 1), (0.73, 0), (0.97, 1), (1.33, 1), (1.47, 2)):
            with self.subTest(time=time):
                point = round(time * 30) / 30
                still = self.root / "loop monitor.png"
                still.write_bytes(render_frame(tools, edit, point, cancel))
                result = color(full, point)
                self.assertLess(max(abs(a - b) for a, b in zip(result, color(still, 0))), 12)
                if 0.6 <= point < 1.3:
                    self.assertLess(max(abs(a - b) for a, b in zip(result, color(fragment, point - 0.6))), 12)
                if expected == 2:
                    self.assertGreater(result[2], 225)
                else:
                    self.assertGreater(result[expected], 100)
                    self.assertLess(result[1 - expected], 30)
                    self.assertGreater(result[2], 105)

        single = cut_at_head(edit, 0.6, from_left=True, selection=("overlay", 0))
        self.assertAlmostEqual(single.overlay.source_start, 0.2)
        self.assertAlmostEqual(single.overlay.loop.offset, 0.3)
        trimmed = export_mp4(tools, single, self.root / "loop recorte.mp4", cancel, progress)
        self.assertLess(max(abs(a - b) for a, b in zip(color(full, 0.63), color(trimmed, 0.63))), 12)

        def pcm(effective, name, fragment=None):
            target = self.root / f"{name}.wav"
            extract_edit_voice(tools, effective, "mix", target, cancel, fragment=fragment, stereo=True)
            with wave.open(str(target), "rb") as audio:
                return audio.readframes(audio.getnframes())

        mixed = pcm(edit, "loop mezcla")
        self.assertEqual(pcm(edit, "loop audio tramo", fragment=(0.6, 1.3)),
                         mixed[round(0.6 * 48000) * 4:round(1.3 * 48000) * 4])
        self.assertEqual(pcm(single, "loop audio recortado", fragment=(0.6, 1.3)),
                         mixed[round(0.6 * 48000) * 4:round(1.3 * 48000) * 4])

        def crossings(time):
            samples = tuple(first for first, _ in struct.iter_unpack("<hh", mixed[round(time * 48000) * 4:
                                                                                round((time + 0.12) * 48000) * 4]))
            return sum(a <= 0 < b for a, b in zip(samples, samples[1:]))

        self.assertTrue(37 <= crossings(0.36) <= 42)
        self.assertTrue(75 <= crossings(0.53) <= 82)
        self.assertEqual(crossings(0.76), crossings(0.36))
        silent_edit = edit.with_overlays((replace(layer, volume=0),))
        self.assertFalse(any(pcm(silent_edit, "loop silenciado", fragment=(0.6, 0.9))))
        with patch("mi_video_studio.library.library_root", return_value=self.root / "biblioteca loop"):
            entry = save_asset(foreground, "Capa repetida", "", "", cancel, progress,
                               settings=MemeSettings.from_overlay(single.overlay))
            stored, = list_entries()
            self.assertEqual(stored, entry)
            self.assertEqual(stored.settings.overlay(foreground, chroma=False).loop, single.overlay.loop)
        self.assertEqual(source.read_bytes(), original)

    def test_caption_height_moves_text_in_frame_and_mp4(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        tools = self.tools
        source = tools.probe(self.source)
        original = Edit(source, 0, 1, edge=0, cues=(Cue(0, 1, "ALTURA"),))
        higher = replace(original, caption_height=40)

        def text_row(path, time=0):
            pixels = raw_video(tools, path, time)
            rows = [index // source.width for index, (r, g, b) in
                    enumerate(zip(pixels[0::3], pixels[1::3], pixels[2::3]))
                    if r > 180 and g > 180 and b > 180]
            self.assertTrue(rows)
            return sum(rows) / len(rows)

        default_frame, raised_frame, target = [self.root / name for name in ("default.png", "alto.png", "alto.mp4")]
        default_frame.write_bytes(render_frame(tools, original, 0.5, Event()))
        raised_frame.write_bytes(render_frame(tools, higher, 0.5, Event()))
        export_mp4(tools, higher, target, Event(), lambda _: None)
        self.assertGreater(text_row(default_frame) - text_row(raised_frame), 25)
        self.assertAlmostEqual(text_row(target, 0.5), text_row(raised_frame), delta=3)

    def test_caption_layout_agrees_in_monitor_canvas_and_export(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        tools = self.tools
        root = self.root / "estilo-avanzado"
        root.mkdir()
        path = root / "fondo-azul.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:d=1:r=30",
                 "-c:v", "libx264", path])
        original = path.read_bytes()
        media = tools.probe(path)
        style = replace(CaptionStyle.from_base("Clásico"), size=12, outline=0, shadow=0, text_opacity=65,
                        background_color="#FF0000", background_opacity=50, horizontal_position=30,
                        character_spacing=25)
        edit = Edit(media, 0, 1, edge=0, style=style, cues=(Cue(0, 1, "ESTILO"),), caption_height=35)

        def rgba(filename, data):
            png = root / filename
            png.write_bytes(data)
            return capture([tools.ffmpeg, "-v", "error", "-i", png, "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "rgba", "-"], binary=True)

        def bounds(frame):
            points = [i // 4 for i in range(0, len(frame), 4) if frame[i] > 70 and frame[i + 1] < 32]
            self.assertTrue(points)
            xs, ys = [i % 320 for i in points], [i // 320 for i in points]
            return min(xs), max(xs), min(ys), max(ys)

        baked = rgba("estilo.png", render_frame(tools, edit, 0.5, Event()))
        plain = rgba("juntas.png", render_frame(tools, replace(edit, style=replace(style, character_spacing=0)),
                                                 0.5, Event()))
        baseline = bounds(baked)
        self.assertAlmostEqual((baseline[0] + baseline[1]) / 2, 96, delta=4)
        tight = bounds(plain)
        self.assertGreater(baseline[1] - baseline[0], tight[1] - tight[0] + 12)
        for alignment, point in (("left", 64), ("right", 256)):
            alternate = replace(edit, style=replace(style, alignment=alignment, horizontal_position=point * 100 // 320))
            region = bounds(rgba(f"{alignment}.png", render_frame(tools, alternate, 0.5, Event())))
            self.assertAlmostEqual(region[0 if alignment == "left" else 1], point, delta=7)

        separate = render_frame(tools, edit, 0.5, Event(), separate_text=True)
        caption = rgba("capa.png", separate.captions)
        background = rgba("base.png", separate.background)
        box_pixels = [i for i in range(0, len(caption), 4) if 120 <= caption[i + 3] <= 136 and caption[i] > 80
                      and all(caption[i + step:i + step + 4] == caption[i:i + 4]
                              for step in (-1280, -4, 4, 1280))]
        self.assertTrue(box_pixels)
        self.assertGreater(max(caption[3::4]), 180)
        for index in box_pixels[::max(1, len(box_pixels) // 12)]:
            alpha = caption[index + 3] / 255
            for shift in range(3):
                mixed = caption[index + shift] + background[index + shift] * (1 - alpha)
                self.assertAlmostEqual(mixed, baked[index + shift], delta=5,
                                       msg=(index // 4, caption[index:index + 4], background[index:index + 4],
                                            baked[index:index + 4]))

        output = root / "estilo-avanzado.mp4"
        export_mp4(tools, edit, output, Event(), lambda _: None)
        colored = raw_video(tools, output, 0.5)
        mp4 = b"".join(colored[index:index + 3] + b"\xff" for index in range(0, len(colored), 3))
        for exported, reference in zip(bounds(mp4), baseline):
            self.assertAlmostEqual(exported, reference, delta=3)
        self.assertEqual(path.read_bytes(), original)

    def test_caption_groups_and_word_color_match_exported_frames(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "grupos-subtitulos"
        root.mkdir()
        media = self.tools.probe(self.source)
        style = replace(CaptionStyle.from_base("Clásico"), size=12, shadow=0, outline=0,
                        words_per_group=1, letter_case="upper")
        cue = Cue(0, 1, "Rojo Blanco", (Word(0, 0.5, "Rojo", "#FF0000"), Word(0.5, 1, "Blanco")))
        edit = Edit(media, 0, 1, edge=0, cues=(cue,), style=style)
        target = root / "grupos.mp4"
        export_mp4(self.tools, edit, target, Event(), lambda _: None)
        for index, time in enumerate((0.25, 0.75)):
            monitor = root / f"monitor-{index}.png"
            monitor.write_bytes(render_frame(self.tools, edit, time, Event()))
            for path, position in ((target, time), (monitor, 0)):
                rgb = raw_video(self.tools, path, position)
                pixels = tuple(zip(rgb[0::3], rgb[1::3], rgb[2::3]))
                red = sum(r > 185 and g < 70 and b < 70 for r, g, b in pixels)
                white = sum(min(r, g, b) > 185 for r, g, b in pixels)
                self.assertGreater((red, white)[index], 30)
                self.assertLess((white, red)[index], 8)

    def test_caption_fades_match_in_monitor_full_export_and_preview_fragment(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "fundidos-subtitulos"
        root.mkdir()
        media = self.tools.probe(self.source)
        original = media.path.read_bytes()
        style = replace(CaptionStyle.from_base("Resaltado"), size=13, outline=0, shadow=0, text_opacity=70,
                        background_color="#FF0000", background_opacity=60, fade_in_ms=500, fade_out_ms=400)
        cue = Cue(0.4, 1.8, "Uno Dos Tres", (Word(0.4, 0.65, "Uno"), Word(0.65, 1.2, "Dos"),
                                             Word(1.2, 1.8, "Tres")))
        edit = Edit(media, 0, 2, edge=0, cues=(cue,), style=style)
        self.assertAlmostEqual(caption_frame_time(edit, 0.4), 13 / 30)
        whole, excerpt = root / "completo.mp4", root / "tramo.mp4"
        export_mp4(self.tools, edit, whole, Event(), lambda _: None)
        export_mp4(self.tools, edit, excerpt, Event(), lambda _: None, preview=True, fragment=(0.6, 1.8))

        frames = (12, 18, 22, 30, 48, 53)
        screenshots = []
        for frame in frames:
            png = root / f"monitor-{frame}.png"
            png.write_bytes(render_frame(self.tools, edit, frame / 30, Event()))
            screenshots.append(raw_video(self.tools, png, 0))
        steady = screenshots[3]
        stride = media.width * 3
        points = [i for i in range(stride, len(steady) - stride, 3) if steady[i] > 140 and steady[i + 1] < 25
                  and all(steady[i + step:i + step + 3] == steady[i:i + 3] for step in (-stride, -6, 6, stride))]
        self.assertTrue(points)
        point = points[len(points) // 2]
        red = [rgb[point] for rgb in screenshots]
        self.assertLess(red[0], 8)
        self.assertTrue(30 < red[1] < red[2] < red[3])
        self.assertTrue(5 < red[5] < red[4] < red[3])
        self.assertGreater(max(screenshots[3][1::3]), max(screenshots[1][1::3]) + 45)
        for index, frame in enumerate(frames):
            full = raw_video(self.tools, whole, frame / 30)
            self.assertAlmostEqual(full[point], red[index], delta=9)
            if frame >= 18:
                partial = raw_video(self.tools, excerpt, (frame - 18) / 30)
                self.assertAlmostEqual(partial[point], red[index], delta=12)
        self.assertEqual(media.path.read_bytes(), original)

    def test_progressive_highlight_keeps_word_phase_in_monitor_and_fragment(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "resaltado-progresivo"
        root.mkdir()
        media = self.tools.probe(self.source)
        original = media.path.read_bytes()
        style = replace(CaptionStyle.from_base("Resaltado"), progressive_highlight=True, words_per_group=2,
                        size=13, outline=0, shadow=0, highlight="#00FF00", fade_in_ms=60, fade_out_ms=60)
        words = (Word(0.15, 0.55, "OOOO"), Word(0.70, 1.10, "OOOO"), Word(1.25, 1.60, "OOOO", "#FF0000"),
                 Word(1.70, 1.95, "OOOO"))
        edit = Edit(media, 0, 2, edge=0, cues=(Cue(0.15, 1.95, "OOOO OOOO OOOO OOOO", words),), style=style)
        whole, excerpt = root / "completo.mp4", root / "tramo.mp4"
        export_mp4(self.tools, edit, whole, Event(), lambda _: None)
        export_mp4(self.tools, edit, excerpt, Event(), lambda _: None, preview=True, fragment=(7 / 30, 2))

        def colors(rgb):
            left = right = red = 0
            for pixel, (r, g, b) in enumerate(zip(rgb[0::3], rgb[1::3], rgb[2::3])):
                if g > 145 and r < 105 and b < 120:
                    if pixel % media.width < media.width // 2:
                        left += 1
                    else:
                        right += 1
                red += r > 145 and g < 105 and b < 120
            return left, right, red

        frames = (7, 13, 19, 25, 29, 43, 54)
        observed = []
        for frame in frames:
            png = root / f"monitor-{frame}.png"
            png.write_bytes(render_frame(self.tools, edit, frame / 30, Event()))
            expected = colors(raw_video(self.tools, png, 0))
            observed.append(expected)
            for path, time in ((whole, frame / 30), (excerpt, (frame - 7) / 30)):
                for actual, count in zip(colors(raw_video(self.tools, path, time)), expected):
                    self.assertAlmostEqual(actual, count, delta=max(12, count * 0.16))

        left = [point[0] for point in observed]
        right = [point[1] for point in observed]
        self.assertTrue(5 < left[0] < left[1] < left[2], observed)
        self.assertTrue(all(count < 6 for count in right[:3]), observed)
        self.assertAlmostEqual(left[3], left[2], delta=3)
        self.assertTrue(5 < right[3] < right[4], observed)
        self.assertEqual(observed[5][:2], (0, 0))
        self.assertGreater(observed[5][2], 40)
        self.assertGreater(observed[6][1], 15)
        self.assertGreater(observed[6][2], 40)
        self.assertEqual(media.path.read_bytes(), original)

    def test_caption_zoom_agrees_in_monitor_export_and_preview_fragment(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "zoom-subtitulos"
        root.mkdir()
        media = self.tools.probe(self.source)
        original = media.path.read_bytes()
        style = replace(CaptionStyle.from_base("Resaltado"), size=15, outline=0, shadow=0, highlight="#FFFFFF",
                        zoom_in_ms=800, zoom_start=50, fade_in_ms=85, fade_out_ms=160, horizontal_position=58)
        cue = Cue(0.2, 1.8, "OOOO OOOO", (Word(0.2, 0.55, "OOOO"), Word(0.6, 1.8, "OOOO")))
        edit = Edit(media, 0, 2, edge=0, cues=(cue,), style=style, caption_height=25)
        whole, fragment = root / "completo.mp4", root / "tramo.mp4"
        export_mp4(self.tools, edit, whole, Event(), lambda _: None)
        export_mp4(self.tools, edit, fragment, Event(), lambda _: None, preview=True, fragment=(0.3, 1.6))

        def bounds(rgb):
            points = [pixel % media.width for pixel, channels in enumerate(zip(rgb[0::3], rgb[1::3], rgb[2::3]))
                      if min(channels) > 160]
            self.assertTrue(points)
            return min(points), max(points)

        widths, centers = [], []
        for frame in (9, 15, 19, 25, 36, 42):
            png = root / f"monitor-{frame}.png"
            png.write_bytes(render_frame(self.tools, edit, frame / 30, Event()))
            left, right = bounds(raw_video(self.tools, png, 0))
            widths.append(right - left + 1)
            centers.append((left + right) / 2)
            for path, time in ((whole, frame / 30), (fragment, (frame - 9) / 30)):
                x1, x2 = bounds(raw_video(self.tools, path, time))
                self.assertAlmostEqual(x1, left, delta=3)
                self.assertAlmostEqual(x2, right, delta=3)
        self.assertTrue(all(left < right for left, right in zip(widths[:4], widths[1:5])), widths)
        self.assertEqual(widths[-1], widths[-2])
        self.assertTrue(all(abs(center - media.width * 0.58) <= 4 for center in centers), centers)
        self.assertEqual(media.path.read_bytes(), original)

    def test_caption_bounce_after_zoom_agrees_in_monitor_export_and_fragment(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "rebote-subtitulos"
        root.mkdir()
        media = self.tools.probe(self.source)
        original = media.path.read_bytes()
        style = replace(CaptionStyle.from_base("Resaltado"), size=15, outline=0, shadow=0, highlight="#FFFFFF",
                        zoom_in_ms=180, zoom_start=60, bounce_in_ms=640, bounce_peak=136, fade_in_ms=80)
        cue = Cue(0.2, 1.8, "OOOO OOOO", (Word(0.2, 0.55, "OOOO"), Word(0.62, 1.8, "OOOO")))
        edit = Edit(media, 0, 2, edge=0, cues=(cue,), style=style, caption_height=25)
        whole, fragment = root / "completo.mp4", root / "tramo.mp4"
        export_mp4(self.tools, edit, whole, Event(), lambda _: None)
        export_mp4(self.tools, edit, fragment, Event(), lambda _: None, preview=True, fragment=(0.3, 1.6))

        def span(rgb):
            points = [pixel % media.width for pixel, channels in enumerate(zip(rgb[0::3], rgb[1::3], rgb[2::3]))
                      if min(channels) > 165]
            self.assertTrue(points)
            return max(points) - min(points) + 1

        widths = []
        for frame in (9, 16, 18, 25, 34, 40):
            png = root / f"monitor-{frame}.png"
            png.write_bytes(render_frame(self.tools, edit, frame / 30, Event()))
            expected = span(raw_video(self.tools, png, 0))
            widths.append(expected)
            for path, time in ((whole, frame / 30), (fragment, (frame - 9) / 30)):
                self.assertAlmostEqual(span(raw_video(self.tools, path, time)), expected, delta=5)
        small, rising, peak, dip, steady, last = widths
        self.assertTrue(small < dip < steady < rising < peak, widths)
        self.assertGreater(peak, steady * 1.2)
        self.assertEqual(steady, last)
        self.assertEqual(media.path.read_bytes(), original)

    def test_vertical_caption_slide_matches_monitor_full_export_and_fragment(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "desplazamiento-subtitulos"
        root.mkdir()
        media = self.tools.probe(self.source)
        original = media.path.read_bytes()
        style = replace(CaptionStyle.from_base("Resaltado"), size=15, outline=0, shadow=0, highlight="#FFFFFF",
                        slide_in_ms=660, slide_offset=22, alignment="right", horizontal_position=70)
        cue = Cue(0.15, 1.8, "OOOO OOOO", (Word(0.15, 0.5, "OOOO"), Word(0.6, 1.8, "OOOO")))
        edit = Edit(media, 0, 2, edge=0, cues=(cue,), style=style, caption_height=30)
        whole, fragment = root / "completo.mp4", root / "tramo.mp4"
        export_mp4(self.tools, edit, whole, Event(), lambda _: None)
        export_mp4(self.tools, edit, fragment, Event(), lambda _: None, preview=True, fragment=(0.2, 1.5))

        def bounds(rgb):
            indices = [pixel for pixel, channels in enumerate(zip(rgb[0::3], rgb[1::3], rgb[2::3]))
                       if min(channels) > 165]
            self.assertTrue(indices)
            return max(pixel % media.width for pixel in indices), max(indices) // media.width

        def monitor(name, scene, frame):
            png = root / f"{name}.png"
            png.write_bytes(render_frame(self.tools, scene, frame / 30, Event()))
            return bounds(raw_video(self.tools, png, 0))

        resting = monitor("reposo", replace(edit, style=replace(style, slide_in_ms=0)), 27)
        values = []
        for frame in (6, 11, 16, 20, 27, 36):
            expected = monitor(f"monitor-{frame}", edit, frame)
            values.append(expected[1])
            self.assertAlmostEqual(expected[0], resting[0], delta=2)
            for path, time in ((whole, frame / 30), (fragment, (frame - 6) / 30)):
                for actual, reference in zip(bounds(raw_video(self.tools, path, time)), expected):
                    self.assertAlmostEqual(actual, reference, delta=3)
        self.assertTrue(all(before > after for before, after in zip(values[:4], values[1:5])), values)
        self.assertGreater(values[0] - values[4], 18)
        self.assertAlmostEqual(values[4], resting[1], delta=2)
        self.assertEqual(values[4], values[5])
        above = replace(edit, style=replace(style, slide_offset=-22))
        self.assertLess(monitor("desde-arriba", above, 6)[1], resting[1] - 18)
        self.assertEqual(media.path.read_bytes(), original)

    def test_caption_writing_matches_monitor_full_export_and_fragment(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        root = self.root / "escritura-subtitulos"
        root.mkdir()
        media = self.tools.probe(self.source)
        original = media.path.read_bytes()
        style = replace(CaptionStyle.from_base("Resaltado"), size=15, outline=0, shadow=0,
                        highlight="#FFFFFF", type_on_ms=1000)
        cue = Cue(0.2, 1.8, "OOOO OOOO", (Word(0.2, 0.5, "OOOO"), Word(0.6, 1.8, "OOOO")))
        edit = Edit(media, 0, 2, edge=0, cues=(cue,), style=style)
        whole, fragment = root / "completo.mp4", root / "tramo.mp4"
        export_mp4(self.tools, edit, whole, Event(), lambda _: None)
        export_mp4(self.tools, edit, fragment, Event(), lambda _: None, preview=True, fragment=(0.3, 1.6))

        def bounds(rgb):
            columns = [pixel % media.width for pixel, channels in enumerate(zip(rgb[::3], rgb[1::3], rgb[2::3]))
                       if min(channels) > 165]
            self.assertTrue(columns)
            return min(columns), max(columns)

        def monitor(name, scene, frame):
            png = root / f"{name}.png"
            png.write_bytes(render_frame(self.tools, scene, frame / 30, Event()))
            return raw_video(self.tools, png, 0)

        resting = bounds(monitor("reposo", replace(edit, style=replace(style, type_on_ms=0)), 41))
        ends = []
        for frame in (9, 16, 26, 41):
            expected = bounds(monitor(f"monitor-{frame}", edit, frame))
            ends.append(expected[1])
            self.assertAlmostEqual(expected[0], resting[0], delta=1)
            for path, time in ((whole, frame / 30), (fragment, (frame - 9) / 30)):
                for actual, reference in zip(bounds(raw_video(self.tools, path, time)), expected):
                    self.assertAlmostEqual(actual, reference, delta=2)
        self.assertTrue(all(left < right for left, right in zip(ends, ends[1:])), ends)
        self.assertEqual(ends[-1], resting[1])

        progressive = replace(edit, style=replace(style, progressive_highlight=True, highlight="#00FF00"))
        rgb = monitor("progresivo", progressive, 26)
        self.assertGreater(sum(g > 150 and r < 110 for r, g in zip(rgb[::3], rgb[1::3])), 20)
        self.assertLess(bounds(rgb)[1], resting[1])
        self.assertEqual(media.path.read_bytes(), original)

    def test_video_overlay_uses_cut_source_start_in_preview_and_export(self):
        tools = self.tools
        layer_file = self.root / "capa con inicio.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "color=red:s=108x108:r=30:d=1,drawbox=color=lime:t=fill:enable='gte(t,0.5)'",
                 "-c:v", "libx264", layer_file])
        edit = Edit(tools.probe(self.source), 0, 0.5, "1:1", 0,
                    overlay=Overlay(tools.probe(layer_file), 0, 0.4, 100, 50, 50, source_start=0.55))
        target = self.root / "capa recortada.mp4"
        preview = self.root / "capa recortada.png"
        export_mp4(tools, edit, target, Event(), lambda _: None)
        preview.write_bytes(render_frame(tools, edit, 0, Event()))
        center = (108 * 54 + 54) * 3
        for path in (target, preview):
            frame = raw_video(tools, path, 0)
            self.assertGreater(frame[center + 1], 180)
            self.assertLess(frame[center], 60)

    def test_cancel_and_source_collision(self):
        source = self.tools.probe(self.source)
        edit = Edit(source, 0, 1, edge=0)
        cancel = Event()
        cancel.set()
        target = self.root / "cancelado.mp4"
        with self.assertRaises(Cancelled):
            export_mp4(self.tools, edit, target, cancel, lambda _: None)
        self.assertFalse(target.exists())
        with self.assertRaisesRegex(MediaError, "originales"):
            export_mp4(self.tools, edit, self.source, Event(), lambda _: None, overwrite=True)

    def test_existing_output_requires_explicit_permission(self):
        target = self.root / "existente.mp4"
        target.write_bytes(b"conservar")
        edit = Edit(self.tools.probe(self.source), 0, 1, edge=0)
        with self.assertRaisesRegex(MediaError, "ya existe"):
            export_mp4(self.tools, edit, target, Event(), lambda _: None)
        self.assertEqual(target.read_bytes(), b"conservar")

    def test_quick_sync_encodes_composed_1080p_with_subtitles_and_audio(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        tools = self.tools
        source = tools.probe(self.source)
        visible = Overlay(tools.probe(self.layer), 0, 0.9, 20, 50, 40)
        edit = Edit(source, 0, 0.85, "16:9", 1080, overlay=visible, cues=(Cue(0.25, 1.25, "TEXTO"),),
                    transition=Transition("fade", 0.2), following_clips=(VideoClip(source, 0.9, 1.75),))
        cancel = Event()
        if not quick_sync_available(tools, edit.dimensions(), edit.fps, cancel):
            self.skipTest("Quick Sync no pudo codificar en este equipo")
        target = self.root / "quick-sync.mp4"
        encoders = []
        export_mp4(tools, edit, target, cancel, lambda _: None, encoder=H264Encoder.QUICK_SYNC,
                   on_encoder=encoders.append)
        self.assertEqual(encoders, [H264Encoder.QUICK_SYNC])
        info = tools.probe(target)
        self.assertEqual((info.width, info.height, info.codec, info.has_audio), (1920, 1080, "h264", True))
        frame = raw_video(tools, target, 0.5)
        center = (432 * info.width + info.width // 2) * 3
        self.assertGreater(frame[center], 180)
        bottom = frame[-info.width * 220 * 3:]
        self.assertTrue(any(red > 185 and green > 185 and blue > 185
                            for red, green, blue in zip(bottom[::3], bottom[1::3], bottom[2::3])))

    def test_unavailable_quick_sync_selects_cpu_before_starting_render(self):
        target = self.root / "quick-sync-sin-dispositivo.mp4"
        edit = Edit(self.tools.probe(self.source), 0, 1, edge=0)
        encoders = []
        with patch("mi_video_studio.render.quick_sync_available", return_value=False) as probe:
            export_mp4(self.tools, edit, target, Event(), lambda _: None, encoder=H264Encoder.QUICK_SYNC,
                       on_encoder=encoders.append)
        probe.assert_called_once()
        self.assertEqual(encoders, [H264Encoder.CPU])
        self.assertTrue(self.tools.probe(target).has_audio)

    def test_failed_quick_sync_render_retries_cpu_without_publishing_partial_output(self):
        target = self.root / "quick-sync-reintento.mp4"
        target.write_bytes(b"archivo anterior")
        source_hash = hashlib.sha256(self.source.read_bytes()).digest()
        edit = Edit(self.tools.probe(self.source), 0, 1, edge=0)
        encoders, updates = [], []

        def failed_encoding(tools, requested_edit, output, preview, encoder):
            self.assertEqual(target.read_bytes(), b"archivo anterior")
            args = command(tools, requested_edit, output, preview, encoder)
            if encoder == H264Encoder.QUICK_SYNC:
                output.write_bytes(b"parcial")
                args[args.index("-c:v") + 1] = "mvs_codificador_inexistente"
            else:
                self.assertFalse(output.exists())
            return args

        with patch("mi_video_studio.render.quick_sync_available", return_value=True), \
                patch("mi_video_studio.render.command", side_effect=failed_encoding):
            export_mp4(self.tools, edit, target, Event(), updates.append, overwrite=True,
                       encoder=H264Encoder.QUICK_SYNC, on_encoder=encoders.append)
        self.assertEqual(encoders, [H264Encoder.QUICK_SYNC, H264Encoder.CPU])
        self.assertIn(0, updates)
        self.assertEqual(updates[-1], 100)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(), source_hash)
        self.assertTrue(self.tools.probe(target).has_audio)

    def test_quick_sync_cancellation_never_starts_cpu_or_replaces_target(self):
        target = self.root / "quick-sync-cancelado.mp4"
        target.write_bytes(b"archivo anterior")
        edit = Edit(self.tools.probe(self.source), 0, 1, edge=0)
        cancel = Event()
        encoders = []

        def stop(encoder):
            encoders.append(encoder)
            cancel.set()

        with patch("mi_video_studio.render.quick_sync_available", return_value=True):
            with self.assertRaises(Cancelled):
                export_mp4(self.tools, edit, target, cancel, lambda _: None, overwrite=True,
                           encoder=H264Encoder.QUICK_SYNC, on_encoder=stop)
        self.assertEqual(encoders, [H264Encoder.QUICK_SYNC])
        self.assertEqual(target.read_bytes(), b"archivo anterior")

    def test_caption_audio_fragment_keeps_the_timeline_offset_and_source(self):
        tools = self.tools
        tone = self.root / "fragmento-origen.wav"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=620:duration=1", tone])
        media = tools.probe(self.source)
        edit = Edit(media, 0, 1.5, edge=0, sound=AudioClip(tools.probe(tone), 0.5, 0.7, name="Voz"))
        for source in (None, 0, "mix"):
            with self.subTest(source=source):
                target = self.root / f"fragmento-{source}.wav"
                extract_edit_voice(tools, edit, source, target, Event(), fragment=(0.25, 0.75))
                with wave.open(str(target)) as audio:
                    self.assertEqual(audio.getnframes(), 8000)
                    early = audio.readframes(3200)
                    tail = audio.readframes(4800)
                peak = max(abs(sample) for (sample,) in struct.iter_unpack("<h", early))
                self.assertEqual(peak == 0, source == 0)
                self.assertTrue(any(tail))

    def test_audio_track_trim_fades_and_delay(self):
        tools = self.tools
        music = self.root / "tono.wav"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=660:duration=2", music])
        source = tools.probe(self.source)
        still = tools.probe(self.layer)
        clip = AudioClip(tools.probe(music), 0.35, 0.8, 0.15, 100, 0.25, 0.25)
        target = self.root / "con pista.mp4"
        edit = Edit(source, 0, 1.5, edge=0, volume=0, overlay=Overlay(still, 0, 0.4), sound=clip)
        export_mp4(tools, edit, target, Event(), lambda _: None)

        def amplitude(position):
            data = subprocess.check_output([tools.ffmpeg, "-v", "error", "-ss", str(position), "-i", target,
                                            "-t", "0.03", "-vn", "-f", "s16le", "-"])
            return max(abs(sample) for (sample,) in struct.iter_unpack("<h", data))

        self.assertLess(amplitude(0.1), 40)
        self.assertLess(amplitude(0.36), amplitude(0.7) / 3)
        self.assertGreater(amplitude(0.7), 1000)
        self.assertLess(amplitude(1.1), amplitude(0.7) / 3)
        self.assertLess(amplitude(1.24), 40)

    def test_join_mixed_clips_with_global_overlay_and_voice(self):
        tools = self.tools
        silent_path = self.root / "vertical sin sonido.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=94x166:r=24:d=1.3",
                 "-c:v", "libx264", silent_path])
        silent = tools.probe(silent_path)
        blue = tools.probe(self.source)
        overlay = Overlay(tools.probe(self.layer), 0.57, 0.25, 40, 50, 50)
        edit = Edit(silent, 0.12, 0.55, "16:9", 0, overlay=overlay,
                    following_clips=(VideoClip(blue, 0.22, 0.714), VideoClip(silent, 0.71, 1.16)))
        target = self.root / "montaje.mp4"
        export_mp4(tools, edit, target, Event(), lambda _: None)
        media = tools.probe(target)
        self.assertTrue(media.has_audio)
        self.assertEqual(media.fps, 30)
        self.assertAlmostEqual(media.duration, 1.374, delta=0.04)

        def center(time):
            frame = raw_video(tools, target, time)
            index = (media.width * (media.height // 2) + media.width // 2) * 3
            return frame[index:index + 3]

        self.assertGreater(center(0.20)[1], 200)
        self.assertGreater(center(0.49)[2], 200)
        self.assertGreater(center(0.68)[0], 200)
        self.assertGreater(center(1.06)[1], 200)

        voice = self.root / "voz del montaje.wav"
        extract_primary_voice(tools, edit.clips, edit.fps, voice, Event())
        with wave.open(str(voice), "rb") as file:
            self.assertEqual((file.getnchannels(), file.getframerate()), (1, 16000))
            samples = file.readframes(file.getnframes())
        self.assertAlmostEqual(len(samples) / 32000, edit.duration, delta=0.02)
        self.assertFalse(any(samples[3200:6400]))
        self.assertTrue(any(samples[17000:20000]))
        self.assertFalse(any(samples[35000:39000]))

        with self.assertRaisesRegex(MediaError, "originales"):
            export_mp4(tools, edit, self.source, Event(), lambda _: None, overwrite=True)

    def test_title_is_visible_only_during_its_interval(self):
        if not self.has_ass:
            self.skipTest("La compilación de FFmpeg no incluye libass")
        tools = self.tools
        source = tools.probe(self.source)
        title = Title("$9.990", 0.35, 0.9, 50, 28, 20, "#FFE066")
        edit = Edit(source, 0, 1.3, edge=0, titles=(title,))
        target = self.root / "con precio.mp4"
        export_mp4(tools, edit, target, Event(), lambda _: None)

        def yellow_pixels(time):
            frame = raw_video(tools, target, time)
            return sum(red > 170 and green > 150 and blue < 145
                       for red, green, blue in struct.iter_unpack("BBB", frame))

        self.assertEqual(yellow_pixels(0.1), 0)
        self.assertGreater(yellow_pixels(0.58), 90)
        self.assertEqual(yellow_pixels(1.08), 0)

    def test_library_stores_thumbnail_and_preserves_project_media_after_removal(self):
        tools = self.tools
        with TemporaryDirectory() as root, patch("mi_video_studio.library.library_root", return_value=Path(root)):
            media = tools.probe(self.layer)
            entry = save_asset(media, "Logo de prueba", "Identidad", "rojo, marca", Event(), lambda _: None, tools=tools)
            copy = save_asset(media, "Otro nombre", "Identidad", "promoción", Event(), lambda _: None)
            self.assertEqual(list_entries(), (entry, copy))
            self.assertEqual(asset_path(entry), asset_path(copy))
            self.assertEqual(asset_path(entry).read_bytes(), media.path.read_bytes())
            self.assertTrue(tools.probe(thumbnail_path(entry)).still)
            updated = update_entry(replace(entry, name="Logo de marca"))
            self.assertIn(updated, list_entries())
            remove_entry(updated)
            remove_entry(copy)
            self.assertEqual(list_entries(), ())
            self.assertEqual(tools.probe(asset_path(entry)).width, media.width)

    def test_saved_layer_settings_preserve_png_and_webm_alpha(self):
        tools = self.tools
        base = tools.probe(self.source)
        index = (base.width * (base.height // 2) + base.width // 2) * 3
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library = root / "biblioteca"
            for suffix, encoding in ((".png", ["-frames:v", "1", "-threads", "1"]),
                                     (".webm", ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0"])):
                with self.subTest(suffix=suffix), patch("mi_video_studio.library.library_root", return_value=library):
                    path = root / f"transparente{suffix}"
                    pixel_format = "rgba" if suffix == ".png" else "yuva420p"
                    capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                             f"color=red@0.5:s=160x90:r=30:d=0.8,format={pixel_format}", *encoding, path])
                    media = tools.probe(path)
                    self.assertTrue(media.alpha)
                    layer = Overlay(media, 0.2, 0.6, scale=55, x=50, y=50, opacity=80,
                                    source_start=0 if media.still else 0.15)
                    settings = MemeSettings.from_overlay(layer)
                    entry = save_asset(media, suffix, "", "", Event(), lambda _: None, settings=settings)
                    loaded = next(item for item in list_entries() if item.identifier == entry.identifier)
                    stored = tools.probe(verify_asset(loaded, Event()))
                    self.assertTrue(stored.alpha)
                    self.assertEqual(loaded.settings, settings)
                    restored = replace(loaded.settings.overlay(stored, chroma=loaded.chroma), start=0.7)
                    output = export_mp4(tools, Edit(base, 0, 1.5, edge=0, overlay=restored),
                                        root / f"salida{suffix}.mp4", Event(), lambda _: None)
                    outside = raw_video(tools, output, 0.3)
                    inside = raw_video(tools, output, 0.9)
                    self.assertLess(outside[index], 15)
                    self.assertGreater(outside[index + 2], 220)
                    self.assertGreater(inside[index], 65)
                    self.assertGreater(inside[index + 2], 115)

    def test_overlapping_layers_opacity_order_and_monitor_pixels(self):
        tools = self.tools
        source = tools.probe(self.source)
        green = self.root / "capa verde.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=96x96:r=24:d=0.9",
                 "-f", "lavfi", "-i", "sine=frequency=370:duration=0.9", "-c:v", "libx264", "-c:a", "aac", green])
        bottom = Overlay(tools.probe(self.layer), 0, 1.1, 72, 50, 50)
        top = Overlay(tools.probe(green), 0.4, 0.4, 39, 50, 50, opacity=50)
        edit = Edit(source, 0, 1.35, edge=0, overlay=bottom, extra_overlays=(top,))
        target = self.root / "capas.mp4"
        export_mp4(tools, edit, target, Event(), lambda _: None)
        index = (source.width * (source.height // 2) + source.width // 2) * 3

        def center(path, time):
            frame = raw_video(tools, path, time)
            return frame[index:index + 3]

        self.assertGreater(center(target, 0.2)[0], 220)
        blended = center(target, 0.566)
        self.assertTrue(90 < blended[0] < 160 and 90 < blended[1] < 160)
        self.assertGreater(center(target, 0.94)[0], 220)
        self.assertGreater(center(target, 1.22)[2], 220)
        still = self.root / "monitor.png"
        still.write_bytes(render_frame(tools, edit, 0.566, Event()))
        self.assertTrue(all(abs(actual - expected) <= 12 for actual, expected in zip(center(still, 0), blended)))

        swapped = self.root / "capas al reves.mp4"
        export_mp4(tools, replace(edit, overlay=top, extra_overlays=(bottom,)), swapped, Event(), lambda _: None)
        self.assertGreater(center(swapped, 0.566)[0], 220)
        with self.assertRaisesRegex(MediaError, "originales"):
            export_mp4(tools, edit, green, Event(), lambda _: None, overwrite=True)

    def test_transition_blends_picture_and_audio_without_moving_overlays(self):
        tools = self.tools
        blue = tools.probe(self.source)
        green_path = self.root / "verde sin audio.mp4"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=160x90:r=24:d=1.2",
                 "-c:v", "libx264", green_path])
        green = tools.probe(green_path)
        late = Overlay(tools.probe(self.layer), 1.75, 0.2)
        edit = Edit(blue, 0, 1, edge=0, following_clips=(VideoClip(green, 0, 1), VideoClip(blue, 0, 0.5)),
                    transition=Transition("fade", 0.4), extra_overlays=(late,))
        target = self.root / "disolver.mp4"
        export_mp4(tools, edit, target, Event(), lambda _: None)
        media = tools.probe(target)
        self.assertAlmostEqual(media.duration, 2.1, delta=0.04)
        center = (media.width * (media.height // 2) + media.width // 2) * 3

        def color(path, time):
            return raw_video(tools, path, time)[center:center + 3]

        self.assertGreater(color(target, 0.4)[2], 220)
        blend = color(target, 0.8)
        self.assertTrue(90 < blend[1] < 170 and 90 < blend[2] < 170)
        self.assertGreater(color(target, 1.1)[1], 220)
        self.assertGreater(color(target, 1.72)[2], 220)
        still = self.root / "transicion.png"
        still.write_bytes(render_frame(tools, edit, 0.8, Event()))
        self.assertTrue(all(abs(left - right) <= 15 for left, right in zip(color(still, 0), blend)))
        voice = self.root / "voz en transicion.wav"
        extract_primary_voice(tools, edit.clips, edit.fps, voice, Event())
        with wave.open(str(voice), "rb") as audio:
            self.assertAlmostEqual(audio.getnframes() / audio.getframerate(), 2.1, delta=0.01)
            samples = audio.readframes(audio.getnframes())

        def peak(time):
            block = samples[round(time * 32000):round((time + 0.03) * 32000)]
            return max(abs(value) for (value,) in struct.iter_unpack("<h", block))

        self.assertGreater(peak(0.4), 1000)
        self.assertTrue(0 < peak(0.82) < peak(0.4) * 0.75)
        self.assertEqual(peak(1.15), 0)
        self.assertGreater(peak(1.72), 1000)

    def test_clip_color_adjustments_change_only_the_selected_clip(self):
        tools = self.tools
        blue = tools.probe(self.source)
        edited = Edit(blue, 0, 0.5, edge=0, look=ClipLook(22, 110, 0), following_clips=(VideoClip(blue, 0.5, 1),))
        target = self.root / "ajustes.mp4"
        export_mp4(tools, edited, target, Event(), lambda _: None)
        red, green, blue_value = raw_video(tools, target, 0.25)[:3]
        self.assertLess(max(red, green, blue_value) - min(red, green, blue_value), 6)
        self.assertGreater(red, 45)
        self.assertGreater(raw_video(tools, target, 0.75)[2], 220)

    def test_clip_orientation_matches_monitor_fragment_and_export(self):
        tools = self.tools
        root = self.root / "orientacion"
        root.mkdir()
        video, phone, photo = (root / name for name in ("esquinas.mp4", "telefono.mp4", "foto.png"))
        pattern = "color=red:s=160x96:r=30:d=1"
        for x, y, color in ((80, 0, "lime"), (0, 48, "blue"), (80, 48, "yellow")):
            pattern += f",drawbox=x={x}:y={y}:w=80:h=48:color={color}:t=fill"
        capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", pattern,
                 "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-c:a", "aac", "-shortest", video])
        capture([tools.ffmpeg, "-v", "error", "-display_rotation:v:0", "90", "-i", video,
                 "-map", "0", "-c", "copy", phone])
        capture([tools.ffmpeg, "-v", "error", "-i", video, "-vf", "transpose=clock",
                 "-frames:v", "1", "-threads", "1", photo])
        landscape, tagged, portrait = (tools.probe(path) for path in (video, phone, photo))
        self.assertEqual((tagged.width, tagged.height), (96, 160))
        self.assertTrue(portrait.still)
        originals = {path: path.read_bytes() for path in (video, phone, photo)}
        colors = {"R": (255, 0, 0), "G": (0, 255, 0), "B": (0, 0, 255), "Y": (255, 255, 0), "K": (0, 0, 0),
                  "W": (255, 255, 255), "r": (255, 127, 127), "g": (127, 255, 127),
                  "b": (127, 127, 255), "y": (255, 255, 127)}

        def check(path, time, size, points, expected):
            rgb = raw_video(tools, path, time)
            width, height = size
            self.assertEqual(len(rgb), width * height * 3)
            for (x, y), key in zip(points, expected, strict=True):
                offset = (y * width + x) * 3
                for actual, wanted in zip(rgb[offset:offset + 3], colors[key]):
                    self.assertAlmostEqual(actual, wanted, delta=20, msg=f"{path.name} ({x}, {y}) {key}")

        portrait_points = ((24, 35), (72, 35), (24, 125), (72, 125))
        baseline = root / "reloj-del-telefono.png"
        plain = Edit(tagged, 0, 1, edge=0)
        baseline.write_bytes(render_frame(tools, plain, 0.4, Event()))
        check(baseline, 0, (96, 160), portrait_points, "GYRB")

        cases = (
            ("vertical", Edit(landscape, 0, 1, edge=0, aspect="9:16",
                              transform=ClipTransform(90, flip_horizontal=True)),
             (96, 170), (*portrait_points, (48, 1)), "RBGYK"),
            ("telefono", replace(plain, transform=ClipTransform(90)),
             (160, 96), ((35, 24), (125, 24), (35, 72), (125, 72)), "RGBY"),
            ("cuadrado", Edit(portrait, 0, 1, edge=0, aspect="1:1",
                              transform=ClipTransform(270, flip_vertical=True)),
             (96, 96), ((24, 36), (72, 36), (24, 60), (72, 60), (48, 5)), "BYRGK"),
            ("recortar-y-girar", Edit(landscape, 0, 1, edge=0, transform=ClipTransform(90, crop_left=50)),
             (96, 160), ((24, 60), (72, 60), (24, 100), (72, 100), (48, 20)), "YGYGK"),
            ("ajustar", Edit(landscape, 0, 1, edge=0, aspect="1:1", transform=ClipTransform(crop_left=25)),
             (96, 96), ((20, 34), (44, 34), (20, 64), (44, 64), (48, 5)), "RGBYK"),
            ("rellenar", Edit(landscape, 0, 1, edge=0, aspect="1:1",
                              transform=ClipTransform(crop_left=25, fit_mode="fill")),
             (96, 96), ((20, 5), (44, 5), (20, 90), (44, 90)), "RGBY"),
            ("fondo", Edit(landscape, 0, 1, edge=0, aspect="1:1", canvas_background="#FFFFFF"),
             (96, 96), ((24, 34), (70, 34), (24, 64), (70, 64), (48, 5)), "RGBYW"),
            ("colocacion", Edit(landscape, 0, 1, edge=0, aspect="1:1", canvas_background="#FFFFFF",
                                transform=ClipTransform(scale=50, offset_x=25, offset_y=-25, opacity=50)),
             (96, 96), ((58, 16), (87, 16), (58, 31), (87, 31), (24, 24), (65, 60)), "rgbyWW"),
        )
        for label, edit, size, points, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(edit.dimensions(), size)
                whole, fragment = (root / f"{label}-{name}.mp4" for name in ("completo", "tramo"))
                monitor = root / f"{label}-monitor.png"
                monitor.write_bytes(render_frame(tools, edit, 0.4, Event()))
                export_mp4(tools, edit, whole, Event(), lambda _: None)
                export_mp4(tools, edit, fragment, Event(), lambda _: None, preview=True, fragment=(0.2, 0.8))
                for path, time in ((monitor, 0), (whole, 0.4), (fragment, 0.2)):
                    check(path, time, size, points, expected)
                exported = tools.probe(whole)
                self.assertAlmostEqual(exported.duration, 1, delta=0.04)
                self.assertEqual(exported.has_audio, edit.base.has_audio)
        thin_crop = Edit(landscape, 0, 1, edge=0, transform=ClipTransform(crop_left=99))
        self.assertTrue(render_frame(tools, thin_crop, 0.4, Event()).startswith(b"\x89PNG"))
        transition = Edit(landscape, 0, 1, edge=0, aspect="1:1", canvas_background="#FFFFFF",
                          transition=Transition("fade", 0.4), transform=ClipTransform(opacity=0),
                          following_clips=(VideoClip(landscape, 0, 1, transform=ClipTransform(fit_mode="fill", scale=150)),))
        whole, fragment = (root / f"fundido-{name}.mp4" for name in ("completo", "tramo"))
        export_mp4(tools, transition, whole, Event(), lambda _: None)
        export_mp4(tools, transition, fragment, Event(), lambda _: None, preview=True, fragment=(0.4, 1.5))
        self.assertTrue(tools.probe(whole).has_audio)
        for time, color in ((0.5, "W"), (0.8, "r"), (1.2, "R")):
            monitor = root / f"fundido-{time}.png"
            monitor.write_bytes(render_frame(tools, transition, time, Event()))
            for path, position in ((whole, time), (fragment, time - 0.4), (monitor, 0)):
                check(path, position, (96, 96), ((24, 24),), color)
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
