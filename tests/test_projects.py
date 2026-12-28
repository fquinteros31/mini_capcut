import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

from mi_video_studio.audio_tracks import AudioPart
from mi_video_studio.block_copy import copy_blocks, paste_blocks
from mi_video_studio.groups import clean_groups, groups, set_group
from mi_video_studio.trim import remove_blocks, remove_interval
from mi_video_studio.media import Media, MediaError, Tools, capture
from mi_video_studio.overlay_geometry import OverlayLoop, overlay_span
from mi_video_studio.projects import (Marker, MissingMedia, Project, find_relinked_media, load_project,
                                      replace_media, save_project)
from mi_video_studio.render import AudioClip, ChromaSettings, Edit, InvalidSource, Overlay
from mi_video_studio.sequence import ClipLook, ClipTransform, Transition, VideoClip
from mi_video_studio.subtitles import CaptionStyle, Cue, Word
from mi_video_studio.titles import Title


class ProjectTests(unittest.TestCase):
    def test_video_speed_roundtrips_and_uses_version_27_only_when_needed(self):
        edit = Edit(self.media, 0, 2, speed=0.5, following_clips=(VideoClip(self.media, 2, 4, speed=2),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 27)
        self.assertEqual(record["edit"]["following_clips"][0]["speed"], 2)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(record | {"version": 26}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 27"):
            load_project(self.project, self, Event(), lambda _: None)
        identity = edit.with_clips(tuple(replace(clip, speed=1) for clip in edit.clips))
        save_project(self.project, replace(project, edit=identity), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 2)
        self.assertNotIn("speed", record["edit"])
        self.assertNotIn("speed", record["edit"]["following_clips"][0])

    def test_clip_placement_and_canvas_background_require_version_26_independently(self):
        framing = ClipTransform(90, crop_right=10)
        placement = replace(framing, scale=75, offset_x=-22, offset_y=10, opacity=50)
        base = Edit(self.media, 0, 2, edge=0, transform=framing)
        for changes in ({"canvas_background": "#327FA0"}, {"transform": placement},
                        {"canvas_background": "#327FA0", "transform": placement}):
            with self.subTest(changes=changes):
                project = Project((self.media,), replace(base, **changes))
                save_project(self.project, project, overwrite=True)
                record = json.loads(self.project.read_text(encoding="utf-8"))
                self.assertEqual(record["version"], 26)
                self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
                self.project.write_text(json.dumps(record | {"version": 25}), encoding="utf-8")
                with self.assertRaisesRegex(MediaError, "versión 26"):
                    load_project(self.project, self, Event(), lambda _: None)
        for fields in ({"scale": 0}, {"offset_x": 102}, {"offset_y": True}, {"opacity": -1}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                ClipTransform(**fields)
        with self.assertRaisesRegex(MediaError, "color de fondo"):
            replace(base, canvas_background="beige").validate(project=True)
        save_project(self.project, Project((self.media,), base), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 25)
        self.assertNotIn("canvas_background", record["edit"])
        self.assertNotIn("scale", record["edit"]["transform"])

    def test_clip_framing_roundtrips_and_uses_version_25_only_when_needed(self):
        orientation = ClipTransform(90)
        transform = replace(orientation, crop_left=15, crop_bottom=20, fit_mode="fill")
        edit = Edit(self.media, 0, 2, edge=0, transform=transform)
        project = Project((self.media,), edit)
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 25)
        self.assertNotIn("crop_right", record["edit"]["transform"])
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.assertEqual(edit.dimensions(), replace(edit, transform=orientation).dimensions())
        self.project.write_text(json.dumps(record | {"version": 24}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 25"):
            load_project(self.project, self, Event(), lambda _: None)
        save_project(self.project, replace(project, edit=replace(edit, transform=orientation)), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 24)
        self.assertNotIn("fit_mode", record["edit"]["transform"])
        for fields in ({"crop_left": True}, {"crop_top": 60, "crop_bottom": 40}, {"crop_right": -1},
                       {"fit_mode": "stretch"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                ClipTransform(**fields)

    def test_clip_orientation_roundtrips_and_preserves_previous_minimum_version(self):
        first = VideoClip(self.media, 0, 2, look=ClipLook(10), transform=ClipTransform(90, flip_vertical=True))
        second = VideoClip(self.media, 2, 4, transform=ClipTransform(180, flip_horizontal=True))
        edit = Edit.from_clips((first, second), edge=0)
        project = Project((self.media,), edit)
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 24)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.assertEqual(edit.dimensions(), (self.media.height, self.media.width))

        self.project.write_text(json.dumps(record | {"version": 23}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 24"):
            load_project(self.project, self, Event(), lambda _: None)
        for fields in ({"rotation": 45}, {"rotation": False}, {"flip_vertical": 1}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                ClipTransform(**fields)

        first = replace(first, transform=ClipTransform())
        save_project(self.project, replace(project, edit=edit.with_clips((first, second))), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 24)
        self.assertNotIn("transform", record["edit"])
        second = replace(second, transform=ClipTransform())
        save_project(self.project, replace(project, edit=edit.with_clips((first, second))), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 4)
        self.assertNotIn("transform", record["edit"]["following_clips"][0])

    def test_caption_writing_roundtrips_and_uses_minimum_version_when_reset(self):
        base = replace(CaptionStyle.from_base("Clásico"), slide_in_ms=225, font="Impact")
        style = replace(base, type_on_ms=600)
        edit = Edit(self.media, 0, 2, style=style, cues=(Cue(0, 1, "Hola"),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 23)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(record | {"version": 22}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 23"):
            load_project(self.project, self, Event(), lambda _: None)
        save_project(self.project, replace(project, edit=replace(edit, style=base)), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 22)
        self.assertNotIn("type_on_ms", record["edit"]["style"])

    def test_caption_slide_roundtrips_and_preserves_previous_format_when_reset(self):
        base = replace(CaptionStyle.from_base("Clásico"), bounce_in_ms=225)
        style = replace(base, slide_in_ms=430, slide_offset=-15)
        edit = Edit(self.media, 0, 2, style=style, cues=(Cue(0, 1, "Hola"),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 22)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(record | {"version": 21}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 22"):
            load_project(self.project, self, Event(), lambda _: None)
        save_project(self.project, replace(project, edit=replace(edit, style=base)), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 21)
        self.assertNotIn("slide_in_ms", record["edit"]["style"])

    def test_caption_bounce_roundtrips_and_preserves_previous_minimum_version(self):
        base = replace(CaptionStyle.from_base("Clásico"), zoom_in_ms=225)
        style = replace(base, bounce_in_ms=430, bounce_peak=125)
        edit = Edit(self.media, 0, 2, style=style, cues=(Cue(0, 1, "Hola"),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 21)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(record | {"version": 20}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 21"):
            load_project(self.project, self, Event(), lambda _: None)
        save_project(self.project, replace(project, edit=replace(edit, style=base)), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 20)
        self.assertNotIn("bounce_in_ms", record["edit"]["style"])

    def test_caption_zoom_roundtrips_and_restoring_defaults_keeps_the_previous_version(self):
        base = replace(CaptionStyle.from_base("Resaltado"), progressive_highlight=True)
        style = replace(base, zoom_in_ms=650, zoom_start=55)
        edit = Edit(self.media, 0, 2, style=style, cues=(Cue(0, 1, "Hola"),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 20)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(data | {"version": 19}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 20"):
            load_project(self.project, self, Event(), lambda _: None)
        save_project(self.project, replace(project, edit=replace(edit, style=base)), overwrite=True)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 19)
        self.assertNotIn("zoom_in_ms", data["edit"]["style"])

    def test_progressive_highlight_uses_version_19_and_roundtrips(self):
        style = replace(CaptionStyle.from_base("Resaltado"), fade_out_ms=420, progressive_highlight=True)
        edit = Edit(self.media, 0, 2, style=style, cues=(Cue(0, 1, "Hola"),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 19)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(data | {"version": 18}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 19"):
            load_project(self.project, self, Event(), lambda _: None)
        original_style = replace(style, progressive_highlight=False)
        save_project(self.project, replace(project, edit=replace(edit, style=original_style)), overwrite=True)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 18)
        self.assertNotIn("progressive_highlight", data["edit"]["style"])

    def test_caption_fades_use_version_18_only_when_enabled(self):
        style = replace(CaptionStyle.from_base("Clásico"), fade_in_ms=180, fade_out_ms=420)
        edit = Edit(self.media, 0, 2, style=style, cues=(Cue(0, 1, "Hola"),))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 18)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(data | {"version": 17}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 18"):
            load_project(self.project, self, Event(), lambda _: None)
        original_style = replace(style, fade_in_ms=0, fade_out_ms=0)
        save_project(self.project, replace(project, edit=replace(edit, style=original_style)), overwrite=True)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 11)
        self.assertNotIn("fade_in_ms", data["edit"]["style"])

    def test_caption_text_and_word_color_roundtrip_and_version(self):
        style = replace(CaptionStyle.from_base("Clásico"), max_lines=2, words_per_line=3,
                        words_per_group=8, letter_case="lower")
        cue = Cue(0, 1, "Hola tú", (Word(0, 0.5, "Hola", "#FF0000"), Word(0.5, 1, "tú")))
        edit = Edit(self.media, 0, 2, cues=(cue,), style=style)
        project = Project((self.media,), edit)
        save_project(self.project, project)
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 17)
        self.assertNotIn("color", data["edit"]["cues"][0]["words"][1])
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        self.project.write_text(json.dumps(data | {"version": 16}), encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión 17"):
            load_project(self.project, self, Event(), lambda _: None)
        older = replace(edit, cues=(), style=CaptionStyle.from_base("Clásico"))
        save_project(self.project, replace(project, edit=older), overwrite=True)
        self.assertEqual(json.loads(self.project.read_text(encoding="utf-8"))["version"], 11)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project = self.root / "proyecto.mvs"
        original = self.root / "medio con ñ.mp4"
        original.write_bytes(b"fixture")
        self.media = Media(original.resolve(), 4.2, 160, 90, 24, True)

    def probe(self, path, _):
        return Media(path, 4.2, 160, 90, 24, True)

    def test_reads_and_resaves_handwritten_manifests_for_all_versions(self):
        photo_path = self.root / "foto.png"
        photo_path.write_bytes(b"fixture")
        photo = Media(photo_path.resolve(), 0, 160, 90, 0, False, still=True)

        def probe(path, cancel):
            return photo if path == photo.path else self.probe(path, cancel)

        tools = SimpleNamespace(probe=probe)
        cancel, noop = Event(), lambda _: None
        media = self.media
        second = {"media": 0, "start": 2, "end": 4, "volume": 65}
        layer = {"media": 0, "start": 0, "duration": 1}
        sound = {"media": 0, "start": 0, "duration": 1.5, "fade_in": 1.5}
        part = {"media": 0, "start": 1.5, "duration": 1.5, "source_start": 1.5, "fade_in": 3}
        style = {"name": "Marca", "base": "Clásico", "font": "Arial", "size": 8,
                 "color": "#AB1234", "outline": 2, "shadow": 1}
        styled_layout = style | {"background_color": "#204080", "background_opacity": 55, "text_opacity": 75,
                                 "alignment": "right", "horizontal_position": 70, "character_spacing": 15}
        changes = (
            {"base": 0, "start": 0, "end": 2, "overlay": layer, "sound": sound,
             "cues": [{"start": 0.25, "end": 1, "text": "¡Hola!"}]},
            {"following_clips": [second], "titles": [{"text": "Apertura", "start": 0, "end": 1}]},
            {"extra_overlays": [{"media": 0, "start": 1.5, "duration": 1, "opacity": 55}]},
            {"look": {"brightness": 8}, "transition": {"kind": "fade", "seconds": 0.25}},
            {"caption_height": 37},
            {"overlay": layer | {"source_start": 0.5}},
            {"extra_audio": [{"media": 0, "start": 0.5, "duration": 1, "name": "Voz", "locked": True}]},
            {"sound": sound | {"following_clips": [part]}},
            {},
            {"group_id": 1, "following_clips": [second | {"group_id": 1}]},
            {"style": style},
            {"following_clips": [second | {"media": 1, "start": 0, "end": 2, "group_id": 1}]},
            {"sound": sound | {"fade_in": 3, "fade_in_phase": 0,
                               "following_clips": [part | {"fade_in_phase": 1.5}]}},
            {"overlay": layer | {"chroma": True, "chroma_settings": {"color": "#FF00FF", "similarity": 9, "blend": 4}}},
            {"overlay": layer | {"chroma": True, "chroma_settings": {"color": "#FF00FF", "similarity": 9, "blend": 4},
                                 "loop": {"seconds": 0.35, "offset": 0.15}}},
            {"style": styled_layout},
        )
        checks = (
            lambda project: (project.edit.overlay, project.edit.sound, project.edit.cues),
            lambda project: (project.edit.clips[1], project.edit.titles),
            lambda project: project.edit.overlays[1].opacity,
            lambda project: (project.edit.look, project.edit.transition),
            lambda project: project.edit.caption_height,
            lambda project: project.edit.overlay.source_start,
            lambda project: project.edit.audio_tracks[1],
            lambda project: project.edit.sound.following_clips,
            lambda project: project.markers,
            lambda project: groups(project.edit),
            lambda project: project.edit.style,
            lambda project: project.edit.clips[1].media,
            lambda project: tuple(clip.fade_in_phase for clip in project.edit.sound.clips),
            lambda project: project.edit.overlay.chroma_settings,
            lambda project: project.edit.overlay.loop,
            lambda project: project.edit.style,
        )
        expected = (
            (Overlay(media, 0, 1), AudioClip(media, 0, 1.5, fade_in=1.5), (Cue(0.25, 1, "¡Hola!"),)),
            (VideoClip(media, 2, 4, 65), (Title("Apertura", 0, 1),)),
            55, (ClipLook(8), Transition("fade", 0.25)), 37, 0.5,
            AudioClip(media, 0.5, 1, name="Voz", locked=True),
            (AudioPart(media, 1.5, 1.5, source_start=1.5, fade_in=3),),
            (Marker(500, "Entrada"),), {1: {("video", 0), ("video", 1)}},
            CaptionStyle(**style), photo, (0, 1.5), ChromaSettings("#FF00FF", 9, 4), OverlayLoop(0.35, 0.15),
            CaptionStyle(**styled_layout),
        )
        source = {"format": "mi-video-studio", "media": [media.path.name]}
        output = self.root / "guardado.mvs"
        composition = {}
        for version, (change, read_feature, feature) in enumerate(zip(changes, checks, expected, strict=True), 1):
            with self.subTest(version=version):
                composition.update(change)
                if version == 9:
                    source["markers"] = [{"time_ms": 500, "label": "Entrada"}]
                if version == 12:
                    source["media"].append(photo_path.name)
                manifest = source | {"version": version, "edit": composition}
                self.project.write_text(json.dumps(manifest), encoding="utf-8")
                project = load_project(self.project, tools, cancel, noop)
                self.assertEqual(read_feature(project), feature)
                if version < 13:
                    self.assertTrue(all(clip.fade_in_phase is None for clip in project.edit.sound.clips))
                if version < 14:
                    self.assertIsNone(project.edit.overlay.chroma_settings)
                if version < 15:
                    self.assertIsNone(project.edit.overlay.loop)
                save_project(output, project, overwrite=True)
                record = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(record["version"], version)
                self.assertEqual(record["media"], source["media"])
                self.assertEqual(load_project(output, tools, cancel, noop), project)
                if version == 12:
                    without_photo = replace(project.edit, following_clips=(VideoClip(media, 2, 4, 65, group_id=1),))
                    save_project(output, replace(project, edit=without_photo), overwrite=True)
                    self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["version"], 11)
                if version == 14:
                    reset = project.edit.with_overlays((replace(project.edit.overlay, chroma_settings=None),
                                                        *project.edit.extra_overlays))
                    save_project(output, replace(project, edit=reset), overwrite=True)
                    self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["version"], 13)
                if version == 15:
                    reset = project.edit.with_overlays((replace(project.edit.overlay, loop=None), *project.edit.extra_overlays))
                    save_project(output, replace(project, edit=reset), overwrite=True)
                    self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["version"], 14)
                if version == 16:
                    reset = replace(project.edit, style=CaptionStyle(**style))
                    save_project(output, replace(project, edit=reset), overwrite=True)
                    older = json.loads(output.read_text(encoding="utf-8"))
                    self.assertEqual(older["version"], 15)
                    self.assertNotIn("background_opacity", older["edit"]["style"])
                    self.project.write_text(json.dumps(manifest | {"version": 15}), encoding="utf-8")
                    with self.assertRaisesRegex(MediaError, "versión 16"):
                        load_project(self.project, tools, cancel, noop)

    def test_pasting_a_repeated_layer_keeps_the_cycle_and_phase(self):
        layer = Overlay(self.media, 0, 1.2, source_start=3.6, loop=OverlayLoop(0.4, 0.2))
        edit = Edit(self.media, 0, 4, overlay=layer)
        copied = copy_blocks(edit, (("overlay", 0),))
        result, selection = paste_blocks(edit, copied, 2)
        self.assertEqual(selection, (("overlay", 1),))
        self.assertEqual(result.overlays[1], replace(layer, start=2))
        self.assertAlmostEqual(overlay_span(result.overlays[1], edit.duration), 1.2)
        self.assertAlmostEqual(overlay_span(replace(layer, loop=None), edit.duration), 0.6)
        updated_media = replace(self.media, audio_index=1, audio_streams=2)
        updated = replace_media(Project((self.media,), edit), updated_media).edit
        result, selection = paste_blocks(updated, copied, 2, media_by_path={self.media.path: updated_media})
        self.assertEqual(selection, (("overlay", 1),))
        self.assertEqual(result.overlays[1], replace(layer, start=2, media=updated_media))
        self.assertEqual(result.overlays[1].loop, layer.loop)
        self.assertAlmostEqual(overlay_span(result.overlays[1], updated.duration), 1.2)
        with self.assertRaisesRegex(MediaError, "cubrir todo el ciclo"):
            edit.with_overlays((replace(layer, loop=OverlayLoop(0.7)),)).validate()

    def test_manifest_rejects_null_audio_selection(self):
        save_project(self.project, Project((self.media,), Edit(self.media, 0, 1)))
        record = json.loads(self.project.read_text(encoding="utf-8"))
        for version in (34, 35):
            with self.subTest(version=version):
                self.project.write_text(json.dumps(record | {"version": version, "media_audio": None}),
                                        encoding="utf-8")
                with self.assertRaisesRegex(MediaError, "flujos de audio|versión 35"):
                    load_project(self.project, self, Event(), lambda _: None)

    def test_relinking_checks_audio_stream_count_and_applies_selected_index(self):
        tools = Tools.detect()
        if tools is None:
            self.skipTest("FFmpeg y FFprobe no disponibles")
        with TemporaryDirectory(prefix="mvs-revincular-flujos-") as directory:
            root = Path(directory).resolve()
            folder = root / "nueva"
            mono_dir, multi_dir = folder / "uno", folder / "dos"
            mono_dir.mkdir(parents=True)
            multi_dir.mkdir(parents=True)
            mono, multi = mono_dir / "Toma.mkv", multi_dir / "Toma.mkv"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=green:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                     "-c:a", "pcm_s16le", "-shortest", mono])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                     "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                     "-c:a", "pcm_s16le", "-shortest", multi])
            missing_default = root / "viejo" / "a" / "Toma.mkv"
            missing_second = root / "viejo" / "b" / "Toma.mkv"
            first = Media(missing_default, 2, 160, 90, 30, True, audio_index=0, audio_streams=2)
            second = replace(first, path=missing_second, audio_index=1)
            edit = Edit(first, 0, 1.5, edge=0, sound=AudioClip(second, 0, 1.5))
            manifest = save_project(root / "flujos.mvs", Project((first, second), edit))
            options = find_relinked_media(manifest, folder, (missing_default, missing_second), {}, tools,
                                          Event(), lambda _: None)
            self.assertEqual({(media.path, media.audio_index) for media in options[missing_default]},
                             {(mono.resolve(), 0), (multi.resolve(), 0)})
            self.assertEqual([(media.path, media.audio_index) for media in options[missing_second]],
                             [(multi.resolve(), 1)])
            loaded = load_project(manifest, tools, Event(), lambda _: None,
                                  {missing_default: mono, missing_second: multi})
            self.assertEqual((loaded.edit.base.audio_index, loaded.edit.sound.media.audio_index), (0, 1))
            self.assertEqual((loaded.edit.base.path, loaded.edit.sound.media.path),
                             (mono.resolve(), multi.resolve()))

    def test_project_rejects_invalid_chroma_settings_and_requires_version_14(self):
        settings = {"color": "#FF00FF", "similarity": 9, "blend": 4}
        cancel = Event()
        for version, key, reason in ((13, settings, "versión 14"), (14, settings | {"color": "red"}, "color"),
                                     (14, settings | {"similarity": 0}, "tolerancia"),
                                     (14, settings | {"blend": True}, "suavidad")):
            with self.subTest(version=version, key=key):
                edit = {"base": 0, "start": 0, "end": 2,
                        "overlay": {"media": 0, "start": 0, "duration": 1, "chroma": True, "chroma_settings": key}}
                manifest = {"format": "mi-video-studio", "version": version, "media": [self.media.path.name],
                            "edit": edit}
                self.project.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(MediaError, reason):
                    load_project(self.project, SimpleNamespace(probe=self.probe), cancel, lambda _: None)

    def test_persistent_groups_roundtrip_copy_and_trim(self):
        media = self.media
        edit = Edit(media, 0, 2, following_clips=(VideoClip(media, 2, 4),),
                    sound=AudioClip(media, 0, 0.5, following_clips=(AudioPart(media, 0.5, 0.5),)),
                    overlay=Overlay(media, 0, 1), titles=(Title("Hola", 0, 1),), cues=(Cue(0, 1, "Bien"),))
        videos = {("video", 0), ("video", 1)}
        timed = {("audio", 0), ("audio", 1), ("title", 0), ("subtitle", 0), ("overlay", 0)}
        with self.assertRaises(MediaError):
            set_group(edit, videos | timed)
        grouped = set_group(set_group(edit, videos), timed)
        project = Project((media,), grouped, markers=(Marker(100, "Inicio"),))
        save_project(self.project, project)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 10)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None), project)
        repeated, indices = paste_blocks(grouped, copy_blocks(grouped, videos), 1)
        self.assertEqual(indices, (("video", 2), ("video", 3)))
        self.assertEqual(groups(repeated)[3], set(indices))
        pasted, selected = paste_blocks(grouped, copy_blocks(grouped, timed), 2)
        self.assertEqual(groups(pasted), {1: videos, 2: timed, 3: set(selected)})
        cut = clean_groups(remove_interval(pasted, 0, 2))
        self.assertEqual(groups(cut), {3: timed})
        single = clean_groups(remove_blocks(cut, timed - {("title", 0)}))
        self.assertEqual(groups(single), {})
        undone = set_group(set_group(grouped, videos, remove=True), timed, remove=True)
        self.assertEqual(undone, edit)
        save_project(self.project, Project((media,), undone), overwrite=True)
        text = self.project.read_text(encoding="utf-8")
        self.assertNotIn("group_id", text)
        self.assertEqual(json.loads(text)["version"], 8)
        record["edit"]["overlay"]["group_id"] = 1
        self.project.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(MediaError):
            load_project(self.project, self, Event(), lambda _: None)

    def test_roundtrip_and_media_relink(self):
        edit = Edit(self.media, 0.25, 3.75, "9:16", 480, 24, 0, Overlay(self.media, 0.3, 1.2),
                    (Cue(0.1, 0.7, "¡Hola!", (Word(0.1, 0.7, "¡Hola!"),)),), "Por palabra",
                    AudioClip(self.media, 0.4, 1.4, 0.3, 80, 0.1, 0.2))
        save_project(self.project, Project((self.media,), edit))
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["media"], [self.media.path.name])
        loaded = load_project(self.project, self, Event(), lambda _: None)
        self.assertEqual(loaded.edit, edit)
        relocated = self.root / "movido.mp4"
        self.media.path.rename(relocated)
        with self.assertRaises(MissingMedia) as error:
            load_project(self.project, self, Event(), lambda _: None)
        self.assertEqual(error.exception.paths, (self.media.path,))
        loaded = load_project(self.project, self, Event(), lambda _: None, {self.media.path: relocated})
        self.assertEqual(loaded.edit.base.path, relocated.resolve())
        self.assertEqual(loaded.edit.overlay.media.path, relocated.resolve())
        self.assertEqual(loaded.edit.sound.media.path, relocated.resolve())

    def test_manifest_validation_and_no_implicit_overwrite(self):
        save_project(self.project, Project())
        initial = self.project.read_bytes()
        with self.assertRaises(FileExistsError):
            save_project(self.project, Project((self.media,)))
        self.assertEqual(self.project.read_bytes(), initial)
        self.project.write_text('{"format":"mi-video-studio","version":99}', encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "versión"):
            load_project(self.project, self, Event(), lambda _: None)

    def test_manifest_rejects_invalid_blocks_before_searching_for_missing_media(self):
        edit = Edit(self.media, 0, 1)
        save_project(self.project, Project((self.media,), edit))
        record = json.loads(self.project.read_text(encoding="utf-8"))
        record["media"] = ["ausente.mp4"]
        for patch, message in (({"sources": "archivo.srt"}, "sources"),
                               ({"edit": []}, "objeto"),
                               ({"edit": record["edit"] | {"start": 0.9, "end": 0.5}}, "Clip 1"),
                               ({"edit": record["edit"] | {"fps": True}}, "FPS"),
                               ({"edit": record["edit"] | {"end": float("nan")}}, "Clip 1"),
                               ({"edit": record["edit"] | {"base": True}}, "Índice"),
                               ({"edit": record["edit"] | {"cues": {}}}, "cues"),
                               ({"edit": record["edit"] | {"edge": 360}}, "resolución")):
            with self.subTest(patch=patch):
                self.project.write_text(json.dumps(record | patch), encoding="utf-8")
                with self.assertRaisesRegex(MediaError, message) as error:
                    load_project(self.project, self, Event(), lambda _: None)
                self.assertNotIsInstance(error.exception, MissingMedia)

    def test_rejects_shorter_replacement_and_keeps_future_layers(self):
        edit = Edit(self.media, 0, 2, overlay=Overlay(self.media, 3, 0.5))
        save_project(self.project, Project((self.media,), edit))
        previous = self.project.read_bytes()
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None).edit, edit)

        class ShortMedia:
            def probe(_, path, cancel):
                return replace(self.media, path=path, duration=1)

        with self.assertRaisesRegex(InvalidSource, "Clip 1") as error:
            load_project(self.project, ShortMedia(), Event(), lambda _: None)
        self.assertEqual(error.exception.path, self.media.path)
        self.assertEqual(self.project.read_bytes(), previous)
        invalid = Project((self.media,), replace(edit, start=3))
        with self.assertRaisesRegex(MediaError, "Clip 1"):
            save_project(self.project, invalid, overwrite=True)
        self.assertEqual(self.project.read_bytes(), previous)
        backup = save_project(self.root / "recuperacion.mvs", invalid, recovery_name="Copia de emergencia")
        self.assertTrue(backup.is_file())

    def test_markers_are_persisted_without_changing_unmarked_project_versions(self):
        edit = Edit(self.media, 0, 4, sound=AudioClip(self.media, 0, 1, name="Voz"))
        project = Project((self.media,), edit)
        save_project(self.project, project)
        self.assertEqual(json.loads(self.project.read_text(encoding="utf-8"))["version"], 7)
        self.assertFalse(load_project(self.project, self, Event(), lambda _: None).markers)
        first, last = Marker(1400, "Corte & pausa"), Marker(2800, "Cierre")
        save_project(self.project, Project(project.media, edit, markers=(last, first)), overwrite=True)
        record = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 9)
        loaded = load_project(self.project, self, Event(), lambda _: None)
        self.assertEqual(loaded.markers, (first, last))
        self.assertEqual(loaded.edit, edit)
        record["markers"].append(record["markers"][0])
        self.project.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(MediaError):
            load_project(self.project, self, Event(), lambda _: None)

    def test_sequence_save_and_load_keeps_index_order_and_duplicate_references(self):
        other = self.root / "otro.mp4"
        other.write_bytes(b"second fixture")
        alternate = self.probe(other.resolve(), None)
        edit = Edit(self.media, 0.2, 1.4, following_clips=(VideoClip(alternate, 0.4, 1.1, 50),
                                                        VideoClip(self.media, 2.1, 3.9)),
                    titles=(Title("Compra aquí", 1.15, 3.55, color="#FFE066"),))
        save_project(self.project, Project((self.media, alternate), edit))
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 2)
        self.assertEqual([entry["media"] for entry in data["edit"]["following_clips"]], [1, 0])
        loaded = load_project(self.project, self, Event(), lambda _: None)
        self.assertEqual(loaded.edit, edit)
        self.assertAlmostEqual(loaded.edit.duration, 3.7)

    def test_stacked_overlays_persist_order_and_opacity(self):
        front = Overlay(self.media, 0.4, 1, 50, 20, 15, opacity=65)
        back = Overlay(self.media, 0.2, 2, 75, 45, 45)
        edit = Edit(self.media, 0, 3, overlay=back, extra_overlays=(front,))
        save_project(self.project, Project((self.media,), edit))
        manifest = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], 3)
        self.assertNotIn("opacity", manifest["edit"]["overlay"])
        loaded = load_project(self.project, self, Event(), lambda _: None)
        self.assertEqual(loaded.edit.overlays, (back, front))

    def test_version_four_round_trip_keeps_adjustments_and_transition(self):
        clip = VideoClip(self.media, 0, 2, look=ClipLook(-10, 125, 85))
        edit = Edit(self.media, 2, 4, transition=Transition("wipeleft", 0.4), following_clips=(clip,))
        save_project(self.project, Project((self.media,), edit))
        manifest = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], 4)
        loaded = load_project(self.project, self, Event(), lambda _: None)
        self.assertEqual(loaded.edit, edit)
        self.assertAlmostEqual(loaded.edit.duration, 3.6)
        self.assertEqual(loaded.edit.caption_height, 0)

    def test_version_five_keeps_subtitle_height(self):
        edit = Edit(self.media, 0, 2, caption_height=30, cues=(Cue(0, 1, "¡Hola!"),))
        save_project(self.project, Project((self.media,), edit))
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 5)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None).edit, edit)
        data["edit"]["caption_height"] = 110
        self.project.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(MediaError):
            load_project(self.project, self, Event(), lambda _: None)

    def test_version_six_keeps_overlay_trimming(self):
        edit = Edit(self.media, 0, 3, overlay=Overlay(self.media, 0, 1.5, source_start=0.75))
        save_project(self.project, Project((self.media,), edit))
        data = json.loads(self.project.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 6)
        self.assertEqual(load_project(self.project, self, Event(), lambda _: None).edit, edit)
