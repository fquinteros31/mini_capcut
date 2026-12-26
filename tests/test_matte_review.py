import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from mi_video_studio.matte_review import comparison_frames
from mi_video_studio.media import Cancelled, Tools, capture
from mi_video_studio.render import Edit, Overlay


class MatteReviewTests(unittest.TestCase):
    def test_comparison_preserves_real_alpha_and_composes_at_the_destination_time(self):
        tools = Tools.detect()
        if tools is None:
            self.skipTest("FFmpeg y FFprobe no disponibles")
        with TemporaryDirectory(prefix="mvs-comparar-alfa-") as temporary:
            root = Path(temporary).resolve()
            original, matte, base = root / "original.mp4", root / "recorte.webm", root / "destino.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "color=red:s=160x90:r=30:d=1", "-vf", "drawbox=color=white:t=fill:enable='gte(t,0.5)'",
                     "-c:v", "libx264", original])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     "color=red@0.5:s=160x90:r=30:d=1,format=yuva420p",
                     "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0", matte])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-vf", "drawbox=color=green:t=fill:enable='gte(t,0.8)'", "-c:v", "libx264", base])
            before = original.read_bytes(), matte.read_bytes(), base.read_bytes()
            source, foreground, background = map(tools.probe, (original, matte, base))
            edit = Edit(background, 0, 1.4, edge=0)
            layer = Overlay(foreground, 0.55, 1, scale=50, x=50, y=50)
            cancel = Event()
            start = comparison_frames(tools, source, foreground, 0.1, cancel, composition=(edit, layer))
            later = comparison_frames(tools, source, foreground, 0.4, cancel, composition=(edit, layer))

            def pixels(data):
                path = root / "fotograma.png"
                path.write_bytes(data)
                return capture([tools.ffmpeg, "-v", "error", "-i", path, "-frames:v", "1", "-f", "rawvideo",
                                "-pix_fmt", "rgba", "-threads", "1", "-"], binary=True)

            self.assertEqual(pixels(start.original)[3], 255)
            offset = comparison_frames(tools, source, foreground, 0.1, cancel, original_start=0.55)
            self.assertLess(pixels(start.original)[2], 25)
            self.assertGreater(pixels(offset.original)[2], 225)
            self.assertTrue(110 <= pixels(start.matte)[3] <= 145)
            early, late = pixels(start.destination), pixels(later.destination)
            self.assertGreater(early[2], 225)
            self.assertGreater(late[1], 90)
            self.assertLess(late[2], 25)
            middle = (45 * 160 + 80) * 4
            self.assertGreater(early[middle], 100)
            self.assertGreater(early[middle + 2], 100)
            self.assertGreater(late[middle], 100)
            self.assertIsNone(comparison_frames(tools, source, foreground, 0.9, cancel,
                                                composition=(edit, layer)).destination)
            cancel.set()
            with self.assertRaises(Cancelled):
                comparison_frames(tools, source, foreground, 0, cancel)
            self.assertEqual((original.read_bytes(), matte.read_bytes(), base.read_bytes()), before)
