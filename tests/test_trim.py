import unittest
from dataclasses import replace
from pathlib import Path

from mi_video_studio.block_copy import copy_blocks, paste_blocks
from mi_video_studio.media import Media, MediaError
from mi_video_studio.projects import Project, replace_media
from mi_video_studio.render import AudioClip, Edit, Overlay
from mi_video_studio.sequence import ClipLook, Transition, VideoClip
from mi_video_studio.subtitles import Cue, Word
from mi_video_studio.titles import Title
from mi_video_studio.trim import cut_at_head, remove_blocks, remove_interval


class TrimTests(unittest.TestCase):
    def setUp(self):
        media = Media(Path("fuente.mp4"), 8, 192, 108, 30, True)
        self.edit = Edit(media, 0, 4, edge=0, following_clips=(VideoClip(media, 4, 8),),
                         sound=AudioClip(media, 1, 5, source_start=1, fade_in=1.5, fade_out=1),
                         overlay=Overlay(media, 1, 4),
                         cues=(Cue(1, 3, "primera segunda", (Word(1, 1.7, "primera"), Word(2.2, 2.8, "segunda"))),),
                         titles=(Title("Hola", 4, 7),))

    def test_removing_first_blocks_preserves_every_promoted_clip_and_layer_field(self):
        media = replace(self.edit.base, path=Path("segundo.mp4"))
        promoted = VideoClip(media, 1.2, 4.7, 62, ClipLook(15, 114, 92), Transition("fade", 0.5), 3)
        last = VideoClip(self.edit.base, 4, 7, group_id=3)
        layer = replace(self.edit.overlay, media=media, start=0.3, source_start=0.6, opacity=42, chroma=True)
        edit = replace(self.edit, following_clips=(promoted, last), extra_overlays=(layer,))
        result = remove_blocks(edit, {("video", 0), ("overlay", 0)})
        self.assertEqual(result.clips, (promoted, last))
        self.assertEqual(result.overlays, (layer,))
        self.assertEqual(result.audio_tracks, edit.audio_tracks)
        self.assertEqual(result.cues, edit.cues)
        self.assertEqual(result.titles, edit.titles)
        result.validate()

    def test_copy_blocks_video_order_and_mixed_selection(self):
        edit = self.edit
        copied = copy_blocks(edit, {("video", 1), ("video", 0)})
        result, selection = paste_blocks(edit, copied, 2)
        self.assertEqual(result.clips, (edit.clips[0], *edit.clips, edit.clips[1]))
        self.assertEqual(selection, (("video", 1), ("video", 2)))
        self.assertEqual(result.titles, edit.titles)
        with self.assertRaisesRegex(MediaError, "por separado"):
            copy_blocks(edit, {("video", 1), ("audio", 0)})

    def test_copy_blocks_locked_track_collisions_and_end(self):
        edit = replace(self.edit, sound=replace(self.edit.sound, duration=1))
        copied = copy_blocks(edit, {("audio", 0), ("overlay", 0)})
        with self.assertRaisesRegex(MediaError, "Desbloquea"):
            paste_blocks(replace(edit, sound=replace(edit.sound, locked=True)), copied, 3)
        with self.assertRaisesRegex(MediaError, "quepan"):
            paste_blocks(edit, copied, 5)
        with self.assertRaisesRegex(MediaError, "subtítulos"):
            paste_blocks(edit, copy_blocks(edit, {("subtitle", 0)}), 2)
        with self.assertRaisesRegex(MediaError, "idéntica"):
            paste_blocks(edit, copy_blocks(edit, {("title", 0)}), 4)

    def test_copy_blocks_two_audio_lanes_and_earlier_subtitle(self):
        voice = replace(self.edit.sound, start=4, duration=1, name="Voz")
        music = replace(voice, start=5, name="Música")
        edit = replace(self.edit, sound=voice, extra_audio=(music,), cues=(Cue(4, 5, "Hola"),))
        copied = copy_blocks(edit, {("audio", 0), ("audio", 1), ("subtitle", 0)})
        result, selection = paste_blocks(edit, copied, 0)
        self.assertEqual(set(selection), {("audio", 1), ("audio", 3), ("subtitle", 0)})
        self.assertEqual(result.cues[0].start, 0)
        self.assertEqual(result.sound.clips[1].start, 0)
        self.assertEqual(result.extra_audio[0].clips[1].start, 1)

    def test_paste_after_changing_audio_stream_uses_current_media(self):
        source = replace(self.edit.base, audio_streams=2, audio_index=0)
        selected = replace(source, audio_index=1)
        sound = AudioClip(source, 1, 1, source_start=1, name="Voz")
        layer = Overlay(source, 1, 1)
        edit = Edit(source, 0, 4, edge=0, sound=sound, overlay=layer)
        updated = replace_media(Project((source,), edit), selected).edit
        copied = copy_blocks(edit, {("audio", 0), ("overlay", 0)})
        with self.assertRaisesRegex(MediaError, "Vuelve a importar"):
            paste_blocks(updated, copied, 3, media_by_path={})
        result, selected_blocks = paste_blocks(updated, copied, 3, media_by_path={source.path: selected})
        self.assertEqual(set(selected_blocks), {("audio", 1), ("overlay", 1)})
        self.assertEqual(result.sound.clips[1].media, selected)
        self.assertEqual(result.overlays[1].media, selected)
        self.assertEqual((result.sound.clips[1].start, result.overlays[1].start), (3, 3))
        videos = copy_blocks(edit, {("video", 0)})
        pasted, indices = paste_blocks(updated, videos, 1, media_by_path={source.path: selected})
        self.assertEqual(indices, (("video", 1),))
        self.assertTrue(all(clip.media == selected for clip in pasted.clips))

    def test_left_cut_all_tracks_preserves_source_positions_and_aligns_at_zero(self):
        revised = cut_at_head(self.edit, 2, from_left=True)
        self.assertEqual(revised.duration, 6)
        self.assertEqual((revised.start, revised.end), (2, 4))
        self.assertEqual((revised.overlay.start, revised.overlay.source_start, revised.overlay.duration), (0, 1, 3))
        self.assertEqual((revised.sound.start, revised.sound.source_start, revised.sound.duration), (0, 2, 4))
        self.assertEqual((revised.sound.fade_in, revised.sound.fade_in_phase), (1.5, 1))
        self.assertEqual(revised.cues[0].text, "segunda")
        self.assertAlmostEqual(revised.cues[0].words[0].start, 0.2)
        self.assertEqual((revised.titles[0].start, revised.titles[0].end), (2, 5))
        revised.validate()

    def test_right_cut_all_tracks_clips_audio_and_text_at_end(self):
        revised = cut_at_head(self.edit, 5, from_left=False)
        self.assertEqual(revised.duration, 5)
        self.assertEqual((revised.following_clips[0].start, revised.following_clips[0].end), (4, 5))
        self.assertEqual(revised.sound.duration, 4)
        self.assertEqual(revised.sound.fade_out, 0)
        self.assertEqual(revised.titles[0].end, 5)

    def test_audio_and_video_can_be_cut_independently(self):
        sound = cut_at_head(self.edit, 2, from_left=True, selection=("audio", 0))
        self.assertEqual((sound.sound.start, sound.sound.source_start, sound.sound.duration), (2, 2, 4))
        self.assertEqual(sound.clips, self.edit.clips)
        video = cut_at_head(self.edit, 6, from_left=False, selection=("video", 1))
        self.assertEqual(video.following_clips[0].end, 6)
        self.assertEqual(video.sound, self.edit.sound)
        with self.assertRaisesRegex(MediaError, "dentro del bloque"):
            cut_at_head(self.edit, 6, from_left=True, selection=("video", 0))

    def test_cut_inside_transition_keeps_the_side_clip(self):
        edit = replace(self.edit, transition=Transition("fade", 1))
        right = cut_at_head(edit, 3.5, from_left=True)
        self.assertEqual(right.clips[0].start, 4.5)
        self.assertEqual(right.duration, 3.5)
        left = cut_at_head(edit, 3.5, from_left=False)
        self.assertEqual(left.clips[0].end, 3.5)
        self.assertIsNone(left.clips[0].transition)

    def test_remove_interval_keeps_all_tracks_aligned(self):
        still = Media(Path("foto.png"), 0, 80, 80, 0, False, still=True)
        edit = replace(self.edit, extra_overlays=(Overlay(still, 1, 6),),
                       titles=(Title("Fijo", 0, 8), *self.edit.titles))
        revised = remove_interval(edit, 2, 2.5)
        self.assertEqual(revised.duration, 7.5)
        self.assertEqual([(clip.start, clip.end) for clip in revised.clips], [(0, 2), (2.5, 4), (4, 8)])
        self.assertEqual([(clip.start, clip.duration, clip.source_start) for clip in revised.sound.clips],
                         [(1, 1, 1), (2, 3.5, 2.5)])
        self.assertEqual([(item.start, item.duration, item.source_start) for item in revised.overlays],
                         [(1, 1, 0), (2, 2.5, 1.5), (1, 5.5, 0)])
        self.assertEqual([(cue.start, cue.end, cue.text) for cue in revised.cues],
                         [(1, 2, "primera"), (2, 2.5, "segunda")])
        self.assertAlmostEqual(revised.cues[1].words[0].end, 2.3)
        self.assertEqual([(title.start, title.end) for title in revised.titles], [(0, 7.5), (3.5, 6.5)])

    def test_remove_interval_preserves_a_kept_transition_and_removes_a_cut_transition(self):
        edit = replace(self.edit, transition=Transition("fade", 1))
        revised = remove_interval(edit, 5, 6)
        self.assertEqual(revised.duration, 6)
        self.assertEqual(revised.clips[0].transition, edit.transition)
        self.assertEqual([(clip.start, clip.end) for clip in revised.clips], [(0, 4), (4, 6), (7, 8)])
        removed = remove_interval(edit, 3, 4)
        self.assertEqual(removed.duration, 6)
        self.assertIsNone(removed.clips[0].transition)
        self.assertEqual([(clip.start, clip.end) for clip in removed.clips], [(0, 3), (5, 8)])
        with self.assertRaisesRegex(MediaError, "dentro de una transición"):
            remove_interval(edit, 3.5, 6)

    def test_remove_interval_protects_locked_audio_and_last_frame(self):
        edit = replace(self.edit, sound=replace(self.edit.sound, name="Voz", locked=True))
        self.assertEqual(remove_interval(edit, 6, 7).sound, edit.sound)
        with self.assertRaisesRegex(MediaError, "Desbloquea «Voz»"):
            remove_interval(edit, 0.2, 0.8)
        with self.assertRaisesRegex(MediaError, "al menos un fotograma"):
            remove_interval(edit, 0, 8)

