import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from mi_video_studio.media import Cancelled, Media, MediaError, Tools, capture
from mi_video_studio.project_copy import copy_project, plan_copy, project_folder
from mi_video_studio.projects import Marker, Project, load_project
from mi_video_studio.render import AudioClip, Edit
from mi_video_studio.sequence import VideoClip
from mi_video_studio.trim import split_audio_at


class CopyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "toma.mp4"
        self.source.write_bytes(b"archivo" * 200000)
        media = Media(self.source, 3, 160, 90, 30, False)
        self.project = Project((media,), Edit(media, 0, 3))
        self.plan = plan_copy(self.project, Event())

    def test_cancel_cleanup_and_original(self):
        cancel = Event()
        with self.assertRaises(Cancelled):
            copy_project(self.plan, self.root, "Copia", cancel, lambda _: cancel.set())
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), b"archivo" * 200000)

    def test_changed_source_space_and_collision(self):
        with patch("mi_video_studio.project_copy.shutil.disk_usage", return_value=Mock(free=10)):
            with self.assertRaisesRegex(MediaError, "espacio"):
                copy_project(self.plan, self.root, "Copia", Event(), lambda _: None)
        self.source.write_bytes(b"otra toma")
        with self.assertRaisesRegex(MediaError, "cambió"):
            copy_project(self.plan, self.root, "Copia", Event(), lambda _: None)
        self.assertEqual(list(self.root.iterdir()), [self.source])
        with self.assertRaisesRegex(MediaError, "existe"):
            copy_project(self.plan, self.root, self.source.name, Event(), lambda _: None)
        for name in ("..", "../otro", "CON", " ", "C:\\prueba"):
            with self.assertRaises(MediaError):
                project_folder(self.root, name)

    def test_only_used_omits_missing_unused_and_text_sources(self):
        missing = Media(self.root / "ausente.wav", 2, 0, 0, 0, True)
        project = Project((*self.project.media, missing), self.project.edit, (self.root / "extra.srt",))
        plan = plan_copy(project, Event())
        with self.assertRaisesRegex(MediaError, "ausente"):
            copy_project(plan, self.root, "Copia", Event(), lambda _: None)
        output = copy_project(plan, self.root, "Copia", Event(), lambda _: None, only_used=True)
        record = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(record["sources"], [])
        self.assertEqual(record["media"], [str(Path("Medios") / "toma.mp4")])
        self.assertEqual((output.parent / record["media"][0]).read_bytes(), self.source.read_bytes())
        with self.assertRaisesRegex(MediaError, "existe"):
            copy_project(plan, self.root, "Copia", Event(), lambda _: None, only_used=True)

    def test_moved_copy_opens_homonymous_media_using_its_own_relative_paths(self):
        tools = Tools.detect()
        if tools is None or not tools.verify():
            self.skipTest("Se necesita FFmpeg con libass")
        first_dir, second_dir = self.root / "primera", self.root / "segunda"
        first_dir.mkdir()
        second_dir.mkdir()
        first, second = first_dir / "toma.mp4", second_dir / "toma.mp4"
        for source, color, frequency in ((first, "blue", 440), (second, "red", 660)):
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration=2",
                     "-c:v", "libx264", "-c:a", "aac", source])
        auxiliary = self.root / "guion.srt"
        auxiliary.write_text("1\n00:00:00,000 --> 00:00:00,500\nTexto\n", encoding="utf-8")
        cancel, noop = Event(), lambda _: None
        media = tuple(tools.probe(source) for source in (first, second))
        edit = Edit(media[0], 0, 2, edge=0, following_clips=(VideoClip(media[1], 0, 2),),
                    sound=AudioClip(media[0], 0, 2, fade_out=1.5))
        edit = split_audio_at(edit, 0, 1)
        project = Project(media, edit, (auxiliary,), (Marker(2000, "Cambio de toma"),))
        before = [source.read_bytes() for source in (first, second, auxiliary)]
        output = copy_project(plan_copy(project, cancel), self.root, "Copia", cancel, noop, include_text=True)
        moved = self.root / "Traslado" / "Proyecto"
        moved.parent.mkdir()
        output.parent.rename(moved)
        manifest = moved / output.name
        record = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 13)
        self.assertEqual(list(map(Path, record["media"])), [Path("Medios/toma.mp4"), Path("Medios/toma (2).mp4")])
        self.assertEqual(list(map(Path, record["sources"])), [Path("Medios/guion.srt")])
        loaded = load_project(manifest, tools, cancel, noop)
        copied = tuple(replace(original, path=(moved / name).resolve()) for original, name in zip(media, record["media"]))
        tracks = tuple(track.with_clips(replace(part, media=copied[0]) for part in track.clips)
                       for track in edit.audio_tracks)
        expected = replace(edit.with_audio_tracks(tracks), base=copied[0],
                           following_clips=(replace(edit.clips[1], media=copied[1]),))
        self.assertEqual(loaded, Project(copied, expected, ((moved / record["sources"][0]).resolve(),), project.markers))
        self.assertEqual([source.read_bytes() for source in (first, second, auxiliary)], before)
        self.assertEqual([source.read_bytes() for source in (copied[0].path, copied[1].path, *loaded.sources)], before)
