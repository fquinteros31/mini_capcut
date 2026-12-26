import hashlib
import math
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio import ai_runtime
from mi_video_studio.derived_media import (freeze_frame, reverse_chunk_seconds, reverse_media)
from mi_video_studio.media import Cancelled, Media, MediaError, Tools, capture
from mi_video_studio.projects import Project, load_project, save_project
from mi_video_studio.render import Edit, render_frame


def decode_rgb(tools, path):
    raw = capture([tools.ffmpeg, "-v", "error", "-i", path, "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                  binary=True)
    size = 160 * 90 * 3
    frames = [raw[index:index + size] for index in range(0, len(raw), size)]
    return frames


def center_pixel(frame):
    offset = (45 * 160 + 80) * 3
    return frame[offset:offset + 3]


def color_label(pixel):
    red, green, blue = pixel
    if red > 150 and green < 110 and blue < 110:
        return "R"
    if green > 90 and red < 110 and blue < 110:
        return "G"
    if blue > 150 and red < 110 and green < 110:
        return "B"
    return "?"


def tone(path, tools, start):
    raw = capture([tools.ffmpeg, "-v", "error", "-ss", str(start), "-i", path, "-t", "0.2",
                   "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True)
    values = [value for value, in struct.iter_unpack("<h", raw)]
    crossings = sum(1 for first, second in zip(values, values[1:]) if (first < 0) != (second < 0))
    return crossings / 0.4


class DerivedMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-derivados-")
        cls.addClassCleanup(directory.cleanup)
        cls.fixture = Path(directory.name)
        pieces = []
        for name, color, frequency in (("rojo", "red", 440), ("verde", "green", 660), ("azul", "blue", 880)):
            piece = cls.fixture / f"{name}.mkv"
            capture([cls.tools.ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                     f"color={color}:s=160x90:r=30:d=1", "-f", "lavfi", "-i",
                     f"sine=frequency={frequency}:sample_rate=48000:duration=1", "-c:v", "libx264",
                     "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1", "-shortest", piece])
            pieces.append(piece)
        listing = cls.fixture / "partes.txt"
        listing.write_text("".join(f"file '{piece.name}'\n" for piece in pieces), encoding="ascii")
        cls.source = cls.fixture / "tres-colores.mkv"
        capture([cls.tools.ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing.name,
                 "-c", "copy", cls.source], cwd=cls.fixture)
        cls.original = cls.source.read_bytes()
        cls.media = cls.tools.probe(cls.source)
        cls.frames = decode_rgb(cls.tools, cls.source)

    def test_freeze_extracts_a_clean_source_frame_and_persists_for_reopening(self):
        with TemporaryDirectory(prefix="mvs-congelado-prueba-") as directory:
            root = Path(directory).resolve()
            derived = root / ".derived"
            with patch.object(ai_runtime, "derived_media_root", return_value=derived):
                first = freeze_frame(self.tools, self.media, 1.5, Event(), progress=lambda _: None)
                second = freeze_frame(self.tools, self.media, 1.5, Event())
            self.assertTrue(first.still)
            self.assertTrue(first.has_video)
            self.assertFalse(first.has_audio)
            self.assertEqual((first.width, first.height), (160, 90))
            self.assertEqual(first.path, second.path)
            self.assertEqual(first.path.parent, derived.resolve())
            self.assertEqual(tuple(derived.iterdir()), (first.path,))
            frame = decode_rgb(self.tools, first.path)[0]
            self.assertEqual(color_label(center_pixel(frame)), "G")
            self.assertEqual(self.source.read_bytes(), self.original)

            edit = Edit(first, 0, 1.5, edge=0, fps=30)
            manifest = root / "congelado.mvs"
            save_project(manifest, Project((first,), edit))
            self.assertFalse((root / ".cache").exists())
            loaded = load_project(manifest, self.tools, Event(), lambda _: None)
            self.assertTrue(loaded.edit.clips[0].media.still)
            self.assertEqual(loaded.edit.clips[0].media.path, first.path)
            self.assertEqual(loaded.edit.duration, 1.5)
            rendered = root / "reabierto.png"
            rendered.write_bytes(render_frame(self.tools, loaded.edit, 0.5, Event()))
            self.assertEqual(color_label(center_pixel(decode_rgb(self.tools, rendered)[0])), "G")

    def test_freeze_rejects_invalid_times_and_cancellation_without_publishing(self):
        still = Media(self.source, 0, 160, 90, 0, False, still=True)
        with TemporaryDirectory(prefix="mvs-congelado-error-") as directory:
            derived = Path(directory) / ".derived"
            with patch.object(ai_runtime, "derived_media_root", return_value=derived):
                with self.assertRaisesRegex(MediaError, "instante"):
                    freeze_frame(self.tools, self.media, 3.0, Event())
                with self.assertRaisesRegex(MediaError, "video"):
                    freeze_frame(self.tools, still, 0.5, Event())
                cancel = Event()
                cancel.set()
                with self.assertRaises(Cancelled):
                    freeze_frame(self.tools, self.media, 0.5, cancel)
            self.assertFalse(derived.exists())

    def test_reverse_processes_bounded_chunks_and_reopens_without_cache(self):
        budget = 160 * 90 * 2 * 15
        self.assertAlmostEqual(reverse_chunk_seconds(self.media, budget), 0.5, places=6)
        updates = []
        with TemporaryDirectory(prefix="mvs-invertido-prueba-") as directory:
            root = Path(directory).resolve()
            derived = root / ".derived"
            with patch.object(ai_runtime, "derived_media_root", return_value=derived):
                result = reverse_media(self.tools, self.media, 0, 3, Event(), reverse_audio=True,
                                       progress=updates.append, memory_budget=budget)
            self.assertFalse(result.still)
            self.assertTrue(result.has_video)
            self.assertTrue(result.has_audio)
            self.assertAlmostEqual(result.duration, 3.0, delta=0.06)
            self.assertEqual(result.path.parent, derived.resolve())
            self.assertEqual(self.source.read_bytes(), self.original)
            self.assertEqual(updates[-1], 100)
            self.assertTrue(any(0 < value < 100 for value in updates))

            frames = decode_rgb(self.tools, result.path)
            self.assertEqual(len(frames), 90)
            labels = "".join(color_label(center_pixel(frame)) for frame in frames)
            self.assertEqual(labels, "B" * 30 + "G" * 30 + "R" * 30)
            for reversed_frame, source_frame in ((frames[0], self.frames[-1]), (frames[-1], self.frames[0])):
                difference = sum(abs(a - b) for a, b in zip(center_pixel(reversed_frame), center_pixel(source_frame)))
                self.assertLess(difference / 3, 25)
            for start, expected in ((0.2, 880), (1.2, 660), (2.2, 440)):
                self.assertAlmostEqual(tone(result.path, self.tools, start), expected, delta=40)

            loaded = load_project(self._saved_project(root, result), self.tools, Event(), lambda _: None)
            clip = loaded.edit.clips[0]
            self.assertEqual(clip.media.path, result.path)
            self.assertAlmostEqual(loaded.edit.duration, 3.0, delta=0.06)
            first = root / "primero.png"
            last = root / "ultimo.png"
            first.write_bytes(render_frame(self.tools, loaded.edit, 0.05, Event()))
            last.write_bytes(render_frame(self.tools, loaded.edit, 2.95, Event()))
            self.assertEqual(color_label(center_pixel(decode_rgb(self.tools, first)[0])), "B")
            self.assertEqual(color_label(center_pixel(decode_rgb(self.tools, last)[0])), "R")

    def _saved_project(self, root, media):
        manifest = root / "invertido.mvs"
        save_project(manifest, Project((media,), Edit(media, 0, 3, edge=0, fps=30)))
        self.assertFalse((root / ".cache").exists())
        return manifest

    def test_reverse_can_silence_the_clip_and_rejects_bad_ranges(self):
        budget = 160 * 90 * 2 * 15
        with TemporaryDirectory(prefix="mvs-invertido-silencio-") as directory:
            derived = Path(directory) / ".derived"
            with patch.object(ai_runtime, "derived_media_root", return_value=derived):
                silent = reverse_media(self.tools, self.media, 0, 2, Event(), reverse_audio=False,
                                       memory_budget=budget)
                self.assertFalse(silent.has_audio)
                self.assertEqual(color_label(center_pixel(decode_rgb(self.tools, silent.path)[0])), "G")
                middle = reverse_media(self.tools, self.media, 0.5, 2.5, Event(), reverse_audio=False,
                                       memory_budget=budget)
                middle_frames = decode_rgb(self.tools, middle.path)
                self.assertEqual(len(middle_frames), 60)
                self.assertEqual("".join(color_label(center_pixel(frame)) for frame in middle_frames),
                                 "B" * 15 + "G" * 30 + "R" * 15)
                still = Media(self.source, 0, 160, 90, 0, False, still=True)
                for arguments in ((-0.1, 1), (2, 2), (0, 4)):
                    with self.subTest(arguments=arguments), self.assertRaises(MediaError):
                        reverse_media(self.tools, self.media, *arguments, Event())
                with self.assertRaisesRegex(MediaError, "video"):
                    reverse_media(self.tools, still, 0, 1, Event())

    def test_reverse_cancellation_removes_temporary_work_and_keeps_original(self):
        budget = 160 * 90 * 2 * 15
        with TemporaryDirectory(prefix="mvs-invertido-cancel-") as directory:
            root = Path(directory)
            derived = root / ".derived"
            canceled = Event()

            def progress(value):
                if value >= 5:
                    canceled.set()

            with patch.object(ai_runtime, "derived_media_root", return_value=derived):
                with patch("mi_video_studio.derived_media.TemporaryDirectory",
                           side_effect=lambda **options: TemporaryDirectory(dir=root / "temporal", **options)):
                    (root / "temporal").mkdir()
                    with self.assertRaises(Cancelled):
                        reverse_media(self.tools, self.media, 0, 3, canceled, reverse_audio=True,
                                      progress=progress, memory_budget=budget)
            self.assertFalse(derived.exists())
            self.assertEqual(tuple((root / "temporal").iterdir()), ())
            self.assertEqual(self.source.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
