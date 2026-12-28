import hashlib
import os
import subprocess
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mi_video_studio.ai_runtime import (alignment_bounds, remove_background, save_transparent, speech_sources,
                                       subtitles_from_audio, verify_ai)
from mi_video_studio import ai_runtime
from mi_video_studio.audio_tracks import AudioClip, AudioPart
from mi_video_studio.library import asset_path, save_asset, thumbnail_path
from mi_video_studio.media import Cancelled, MediaError, Tools, capture
from mi_video_studio.render import Edit, Overlay, export_mp4, extract_edit_voice
from mi_video_studio.speech_long import AlignmentReview, SAMPLE_RATE, align_long
from mi_video_studio.subtitles import Cue, Word


class AlignmentFragmentTests(unittest.TestCase):
    def test_long_alignment_keeps_literal_text_and_consumes_the_overlap_once(self):
        from unittest.mock import Mock

        literal = "  ¡Hola, Chile!\n¿Dónde está Laura?  ¡Hola, Chile!\n¿Dónde está Laura?  "
        phrase = ((0, "Hola"), (0.25, "Chile"), (0.6, "Dónde"), (0.85, "está"), (1.1, "Laura"))
        reference = tuple(Word(origin + offset, origin + offset + 0.2, text)
                          for origin in (5, 21.4) for offset, text in phrase)
        source = Mock()
        source.getnframes.return_value = 30 * SAMPLE_RATE
        source.getframerate.return_value = SAMPLE_RATE
        source.getnchannels.return_value = 1
        source.getsampwidth.return_value = 2
        cancel, model, progress = Event(), object(), []
        reads = []

        def samples(_, a, b):
            reads.append((a, b))
            return a / SAMPLE_RATE, b / SAMPLE_RATE

        def recognize(engine, audio, *_):
            self.assertIs(engine, model)
            origin, end = audio
            detected = tuple(Word(word.start - origin, word.end - origin, word.text)
                             for word in reference if origin <= word.start < word.end <= end)
            return (Cue(detected[0].start, detected[-1].end, "voz", detected),), "es"

        def align(engine, audio, text, reference, language, *_):
            self.assertIs(engine, model)
            self.assertEqual(language, "es")
            start, end = reference[0].start, reference[0].end
            step = (end - start) / len(text.split())
            words = tuple(Word(start + index * step, min(end, start + (index + 1) * step), word)
                          for index, word in enumerate(text.split()))
            return (Cue(start, end, text, words),), ""

        with (patch("mi_video_studio.speech_long._samples", side_effect=samples),
              patch("mi_video_studio.speech_long._recognize", side_effect=recognize),
              patch("mi_video_studio.speech_long._align", side_effect=align)):
            cues, warning = align_long(model, source, literal, None, cancel, progress.append)
            self.assertEqual("".join(cue.text for cue in cues), literal)
            self.assertEqual([word.text for cue in cues for word in cue.words], literal.split())
            self.assertFalse(warning)
            self.assertEqual(len(cues), 2)
            self.assertLess(cues[0].end, cues[1].start)
            self.assertTrue(all(0 <= start < end <= 30 * SAMPLE_RATE and end - start <= 29.5 * SAMPLE_RATE
                                for start, end in reads))
            self.assertEqual(progress, sorted(progress))
            self.assertEqual(progress[-1], 98)
            with self.assertRaisesRegex(AlignmentReview, "ubicaciones posibles"):
                align_long(model, source, "¡Hola, Chile! ¿Dónde está Laura?", None, cancel, lambda _: None)
            with self.assertRaisesRegex(AlignmentReview, "coinciden poco"):
                align_long(model, source, "Texto ajeno al audio.", None, cancel, lambda _: None)
            cancel.set()
            with self.assertRaises(Cancelled):
                align_long(model, source, literal, None, cancel, lambda _: None)

        cancel.clear()
        with (patch("mi_video_studio.speech_long._samples", side_effect=samples),
              patch("mi_video_studio.speech_long._recognize", return_value=((), "es"))):
            with self.assertRaisesRegex(AlignmentReview, "No se encontró voz"):
                align_long(model, source, literal, "es", cancel, lambda _: None)
            reads.clear()
            with self.assertRaises(Cancelled):
                align_long(model, source, literal, "es", cancel, lambda _: cancel.set())
            self.assertEqual(len(reads), 1)

    def test_fragment_of_delayed_voice_has_exact_samples_and_project_times(self):
        tools = Tools.detect()
        if tools is None:
            self.skipTest("Se necesita FFmpeg.")
        cancel = Event()
        with TemporaryDirectory(prefix="mvs-alinear-tramo-") as directory:
            root = Path(directory).resolve()
            video, voice = root / "base.mp4", root / "voz.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=64x36:r=30:d=32",
                     "-c:v", "libx264", video])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=f=660:d=4", voice])
            original = video.read_bytes(), voice.read_bytes()
            base = tools.probe(video)
            edit = Edit(base, 0, base.duration, edge=0,
                        sound=AudioClip(tools.probe(voice), 3, 4, muted=True))
            full = root / "referencia.wav"
            extract_edit_voice(tools, edit, 0, full, cancel)
            with wave.open(str(full), "rb") as reference:
                reference.setpos(16000)
                expected = reference.readframes(472000)
            transcript = "¿Prueba, sí?"

            def align(request, *_):
                self.assertEqual(request["transcript"], transcript)
                with wave.open(request["audio"], "rb") as wav:
                    self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
                    data = wav.readframes(wav.getnframes())
                    self.assertEqual(data, expected)
                    self.assertEqual(data[:63936], bytes(63936))
                    self.assertTrue(any(data[64064:65000]))
                return {"cues": [{"start": 2.25, "end": 3, "text": transcript,
                                  "words": [{"start": 2.25, "end": 2.75, "text": "¿Prueba,"},
                                            {"start": 2.75, "end": 3, "text": "sí?"}]}], "message": ""}

            with (patch("mi_video_studio.ai_runtime.check_model", return_value=root),
                  patch("mi_video_studio.ai_runtime._run", side_effect=align) as worker):
                def run(fragment):
                    return subtitles_from_audio(tools, edit, "es", cancel, lambda _: None,
                                                transcript=transcript, source=0, fragment=fragment)

                cues, warning = run((1, 30.5))
                self.assertEqual(cues, (Cue(3.25, 4, transcript, (Word(3.25, 3.75, "¿Prueba,"),
                                                                 Word(3.75, 4, "sí?"))),))
                self.assertFalse(warning)
                for bounds in ((1, 30.6), (2, 1), (1, 1.05), (31, 33)):
                    with self.subTest(bounds=bounds), self.assertRaises(MediaError):
                        run(bounds)
                self.assertEqual(alignment_bounds(32, 1, 30.6, long_alignment=True), (1, 30.6))
                cancel.set()
                with self.assertRaises(Cancelled):
                    run((1, 30.5))
                worker.assert_called_once()
            self.assertEqual((video.read_bytes(), voice.read_bytes()), original)


class BackgroundCacheTests(unittest.TestCase):
    def test_cache_key_separates_audio_streams_without_deleting_previous_cutouts(self):
        tools = Tools.detect()
        if tools is None:
            self.skipTest("FFmpeg y FFprobe no disponibles")
        with TemporaryDirectory(prefix="mvs-cache-flujos-") as directory:
            root = Path(directory).resolve()
            multi = root / "dos-flujos.mkv"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=30:d=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                     "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                     "-c:a", "pcm_s16le", "-shortest", multi])
            template = root / "transparente.webm"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi",
                     "-i", "color=c=red@0.0:s=160x90:r=30:d=2,format=yuva420p",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "50k", "-deadline", "realtime",
                     "-cpu-used", "8", "-auto-alt-ref", "0", "-c:a", "libopus", "-shortest", template])
            template_info = tools.probe(template)
            self.assertTrue(template_info.alpha and template_info.has_audio)
            first, second = tools.probe(multi), tools.probe(multi, audio_index=1)
            self.assertEqual((first.audio_index, second.audio_index), (0, 1))
            cache = root / "cache"
            calls = []

            def fake_run(record, cancel, progress):
                calls.append(dict(record))
                Path(record["output"]).write_bytes(template.read_bytes())

            cancel = Event()
            with (patch.object(ai_runtime, "check_model", return_value=root / "modelo"),
                  patch.object(ai_runtime, "background_cache", return_value=cache),
                  patch.object(ai_runtime, "_run", side_effect=fake_run)):
                first_cut = remove_background(tools, first, "Rápido", cancel, lambda _: None)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["audio_index"], 0)
                self.assertEqual(first_cut.path.parent, cache)
                self.assertEqual(remove_background(tools, first, "Rápido", cancel, lambda _: None).path, first_cut.path)
                self.assertEqual(len(calls), 1)
                second_cut = remove_background(tools, second, "Rápido", cancel, lambda _: None)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[1]["audio_index"], 1)
                self.assertNotEqual(second_cut.path, first_cut.path)
                self.assertEqual([c["audio_index"] for c in calls], [0, 1])
                self.assertTrue(first_cut.path.is_file() and second_cut.path.is_file())
                self.assertEqual(len(list(cache.glob("*.webm"))), 2)
                self.assertEqual(remove_background(tools, second, "Rápido", cancel, lambda _: None).path, second_cut.path)
                self.assertEqual(len(calls), 2)
                cancel.set()
                with self.assertRaises(Cancelled):
                    remove_background(tools, first, "Rápido", cancel, lambda _: None)
                self.assertEqual(len(calls), 2)


@unittest.skipUnless(os.getenv("MVS_TEST_AI") == "1", "Prueba de IA opcional con MVS_TEST_AI=1")
class LocalAITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.detect()
        if cls.tools is None:
            raise RuntimeError("Se necesita FFmpeg para la prueba de integración de IA.")
        cls.fixtures = Path(os.getenv("MVS_TEST_FIXTURES", ".cache/ai-fixtures"))
        catalog = TemporaryDirectory(prefix="mvs-ai-catalogo-")
        cls.addClassCleanup(catalog.cleanup)
        catalog_patch = patch("mi_video_studio.component_catalog.components_root", return_value=Path(catalog.name))
        catalog_patch.start()
        cls.addClassCleanup(catalog_patch.stop)

    def test_recognize_and_align_spanish(self):
        media = self.tools.probe(self.fixtures / "habla.mp4")
        edit = Edit(media, 0, media.duration, edge=0)
        cancel = Event()
        updates = []
        self.assertIn("CPU INT8", verify_ai(cancel, updates.append))
        cues, _ = subtitles_from_audio(self.tools, edit, None, cancel, updates.append)
        self.assertIn("español", " ".join(cue.text.lower() for cue in cues))
        self.assertGreater(sum(len(cue.words) for cue in cues), 8)
        self.assertEqual(updates[-1], 100)
        transcript = "Hola, hoy probamos los subtítulos automáticos en español.\nEl video se procesa en este computador."
        aligned, warning = subtitles_from_audio(self.tools, edit, "es", cancel, updates.append, transcript=transcript)
        self.assertEqual(aligned[0].text, transcript)
        self.assertGreaterEqual(len(aligned[0].words), 12)
        self.assertFalse(warning)
        mismatch = "Un helicóptero aterrizó sobre el océano."
        other, warning = subtitles_from_audio(self.tools, edit, "es", cancel, updates.append, transcript=mismatch)
        self.assertEqual(other[0].text, mismatch)
        self.assertIn("coincide poco", warning)
        cancel.set()
        with self.assertRaises(Cancelled):
            subtitles_from_audio(self.tools, edit, "es", cancel, updates.append)

    def test_long_alignment_with_repeated_local_voice_in_a_delayed_track(self):
        tools = self.tools
        voice = tools.probe(self.fixtures / "habla.mp4")
        original = voice.path.read_bytes()
        phrase = "Hola, hoy probamos los subtítulos automáticos en español.\nEl video se procesa en este computador."
        transcript = "\n\n".join([phrase] * 3)
        with TemporaryDirectory(prefix="mvs-alinear-voz-larga-") as directory:
            base = Path(directory).resolve() / "base.mp4"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=64x36:r=30:d=44",
                     "-c:v", "libx264", base])
            track = AudioClip(voice, 3, voice.duration,
                              following_clips=(AudioPart(voice, 21, voice.duration), AudioPart(voice, 34, voice.duration)))
            edit = Edit(tools.probe(base), 0, 44, edge=0, sound=track)
            cues, message = subtitles_from_audio(tools, edit, "es", Event(), lambda _: None, transcript=transcript,
                                                source=0, fragment=(2, 43), long_alignment=True)
            self.assertEqual("".join(cue.text for cue in cues), transcript, message)
            starts = [word.start for cue in cues for word in cue.words if word.text == "Hola,"]
            self.assertEqual(len(starts), 3, (message, starts, [(cue.start, cue.end) for cue in cues]))
            for onset, time in zip((3, 21, 34), starts):
                self.assertAlmostEqual(time, onset, delta=0.7, msg=(message, starts))
            self.assertTrue(all(left.end <= right.start for left, right in zip(cues, cues[1:])))
            self.assertGreater(sum(len(cue.words) for cue in cues), 29)
            self.assertTrue(all(2 <= cue.start < cue.end <= 43 for cue in cues))
        self.assertEqual(voice.path.read_bytes(), original)

    def test_background_cache_alpha_and_composition(self):
        tools = self.tools
        source = tools.probe(self.fixtures / "persona.mp4")
        original = hashlib.sha256(source.path.read_bytes()).hexdigest()
        cancel = Event()
        matte = remove_background(tools, source, "Rápido", cancel, lambda _: None)
        self.assertTrue(matte.alpha)
        self.assertTrue(matte.has_audio)
        self.assertEqual(remove_background(tools, source, "Rápido", cancel, lambda _: None).path, matte.path)
        alpha = subprocess.check_output([tools.ffmpeg, "-v", "error", "-c:v", "libvpx-vp9", "-i", matte.path,
                                         "-vf", "alphaextract", "-frames:v", "1", "-f", "rawvideo", "-"])
        self.assertGreater(sum(pixel < 20 for pixel in alpha), len(alpha) * 0.12)
        self.assertGreater(sum(pixel > 220 for pixel in alpha), len(alpha) * 0.12)
        self.assertEqual(hashlib.sha256(source.path.read_bytes()).hexdigest(), original)
        base = tools.probe(self.fixtures / "habla.mp4")
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            destination = folder / "recorte.webm"
            save_transparent(matte, destination, False, cancel, lambda _: None)
            self.assertEqual(destination.read_bytes(), matte.path.read_bytes())
            with patch("mi_video_studio.library.library_root", return_value=folder / "biblioteca"):
                entry = save_asset(matte, "Recorte reutilizable", "Personas", "transparente", cancel, lambda _: None, tools=tools)
                reused = tools.probe(asset_path(entry))
                self.assertTrue(reused.alpha)
                self.assertTrue(reused.has_audio)
                self.assertTrue(thumbnail_path(entry).is_file())
            composite = folder / "compuesto.mp4"
            export_mp4(tools, Edit(base, 0, 2, "16:9", 0, overlay=Overlay(reused, 0, 2, 100, 50, 50)),
                       composite, cancel, lambda _: None)
            self.assertTrue(tools.probe(composite).has_audio)

    def test_persistent_matte_reopens_and_exports_without_cache(self):
        from dataclasses import replace
        from mi_video_studio import ai_runtime
        from mi_video_studio.assistant_plan import Plan, evaluate, persist_prepared_backgrounds
        from mi_video_studio.projects import Project, load_project, save_project

        tools = self.tools
        person = tools.probe(self.fixtures / "persona.mp4")
        base = tools.probe(self.fixtures / "habla.mp4")
        cancel = Event()
        progress = lambda _: None
        with TemporaryDirectory(prefix="mvs-matte-persistente-") as directory:
            root = Path(directory).resolve()
            cache, derived = root / "cache", root / "derivados"
            with (patch.object(ai_runtime, "background_cache", return_value=cache),
                  patch.object(ai_runtime, "derived_media_root", return_value=derived)):
                matte = ai_runtime.persistent_background(tools, person, "Rápido", cancel, progress)
                self.assertEqual(matte.path.parent, derived)
                self.assertTrue(matte.alpha and matte.has_audio)
                cached = next(cache.glob("*.webm"))
                cached_bytes = cached.read_bytes()
                original_probe = Tools.probe

                def bad_dimensions(engine, path, *args):
                    result = original_probe(engine, path, *args)
                    return replace(result, width=result.width + 2) if path == cached else result

                def regenerate(record, _cancel, _progress):
                    Path(record["output"]).write_bytes(cached_bytes)

                with (patch.object(Tools, "probe", bad_dimensions),
                      patch.object(ai_runtime, "_run", side_effect=regenerate) as rerender):
                    self.assertEqual(ai_runtime.remove_background(tools, person, "Rápido", cancel, progress).path, cached)
                    rerender.assert_called_once()

                project = Project((base, person), Edit(base, 0, 2, "16:9", 0))
                plan = Plan(({"accion": "quitar_fondo", "medio": "M2", "calidad": "Rápido"},))
                with patch.object(ai_runtime, "_run", side_effect=AssertionError("Se esperaba reutilizar la caché")):
                    updated, _ = evaluate(project, plan, tools=tools, cancel=cancel, progress=progress)
                    draft, _ = evaluate(project, plan, tools=tools, cancel=cancel, progress=progress, preview=True)
                    self.assertEqual(draft.edit.overlay.media.path, cached)
                    self.assertEqual(persist_prepared_backgrounds(project, draft, tools, cancel, progress), updated)
                self.assertEqual(updated.edit.overlay.media.path, matte.path)
                self.assertEqual(list(derived.iterdir()), [matte.path])
                manual = replace(project, media=(*project.media, matte),
                                 edit=replace(project.edit, overlay=Overlay(matte, 0, 2, 75, 50, 50)))
                manifests = [save_project(root / "manual.mvs", manual),
                             save_project(root / "asistente.mvs", updated)]
                cache.rename(root / "cache-fuera")
                for manifest in manifests:
                    reopened = load_project(manifest, tools, cancel, progress)
                    edited = replace(reopened.edit, overlay=replace(reopened.edit.overlay, scale=65, x=10))
                    output = manifest.with_suffix(".mp4")
                    with patch.object(ai_runtime, "_run", side_effect=AssertionError("Editar la capa no segmenta")):
                        export_mp4(tools, edited, output, cancel, progress)
                    self.assertTrue(tools.probe(output).has_audio)

    def test_subtitle_source_can_isolate_a_delayed_voice_track(self):
        tools = self.tools
        cancel = Event()
        voice = tools.probe(self.fixtures / "habla.mp4")
        with TemporaryDirectory(prefix="mvs-voz-aislada-") as directory:
            root = Path(directory)
            source = root / "silencioso.mp4"
            music = root / "musica.wav"
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                     f"color=black:s=320x180:r=30:d={voice.duration + 3}", "-c:v", "libx264", source])
            capture([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=10", music])
            base = tools.probe(source)
            edit = Edit(base, 0, base.duration, edge=0,
                        sound=AudioClip(tools.probe(music), 0, 10, name="Música"),
                        extra_audio=(AudioClip(voice, 1.5, voice.duration, name="Voz", muted=True),))
            self.assertEqual([source for source, _ in speech_sources(edit)], [0, 1, "mix"])
            isolated = root / "voz.wav"
            mixed = root / "mezcla.wav"
            extract_edit_voice(tools, edit, 1, isolated, cancel)
            extract_edit_voice(tools, edit, "mix", mixed, cancel)
            with wave.open(str(isolated)) as voice_wav, wave.open(str(mixed)) as mix_wav:
                self.assertEqual(voice_wav.readframes(24000), bytes(48000))
                self.assertTrue(any(voice_wav.readframes(16000)))
                self.assertTrue(any(mix_wav.readframes(16000)))
            cues, _ = subtitles_from_audio(tools, edit, "es", cancel, lambda _: None, source=1)
            self.assertIn("español", " ".join(cue.text.lower() for cue in cues))
            self.assertAlmostEqual(cues[0].start, 1.5, delta=0.4)
            transcript = "Hola, hoy probamos los subtítulos automáticos en español.\nEl video se procesa en este computador."
            fragment = (1.5, 1.5 + voice.duration)
            aligned, _ = subtitles_from_audio(tools, edit, "es", cancel, lambda _: None,
                                              transcript=transcript, source=1, fragment=fragment)
            self.assertEqual(aligned[0].text, transcript)
            self.assertAlmostEqual(aligned[0].start, cues[0].start, delta=0.3)
            self.assertGreaterEqual(len(aligned[0].words), 12)
            self.assertTrue(all(fragment[0] <= word.start < word.end <= fragment[1] for word in aligned[0].words))
