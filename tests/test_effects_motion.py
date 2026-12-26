import json
import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from mi_video_studio.composition import primary_tracks
from mi_video_studio.edit_settings import H264Encoder
from mi_video_studio.media import Media, MediaError, Tools, capture
from mi_video_studio.overlay_geometry import OverlayAnimation, motion_state, overlay_box
from mi_video_studio.projects import Project, load_project, save_project
from mi_video_studio.render import Edit, Overlay, command, export_mp4, render_frame
from mi_video_studio.sequence import ClipLook, Transition, VideoClip
from mi_video_studio.trim import cut_at_head


def raw_frame(tools, path, width, height):
    return capture([tools.ffmpeg, "-v", "error", "-i", path, "-frames:v", "1", "-f", "rawvideo",
                    "-pix_fmt", "rgb24", "-"], binary=True)


def rgb(raw, x, y, width):
    offset = (y * width + x) * 3
    return tuple(raw[offset:offset + 3])


def green_box(raw, width, height):
    points = []
    for y in range(height):
        for x in range(width):
            red, green, blue = rgb(raw, x, y, width)
            if green > 50:
                points.append((x, y))
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


class EffectsMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-efectos-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.blue = cls.root / "azul.mp4"
        cls.red = cls.root / "rojo.mp4"
        cls.green = cls.root / "verde.png"
        cls.white = cls.root / "blanco.png"
        cls.bar = cls.root / "barra.png"
        for target, color, duration in ((cls.blue, "blue", 1), (cls.red, "red", 1)):
            capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     f"color={color}:s=160x90:r=30:d={duration}", "-c:v", "libx264", "-pix_fmt", "yuv420p", target])
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=40x40",
                 "-frames:v", "1", cls.green])
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=white:s=120x68",
                 "-frames:v", "1", cls.white])
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                 "color=white:s=120x68,drawbox=x=50:y=10:w=20:h=48:color=black:t=fill",
                 "-frames:v", "1", cls.bar])
        cls.media = {path: cls.tools.probe(path) for path in (cls.blue, cls.red, cls.green, cls.white, cls.bar)}

    def render_frame_raw(self, edit, index):
        time_value = (index + 0.5) / edit.fps
        data = render_frame(self.tools, edit, time_value, Event())
        target = self.root / f"cuadro-{index}.png"
        target.write_bytes(data)
        return raw_frame(self.tools, target, *edit.dimensions())

    def test_slideleft_transition_and_clip_options_are_available(self):
        from mi_video_studio.sequence import TRANSITIONS
        self.assertEqual(TRANSITIONS["slideleft"], "Deslizar a la izquierda")
        blue, red = self.media[self.blue], self.media[self.red]
        edit = Edit(blue, 0, 0.6, edge=0, fps=30, transition=Transition("slideleft", 0.3),
                    following_clips=(VideoClip(red, 0, 0.6),))
        edit.validate()
        raw = self.render_frame_raw(edit, 13)
        colors = [rgb(raw, x, 45, 160) for x in range(160)]
        reds = sum(1 for red_value, green, blue_value in colors if red_value > 150 and blue_value < 120)
        blues = sum(1 for red_value, green, blue_value in colors if blue_value > 120 and red_value < 120)
        self.assertGreater(reds, 20)
        self.assertGreater(blues, 20)
        target = self.root / "transicion.mp4"
        export_mp4(self.tools, edit, target, Event(), lambda _: None)
        self.assertAlmostEqual(self.tools.probe(target).duration, 0.9, delta=0.08)
        manifest = self.root / "transicion.mvs"
        save_project(manifest, Project((blue, red), edit))
        record = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 28)
        self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, edit)
        record["version"] = 27
        manifest.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 28"):
            load_project(manifest, self.tools, Event(), lambda _: None)

    def test_clip_effects_change_only_their_clip_and_roundtrip_in_version_29(self):
        for values in ({"effect": "desconocido"}, {"effect": "blur", "effect_intensity": 101}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                ClipLook(**values)
        bar, white = self.media[self.bar], self.media[self.white]
        plain = Edit(bar, 0, 0.5, edge=0, fps=30)
        blurred = replace(plain, look=ClipLook(effect="blur", effect_intensity=80))
        plain_raw = self.render_frame_raw(plain, 0)
        blurred_raw = self.render_frame_raw(blurred, 0)
        self.assertGreater(rgb(plain_raw, 48, 34, 120)[0], 210)
        edge = rgb(blurred_raw, 48, 34, 120)[0]
        self.assertTrue(15 < edge < 230)
        target = self.root / "efecto.mp4"
        export_mp4(self.tools, blurred, target, Event(), lambda _: None)
        exported = raw_frame(self.tools, target, 120, 68)
        exported_edge = rgb(exported, 48, 34, 120)[0]
        exported_plain = rgb(plain_raw, 48, 34, 120)[0]
        self.assertLess(exported_edge, exported_plain - 20)
        plain_white = Edit(white, 0, 0.5, edge=0, fps=30)
        vignette = replace(plain_white, look=ClipLook(effect="vignette", effect_intensity=85))
        vignette_raw = self.render_frame_raw(vignette, 0)
        corner, center = rgb(vignette_raw, 2, 2, 120), rgb(vignette_raw, 60, 34, 120)
        self.assertLess(corner[0], 120)
        self.assertGreater(center[0], 200)
        args, filters = [], []
        primary_tracks(args, filters, vignette.clips, 30, dimensions=(120, 68))
        self.assertTrue(any("vignette=angle=" in item for item in filters))

        media = self.media[self.blue]
        edit = Edit(media, 0, 0.5, look=ClipLook(effect="blur", effect_intensity=40))
        manifest = self.root / "efecto.mvs"
        save_project(manifest, Project((media,), edit))
        record = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 29)
        self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, edit)
        record["version"] = 28
        manifest.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 29"):
            load_project(manifest, self.tools, Event(), lambda _: None)
        reset = replace(edit, look=ClipLook())
        save_project(manifest, Project((media,), reset), overwrite=True)
        self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["version"], 1)

    def test_layer_motion_is_linear_clips_curves_and_saves_in_version_30(self):
        still = Media(Path("capa.png"), 0, 40, 40, 0, False, still=True)
        base = Media(Path("base.mp4"), 2, 160, 90, 30, False)
        layer = Overlay(still, 0.2, 2.0, 20, 10, 20, opacity=100,
                        animation=OverlayAnimation(x=90, y=80, scale=60, opacity=0))
        edit = Edit(base, 0, 2)
        state = motion_state(layer, 1.0)
        self.assertAlmostEqual(state.x, 50)
        self.assertAlmostEqual(state.y, 50)
        self.assertAlmostEqual(state.scale, 40)
        self.assertAlmostEqual(state.opacity, 50)
        self.assertEqual(motion_state(layer, -1.0).x, 10)
        self.assertEqual(motion_state(layer, 3.0).x, 90)
        start_box = overlay_box(layer, (160, 90), elapsed=0)
        mid_box = overlay_box(layer, (160, 90), elapsed=1.0)
        end_box = overlay_box(layer, (160, 90), elapsed=2.0)
        self.assertLess(start_box[2], mid_box[2])
        self.assertLess(mid_box[2], end_box[2])
        self.assertLess(start_box[0], mid_box[0])
        self.assertLess(mid_box[0], end_box[0])
        with self.assertRaises(ValueError):
            OverlayAnimation(x=10, y=10, scale=4, opacity=50)
        from mi_video_studio.overlay_geometry import OverlayLoop
        with self.assertRaisesRegex(MediaError, "animación y repetición"):
            edit.with_overlays((replace(layer, loop=OverlayLoop(0.5)),)).validate()

        left = cut_at_head(edit.with_overlays((layer,)), 1.2, from_left=False, selection=("overlay", 0))
        right = cut_at_head(edit.with_overlays((layer,)), 1.2, from_left=True, selection=("overlay", 0))
        for offset in (0.1, 0.5):
            left_state = motion_state(left.overlay, offset)
            original_left = motion_state(layer, offset)
            self.assertAlmostEqual(left_state.x, original_left.x, delta=0.6)
            self.assertAlmostEqual(left_state.scale, original_left.scale, delta=0.6)
            right_state = motion_state(right.overlay, offset)
            original_right = motion_state(layer, 1.0 + offset)
            self.assertAlmostEqual(right_state.x, original_right.x, delta=0.6)
            self.assertAlmostEqual(right_state.opacity, original_right.opacity, delta=0.6)
        self.assertAlmostEqual(left.overlay.duration, 1.0, places=3)
        self.assertAlmostEqual(right.overlay.duration, 0.8, places=3)

        media = self.media[self.blue]
        overlay_media = self.media[self.green]
        saved_edit = Edit(media, 0, 0.5, overlay=Overlay(overlay_media, 0, 0.4, 20, 15, 20,
                                                         animation=OverlayAnimation(80, 70, 50, 30)))
        manifest = self.root / "movimiento.mvs"
        save_project(manifest, Project((media, overlay_media), saved_edit))
        record = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 30)
        self.assertIn("animation", record["edit"]["overlay"])
        self.assertEqual(load_project(manifest, self.tools, Event(), lambda _: None).edit, saved_edit)
        record["version"] = 29
        manifest.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 30"):
            load_project(manifest, self.tools, Event(), lambda _: None)

    def test_animated_layer_matches_monitor_full_export_transition_and_fragment(self):
        blue, red, green = self.media[self.blue], self.media[self.red], self.media[self.green]
        layer = Overlay(green, 0.3, 1.0, 20, 15, 20, opacity=100,
                        animation=OverlayAnimation(x=80, y=70, scale=50, opacity=35))
        edit = Edit(blue, 0, 1, edge=0, fps=30, transition=Transition("slideleft", 0.4),
                    following_clips=(VideoClip(red, 0, 1),), overlay=layer)
        edit.validate()
        full = self.root / "completo.mp4"
        export_mp4(self.tools, edit, full, Event(), lambda _: None, encoder=H264Encoder.CPU)
        frames = capture([self.tools.ffmpeg, "-v", "error", "-i", full, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         binary=True)
        size = 160 * 90 * 3
        total = len(frames) // size
        self.assertEqual(total, round(edit.duration * edit.fps))
        decoded = [frames[index * size:(index + 1) * size] for index in range(total)]
        checked = []
        for index in (10, 24, 37):
            monitor = self.render_frame_raw(edit, index)
            box = green_box(monitor, 160, 90)
            encoded = green_box(decoded[index], 160, 90)
            self.assertIsNotNone(box)
            self.assertIsNotNone(encoded)
            for first, second in zip(box, encoded):
                self.assertLessEqual(abs(first - second), 8)
            center = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
            monitor_pixel = rgb(monitor, center[0], center[1], 160)
            encoded_pixel = rgb(decoded[index], center[0], center[1], 160)
            self.assertLess(sum(abs(a - b) for a, b in zip(monitor_pixel, encoded_pixel)) / 3, 35)
            checked.append((index, box, encoded))
        self.assertLess(checked[0][1][0], checked[1][1][0])
        self.assertLess(checked[1][1][0], checked[2][1][0])
        self.assertLess(checked[0][1][2] - checked[0][1][0], checked[2][1][2] - checked[2][1][0])

        fragment = self.root / "tramo.mp4"
        export_mp4(self.tools, edit, fragment, Event(), lambda _: None, preview=True, fragment=(0.6, 1.2))
        part = capture([self.tools.ffmpeg, "-v", "error", "-i", fragment, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       binary=True)
        for local in (0, 8, 17):
            box = green_box(part[local * size:(local + 1) * size], 160, 90)
            expected = green_box(decoded[18 + local], 160, 90)
            self.assertIsNotNone(box)
            self.assertIsNotNone(expected)
            for first, second in zip(box, expected):
                self.assertLessEqual(abs(first - second), 8)

    def test_layer_without_animation_keeps_identical_geometry(self):
        still = Media(Path("capa.png"), 0, 40, 40, 0, False, still=True)
        static = Overlay(still, 0.2, 1.0, 30, 25, 35, opacity=70)
        for elapsed in (0, 0.5, 1.0):
            state = motion_state(static, elapsed)
            self.assertEqual((state.x, state.y, state.scale, state.opacity), (25, 35, 30, 70))
            self.assertEqual(overlay_box(static, (160, 90), elapsed=elapsed), overlay_box(static, (160, 90)))


if __name__ == "__main__":
    unittest.main()
