import unittest
from pathlib import Path

from mi_video_studio.media import Media, MediaError
from mi_video_studio.render import Edit
from mi_video_studio.sequence import (ClipLook, Transition, VideoClip, clip_at, montage, prepare_video_replacement,
                                      replace_video_clip, split_clips)
from mi_video_studio.trim import cut_at_head


class SequenceTests(unittest.TestCase):
    def test_speed_separates_source_from_timeline_for_split_trim_and_replacement(self):
        video = Media(Path("video.mp4"), 8, 640, 360, 30, True)
        photo = Media(Path("foto.png"), 0, 640, 360, 0, False, still=True)
        for speed in (0.5, 1, 2):
            with self.subTest(speed=speed):
                clip = VideoClip(video, 1, 5, speed=speed)
                self.assertEqual(clip.source_duration, 4)
                self.assertEqual(clip.duration, 4 / speed)
                self.assertEqual(clip.source_time(0.5), 1 + 0.5 * speed)
                self.assertEqual(clip.timeline_offset(clip.source_time(0.5)), 0.5)
                parts = split_clips((clip,), 0, 0.5, 30)
                self.assertEqual((parts[0].end, parts[1].start), (clip.source_time(0.5),) * 2)
                self.assertEqual(tuple(part.speed for part in parts), (speed, speed))
                self.assertEqual([span.frames for span in montage(parts, 30)], [15, round(120 / speed) - 15])
                edit = Edit.from_clips((clip,))
                trimmed = cut_at_head(edit, 0.5, from_left=True)
                self.assertEqual(trimmed.start, clip.source_time(0.5))
                self.assertEqual(trimmed.duration, edit.duration - 0.5)
                self.assertEqual(trimmed.speed, speed)
                frozen, = replace_video_clip((clip,), 0, photo, 30, keep_duration=True)
                self.assertEqual((frozen.speed, frozen.duration), (1, clip.duration))
                replaced, = replace_video_clip((clip,), 0, video, 30, keep_duration=True)
                self.assertEqual((replaced.speed, replaced.duration, replaced.end), (speed, clip.duration, 4))
        for bad in (0, 3, True, "2"):
            with self.subTest(speed=bad), self.assertRaises(ValueError):
                VideoClip(video, 1, 5, speed=bad)
        with self.assertRaises(ValueError):
            VideoClip(photo, 0, 2, speed=2)

    def test_clip_replacement_keeps_block_properties_and_recomputes_a_short_transition(self):
        original = Media(Path("original.mp4"), 4, 640, 360, 30, True)
        short = Media(Path("corto.mp4"), 0.4, 640, 360, 30, True)
        photo = Media(Path("foto.png"), 0, 640, 360, 0, False, still=True)
        group = (VideoClip(original, 1, 3, 60, ClipLook(15), Transition("fade", 0.8), 3),
                 VideoClip(original, 2, 4, group_id=3))
        expected = (60, ClipLook(15), Transition("fade", 0.8), 3)
        with_photo = replace_video_clip(group, 0, photo, 30, keep_duration=False)
        with_video = replace_video_clip(with_photo, 0, original, 30, keep_duration=True)
        shortened = replace_video_clip(group, 0, short, 30, keep_duration=False)
        for clips, source, end, overlap in ((with_photo, photo, 2, 24), (with_video, original, 2, 24),
                                             (shortened, short, 0.4, 6)):
            self.assertIs(clips[1], group[1])
            clip = clips[0]
            self.assertEqual((clip.media, clip.start, clip.end), (source, 0, end))
            self.assertEqual((clip.volume, clip.look, clip.transition, clip.group_id), expected)
            self.assertEqual(montage(clips, 30)[0].overlap, overlap)
        with self.assertRaisesRegex(MediaError, "más corto"):
            replace_video_clip(group, 0, short, 30, keep_duration=True)

        short_option = prepare_video_replacement(group, 0, short, 30)
        self.assertEqual(short_option.full, shortened)
        self.assertIsNone(short_option.same_duration)
        self.assertEqual((short_option.before_end, short_option.after_end), (3.2, 2.2))
        self.assertTrue(short_option.adjusts_transition)

        long_option = prepare_video_replacement(group, 0, original, 30)
        self.assertEqual((long_option.before_end, long_option.after_end), (3.2, 5.2))
        self.assertEqual(long_option.same_duration, with_video)
        self.assertFalse(long_option.adjusts_transition)

        still_option = prepare_video_replacement(group, 0, photo, 30)
        self.assertEqual(still_option.full, with_photo)
        self.assertIs(still_option.same_duration, still_option.full)
        self.assertEqual(still_option.before_end, still_option.after_end)

    def test_split_preserves_first_and_last_frame_with_fractional_origins(self):
        source = Media(Path("clip.mp4"), 10, 640, 360, 30, True)
        photo = Media(Path("foto.png"), 0, 640, 360, 0, False, still=True)
        for fps in (24, 25, 30, 50, 60):
            for media in (source, photo):
                clips = (VideoClip(source, 0, 2.4 / fps),
                         VideoClip(media, 0.12345, 1.12345, 76, ClipLook(brightness=10), group_id=4))
                before = montage(clips, fps)
                for frame in (1, fps - 1):
                    with self.subTest(fps=fps, photo=media.still, frame=frame):
                        updated = split_clips(clips, 1, frame / fps, fps)
                        spans = montage(updated, fps)
                        self.assertEqual([span.frames for span in spans], [before[0].frames, frame, fps - frame])
                        self.assertAlmostEqual(updated[1].end, clips[1].start + frame / fps, delta=1e-8)
                        self.assertEqual(updated[1].end, updated[2].start)
                        self.assertEqual(updated[2].end, clips[1].end)
                        self.assertEqual([(part.volume, part.look, part.group_id) for part in updated[1:]],
                                         [(76, ClipLook(brightness=10), 4)] * 2)

    def test_split_keeps_grid_at_accumulated_half_frame_boundary(self):
        source = Media(Path("clip.mp4"), 3, 640, 360, 30, True)
        clips = (VideoClip(source, 0, 2.5 / 30), VideoClip(source, 0.12345, 1.12345))
        split = split_clips(clips, 1, 1 / 30, 30)
        self.assertEqual([span.frames for span in montage(split, 30)], [2, 1, 29])
        self.assertAlmostEqual(split[1].end, 0.12345 + 1 / 30, delta=1e-8)

    def test_split_adjusts_to_source_only_when_requested_frame_survives(self):
        source = Media(Path("clip.mp4"), 1, 640, 360, 30, True)
        clips = (VideoClip(source, 0, 0.092),)
        updated = split_clips(clips, 0, 2 / 30, 30)
        self.assertAlmostEqual(updated[0].end, 0.092 - 1 / 30)
        self.assertEqual([span.frames for span in montage(updated, 30)], [2, 1])
        with self.assertRaisesRegex(MediaError, "fotograma"):
            split_clips((VideoClip(source, 0, 0.06),), 0, 1 / 30, 30)

    def test_split_rejects_shorter_incoming_or_outgoing_transition(self):
        source = Media(Path("clip.mp4"), 10, 640, 360, 30, True)
        transition = Transition("fade", 0.3)
        clips = (VideoClip(source, 0, 2, transition=transition),
                 VideoClip(source, 2, 4, transition=transition), VideoClip(source, 4, 6))
        for offset in (0.3, 1.7):
            with self.subTest(offset=offset), self.assertRaisesRegex(MediaError, "transición"):
                split_clips(clips, 1, offset, 30)
        changed = split_clips(clips, 1, 1, 30)
        self.assertEqual([span.overlap for span in montage(changed, 30)], [9, 0, 9, 0])
        self.assertEqual(montage(changed, 30)[-1].start, montage(clips, 30)[-1].start)

    def test_transitions_clamp_to_clips_and_split_keeps_outgoing_transition(self):
        source = Media(Path("clip.mp4"), 10, 640, 360, 30, True)
        transition = Transition("fade", 2)
        clips = (VideoClip(source, 0, 2, transition=transition), VideoClip(source, 2, 3))
        first, second = montage(clips, 30)
        self.assertEqual((first.overlap, second.start), (15, 45))
        self.assertEqual(clip_at(clips, 1.65, 30), (1, 1.5))
        split = split_clips(clips, 0, 0.8, 30)
        self.assertIsNone(split[0].transition)
        self.assertEqual(split[1].transition, transition)
    def test_cut_maps_to_source_and_preserves_both_durations(self):
        source = Media(Path("clip.mp4"), 10, 640, 360, 30, True)
        clips = (VideoClip(source, 0, 2), VideoClip(source, 3, 8, 57))
        self.assertEqual(clip_at(clips, 2), (1, 2))
        index, start = clip_at(clips, 3.198)
        updated = split_clips(clips, index, 3.198 - start, 30)
        self.assertEqual(updated, (clips[0], VideoClip(source, 3, 4.2, 57), VideoClip(source, 4.2, 8, 57)))
        self.assertEqual(sum(clip.duration for clip in updated), 7)
        with self.assertRaisesRegex(MediaError, "fotograma"):
            split_clips(clips, index, 0.005, 30)
