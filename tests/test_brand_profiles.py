import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio import brand_profiles
from mi_video_studio.brand_profiles import (BrandPalette, BrandProfile, delete_profile, list_profiles, load_profile,
                                              logo_path, new_profile, save_profile, store_logo)
from mi_video_studio.brand_templates import BRAND_TEMPLATES, LogoPlacement, build_brand_template
from mi_video_studio.media import MediaError, Tools, capture
from mi_video_studio.project_copy import copy_project, plan_copy
from mi_video_studio.projects import Project, load_project
from mi_video_studio.render import Edit, Overlay, render_frame


class BrandProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise unittest.SkipTest("FFmpeg y FFprobe no disponibles")
        directory = TemporaryDirectory(prefix="mvs-marca-fixture-")
        cls.addClassCleanup(directory.cleanup)
        cls.fixtures = Path(directory.name)
        cls.base = cls.fixtures / "base.mp4"
        cls.logo = cls.fixtures / "logo.png"
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=navy:s=160x90:r=30:d=2",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.base])
        capture([cls.tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=lime:s=32x32",
                 "-frames:v", "1", cls.logo])

    def setUp(self):
        directory = TemporaryDirectory(prefix="mvs-marca-prueba-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.brand = self.root / ".brand"
        self.patcher = patch.object(brand_profiles, "brand_root", return_value=self.brand)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def profile(self, name, style="Clásico", palette=None, with_logo=True):
        palette = palette or BrandPalette()
        logo = store_logo(self.logo, Event()) if with_logo else None
        return new_profile(name, palette=palette, style=style, logo=logo)

    def test_profiles_save_load_delete_and_managed_logo_survive(self):
        palette = BrandPalette("#112233", "#445566", "#778899", "#0A0B0C", "#F1F2F3")
        first = self.profile("Negocio Uno", palette=palette, with_logo=True)
        self.assertRegex(first.logo, r"^[a-f0-9]{64}\.png$")
        save_profile(first)
        path = self.brand / f"{first.identifier}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], "mi-video-studio-marca")
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["name"], "Negocio Uno")
        self.assertEqual(data["palette"]["primary"], "#112233")
        self.assertEqual(data["typography"], {"font": "Arial"})
        self.assertEqual(data["style"], "Clásico")
        self.assertEqual(data["logo"], first.logo)
        self.assertEqual(load_profile(path), first)
        self.assertEqual(list_profiles(), (first,))

        second = self.profile("Negocio Dos", style="Editorial", with_logo=False)
        self.assertEqual(second.font, "Georgia")
        save_profile(second)
        self.assertEqual([item.name for item in list_profiles()], ["Negocio Dos", "Negocio Uno"])
        logo = logo_path(first)
        self.assertTrue(logo.is_file())
        self.assertEqual(logo.read_bytes(), self.logo.read_bytes())
        delete_profile(first)
        self.assertFalse(path.exists())
        self.assertTrue(logo.is_file())
        self.assertEqual(list_profiles(), (second,))

        for broken in (
            lambda: BrandPalette(primary="rojo"),
            lambda: replace(second, style="Estilo inventado"),
            lambda: replace(second, font="Arial"),
            lambda: replace(second, name=""),
            lambda: replace(second, logo="../logo.png"),
            lambda: replace(second, identifier="abc"),
        ):
            with self.subTest(), self.assertRaises(ValueError):
                broken()
        bad = self.root / "roto.json"
        bad.write_text('{"format":"otro","version":1}', encoding="utf-8")
        with self.assertRaises(MediaError):
            load_profile(bad)

    def test_templates_use_two_businesses_fields_logo_absence_and_render_both_aspects(self):
        first = self.profile("Café Norte", palette=BrandPalette("#D9480F", "#FFE066", "#12B886", "#1B1B1B",
                                                               "#FFFFFF"), with_logo=True)
        second = self.profile("Estudio Sur", style="Editorial",
                              palette=BrandPalette("#1C7ED6", "#F8F9FA", "#FCC419", "#FFFFFF", "#111111"),
                              with_logo=False)
        self.assertNotEqual(first.font, second.font)
        for profile in (first, second):
            for key, template in BRAND_TEMPLATES.items():
                with self.subTest(profile=profile.name, template=key):
                    values = {field.key: f"{field.default} editado" for field in template.fields}
                    result = build_brand_template(key, profile, values, 6.0)
                    self.assertEqual(len(result.titles), len(template.fields))
                    for title, field in zip(result.titles, template.fields):
                        self.assertEqual(title.text, values[field.key])
                        self.assertGreaterEqual(title.start, 0)
                        self.assertLess(title.start, title.end)
                        self.assertLessEqual(title.end, 6.0)
                        self.assertIn(title.color, {getattr(profile.palette, name) for name in
                                                    ("primary", "secondary", "accent", "background", "text")})
                    if profile.logo is None:
                        self.assertIsNone(result.logo)
                    else:
                        self.assertIsInstance(result.logo, LogoPlacement)
                    changed = build_brand_template(key, profile, {**values,
                                                                   template.fields[0].key: "Otro texto"}, 12.0)
                    self.assertEqual(changed.titles[0].text, "Otro texto")
                    self.assertAlmostEqual(changed.titles[-1].end, result.titles[-1].end * 2, delta=0.05)
                    empty = {**values, template.fields[0].key: "   "}
                    with self.assertRaises(MediaError):
                        build_brand_template(key, profile, empty, 6.0)
        with self.assertRaises(MediaError):
            build_brand_template("no-existe", first, {}, 6.0)
        self.assertEqual(first.style, "Clásico")
        self.assertEqual(second.style, "Editorial")

        base = self.tools.probe(self.base)
        logo_media = self.tools.probe(logo_path(first))
        result = build_brand_template("producto", first, {}, 2.0)
        overlay = Overlay(logo_media, 0, 2.0, scale=result.logo.scale, x=result.logo.x, y=result.logo.y)
        outputs = {}
        for aspect in ("16:9", "9:16"):
            edit = Edit(base, 0, 2, aspect=aspect, edge=360, fps=30, titles=result.titles, overlay=overlay)
            data = render_frame(self.tools, edit, 1.0, Event())
            target = self.root / f"muestra-{aspect.replace(':', 'x')}.png"
            target.write_bytes(data)
            info = self.tools.probe(target)
            self.assertEqual((info.width, info.height), edit.dimensions())
            self.assertEqual(info.width > info.height, aspect == "16:9")
            outputs[aspect] = data
        self.assertNotEqual(outputs["16:9"], outputs["9:16"])

    def test_project_copy_carries_logo_and_profile_changes_do_not_touch_existing_edit(self):
        profile = self.profile("Marca Transportable", with_logo=True)
        result = build_brand_template("producto", profile, {"product": "Café", "price": "$2.500",
                                                            "action": "Pide ya"}, 2.0)
        base = self.tools.probe(self.base)
        logo_media = self.tools.probe(logo_path(profile))
        edit = Edit(base, 0, 2, edge=0, fps=30, titles=result.titles,
                    overlay=Overlay(logo_media, 0, 2.0, scale=result.logo.scale, x=result.logo.x, y=result.logo.y))
        project = Project((base, logo_media), edit)
        original_titles = edit.titles
        original_logo = logo_path(profile).read_bytes()
        edited = replace(profile, name="Marca Renombrada", palette=BrandPalette("#000000", "#111111", "#222222",
                                                                               "#333333", "#444444"))
        save_profile(profile)
        save_profile(edited)
        delete_profile(edited)
        self.assertEqual(edit.titles, original_titles)
        self.assertEqual(logo_path(profile).read_bytes(), original_logo)
        edit.validate()
        self.assertTrue(logo_path(profile).is_file())

        plan = plan_copy(project, Event())
        destination = self.root / "copia"
        destination.mkdir()
        manifest = copy_project(plan, destination, "Proyecto transportable", Event(), lambda _: None)
        # El proyecto copiado no depende del almacén de perfiles ni de sus originales.
        assets = self.brand / "assets"
        assets.rename(self.brand / "assets-retirados")
        loaded = load_project(manifest, self.tools, Event(), lambda _: None)
        self.assertEqual(loaded.edit.titles, original_titles)
        copied_logo = loaded.edit.overlay.media.path
        self.assertEqual(copied_logo.read_bytes(), original_logo)
        self.assertIn("Proyecto transportable", str(copied_logo))
        self.assertEqual(hashlib.sha256(self.logo.read_bytes()).digest(),
                         hashlib.sha256(copied_logo.read_bytes()).digest())


if __name__ == "__main__":
    unittest.main()
