import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mi_video_studio.media import MediaError
from mi_video_studio.title_templates import PRESETS, load_template, save_template, scale_titles


class TitleTemplateTests(unittest.TestCase):
    def test_presets_fit_new_duration_and_keep_editable_values(self):
        preset = PRESETS["Oferta de producto"]
        titles = scale_titles(preset, 8)
        self.assertEqual(titles[1].text, "$9.990")
        self.assertEqual(titles[1].color, preset[1].color)
        self.assertAlmostEqual(titles[1].start, 0.96)
        self.assertEqual(titles[-1].end, 8)

    def test_saved_layout_can_be_loaded_at_a_different_duration(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "oferta.mvst"
            prototype = PRESETS["Antes y después"]
            save_template(target, scale_titles(prototype, 12), 12)
            self.assertEqual(load_template(target, 6), scale_titles(prototype, 6))
            with self.assertRaises(MediaError):
                save_template(target, prototype, 1)
            target.write_text('{"format":"otro","version":1}', encoding="utf-8")
            with self.assertRaises(MediaError):
                load_template(target, 6)
