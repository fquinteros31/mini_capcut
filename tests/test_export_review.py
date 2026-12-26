import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from mi_video_studio.audio_tracks import AudioClip, AudioPart
from mi_video_studio.export_review import active_audio, review_export
from mi_video_studio.media import Cancelled, Media, MediaError, validate_mp4_name
from mi_video_studio.render import Edit, Overlay
from mi_video_studio.sequence import VideoClip
from mi_video_studio.subtitles import CaptionStyle, Cue
from mi_video_studio.titles import Title


class ExportReviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.media = Media(root / "video.mp4", 10, 320, 180, 30, True)
        self.media.path.write_bytes(b"test")
        self.missing = replace(self.media, path=root / "falta.mp4")
        self.edit = Edit(self.media, 0, 5)
        self.tools = Mock()
        self.tools.probe.return_value = self.media

    def test_only_required_sources_block_and_each_file_is_reported_once(self):
        edit = replace(self.edit, following_clips=(VideoClip(self.missing, 0, 1),),
                       overlay=Overlay(self.missing, 0, 1), sound=AudioClip(self.missing, 0, 2))
        errors = [x for x in review_export(self.tools, edit, Event()) if x.blocking]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].selection, ("video", 1))
        self.assertIn("falta.mp4", errors[0].message)
        self.missing.path.touch()
        self.assertIn("vacío", review_export(self.tools, edit, Event())[0].message)
        edit = replace(self.edit, overlay=Overlay(self.missing, 5, 1),
                       sound=AudioClip(self.missing, 0, 2, muted=True),
                       extra_audio=(AudioClip(self.missing, 6, 1),))
        self.assertFalse(any(x.blocking for x in review_export(self.tools, edit, Event())))

    def test_audio_and_range_warnings_are_nonblocking(self):
        track = AudioClip(self.media, 0, 2, name="Voz", volume=0, following_clips=(AudioPart(self.media, 4, 2),))
        edit = replace(self.edit, sound=track, volume=0, titles=(Title("OFERTA", 5, 6),),
                       overlay=Overlay(self.media, 4, 2), cues=(Cue(1, 2, "Texto"),),
                       style=CaptionStyle.from_base("Resaltado"))
        self.assertEqual(len(list(active_audio(edit))), 1)
        issues = review_export(self.tools, replace(edit, overlay=replace(edit.overlay, volume=0)), Event())
        self.assertFalse(any(issue.blocking for issue in issues))
        self.assertIn("sin sonido", issues[0].message)
        self.assertEqual({issue.selection for issue in issues if issue.selection},
                         {("audio", 0), ("audio", 1), ("title", 0), ("subtitle", 0), ("overlay", 0), ("video", 0)})

    def test_clean_edit_and_cancellation(self):
        self.assertEqual(review_export(self.tools, self.edit, Event()), ())
        cancel = Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            review_export(self.tools, self.edit, cancel)

    def test_changed_media_reports_the_block_that_needs_the_full_length(self):
        edit = replace(self.edit, volume=0, overlay=Overlay(self.media, 2, 2, opacity=0, source_start=6))
        cancel = Event()
        self.tools.probe.return_value = replace(self.media, duration=7)
        issues = review_export(self.tools, edit, cancel)
        self.tools.probe.assert_called_once_with(self.media.path, cancel)
        self.assertTrue(issues[0].blocking)
        self.assertEqual(issues[0].selection, ("overlay", 0))
        self.assertIn("necesita llegar", issues[0].message)
        self.assertEqual(list(active_audio(edit)), [f"Superposición 1 · {self.media.path.name}"])
        self.tools.probe.return_value = replace(self.media, width=640)
        self.assertIn("metadatos cambiaron", review_export(self.tools, edit, cancel)[0].message)
        self.tools.probe.return_value = replace(self.media, has_audio=False)
        self.assertEqual(review_export(self.tools, edit, cancel)[0].selection, ("overlay", 0))

    def test_sampling_uses_original_offsets_and_can_block_or_cancel(self):
        edit = replace(self.edit, following_clips=(VideoClip(self.media, 1, 2),),
                       overlay=Overlay(self.media, 0, 1, source_start=1))
        cancel = Event()
        with patch("mi_video_studio.export_review.capture") as sample:
            self.assertEqual(review_export(self.tools, edit, cancel, sample=True), ())
            self.tools.probe.assert_called_once_with(self.media.path, cancel)
            self.assertEqual(sample.call_count, 2)
            args = sample.call_args.args[0]
            self.assertEqual(args[args.index("-ss") + 1], "1.000000")
            self.assertEqual(args[args.index("-t") + 1], "0.300000")
            self.assertEqual(sample.call_args.kwargs["timeout"], 15)
            sample.side_effect = MediaError("Medio dañado")
            self.assertTrue(review_export(self.tools, edit, cancel, sample=True)[0].blocking)
            sample.side_effect = Cancelled("Cancelada")
            with self.assertRaises(Cancelled):
                review_export(self.tools, edit, cancel, sample=True)

    def test_mp4_destination_rejects_reserved_windows_names(self):
        for name in ("CON.mp4", "NUL.mp4", "lpt3.video.mp4"):
            with self.subTest(name=name), self.assertRaisesRegex(MediaError, "reservado"):
                validate_mp4_name(name)
        validate_mp4_name("salida final.MP4")
