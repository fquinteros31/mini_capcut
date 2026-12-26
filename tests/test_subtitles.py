import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mi_video_studio.media import MediaError

from mi_video_studio.subtitles import (CaptionStyle, Cue, Word, caption_intervals, caption_readability, format_time,
                                      import_cues, join_cues, parse_time, revise_cue, save_cues, split_cue)


class SubtitleTests(unittest.TestCase):
    def test_caption_writing_keeps_group_time_and_literal_text(self):
        from dataclasses import replace

        cue = Cue(0.2, 1.4, "AB C{D}", (Word(0.2, 0.5, "AB"), Word(0.6, 1.4, "C{D}")))
        base = CaptionStyle.from_base("Resaltado")
        style = replace(base, type_on_ms=1000, text_opacity=80, background_opacity=40)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "escritura.ass"
            save_cues(ass, (cue,), 400, 200, style)
            first, pause, second = [line for line in ass.read_text(encoding="utf-8").splitlines()
                                    if line.startswith("Dialogue:")]
            self.assertIn(r"\t(199,200,\1a&H33&\2a&H33&\3a&H33&\4a&H99&)}B", first)
            self.assertIn("AB ", pause)
            self.assertIn(r"\t(199,200,", second)
            self.assertIn(r"}\{", second)
            self.assertIn(r"}\}", second)

            save_cues(ass, (Cue(0, 0.2, "Ae\u0301"),), 400, 200, style, overwrite=True)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"\t(149,150,", data)
            self.assertIn("}e\u0301{", data)
            save_cues(ass, (Cue(0, 0.04, "AB"),), 400, 200, style, overwrite=True)
            self.assertNotIn(r"\alpha&HFF&", ass.read_text(encoding="utf-8"))

            original, animated = root / "original.srt", root / "escritura.srt"
            save_cues(original, (cue,), 400, 200, base)
            save_cues(animated, (cue,), 400, 200, style)
            self.assertEqual(original.read_bytes(), animated.read_bytes())
        for value in (False, -1, 5001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replace(style, type_on_ms=value)

    def test_caption_slide_keeps_the_group_clock_between_words(self):
        from dataclasses import replace

        cue = Cue(0.2, 1.8, "Hola mundo", (Word(0.2, 0.6, "Hola"), Word(0.7, 1.8, "mundo")))
        base = CaptionStyle.from_base("Resaltado")
        style = replace(base, slide_in_ms=800, slide_offset=-20, alignment="right", horizontal_position=75,
                        zoom_in_ms=640, fade_in_ms=120)
        self.assertEqual(tuple(caption_intervals((cue,), style)), tuple(caption_intervals((cue,), base)))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "desplazamiento.ass"
            save_cues(ass, (cue,), 400, 200, style, caption_height=25)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"\move(300,110.0000,300,130.0000,0,400)", data)
            self.assertIn(r"\move(300,130.0000,300,135.0000,0,100)", data)
            self.assertIn(r"\move(300,135.0000,300,150.0000,0,300)", data)
            self.assertIn(r"\fade(", data)
            self.assertIn(r"\t(", data)
            save_cues(ass, (Cue(0, 0.16, "breve"),), 400, 200, replace(style, slide_offset=20),
                      caption_height=25, overwrite=True)
            self.assertIn(r"\move(300,190.0000,300,150.0000,0,110)", ass.read_text(encoding="utf-8"))
            save_cues(ass, (Cue(0, 0.04, "muy breve"),), 400, 200, style, overwrite=True)
            self.assertNotIn(r"\move(", ass.read_text(encoding="utf-8"))
            old, new = root / "original.srt", root / "desplazamiento.srt"
            save_cues(old, (cue,), 400, 200, base)
            save_cues(new, (cue,), 400, 200, style)
            self.assertEqual(old.read_bytes(), new.read_bytes())
        for values in ({"slide_in_ms": False}, {"slide_in_ms": 5001}, {"slide_offset": -31}, {"slide_offset": 31}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(style, **values)

    def test_caption_bounce_keeps_scale_between_words_and_after_zoom(self):
        from dataclasses import replace

        cue = Cue(0.2, 1.8, "Hola mundo", (Word(0.2, 0.55, "Hola"), Word(0.6, 1.8, "mundo")))
        base = CaptionStyle.from_base("Resaltado")
        style = replace(base, zoom_in_ms=200, zoom_start=60, bounce_in_ms=600, bounce_peak=120)
        self.assertEqual(tuple(caption_intervals((cue,), style)), tuple(caption_intervals((cue,), base)))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "rebote.ass"
            save_cues(ass, (cue,), 320, 180, style)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"\t(0,200,\fscx100.0000\fscy100.0000)\t(200,350,\fscx114.2857\fscy114.2857)", data)
            self.assertIn(r"{\fscx114.2857\fscy114.2857\t(0,50,\fscx119.0476\fscy119.0476)}", data)
            self.assertIn(r"\t(0,10,\fscx120.0000\fscy120.0000)\t(10,220,\fscx95.0000\fscy95.0000)", data)
            self.assertIn(r"\t(220,400,\fscx100.0000\fscy100.0000)", data)
            save_cues(ass, (Cue(0, 0.16, "breve"),), 320, 180, replace(style, zoom_in_ms=0), overwrite=True)
            self.assertIn(r"\t(77,110,\fscx100.0000\fscy100.0000)", ass.read_text(encoding="utf-8"))
            save_cues(ass, (Cue(0, 0.04, "muy breve"),), 320, 180, style, overwrite=True)
            self.assertNotIn(r"\t(", ass.read_text(encoding="utf-8"))
            old, new = root / "original.srt", root / "rebote.srt"
            save_cues(old, (cue,), 320, 180, base)
            save_cues(new, (cue,), 320, 180, style)
            self.assertEqual(old.read_bytes(), new.read_bytes())
        for values in ({"bounce_in_ms": False}, {"bounce_in_ms": 5001}, {"bounce_peak": 99}, {"bounce_peak": 141}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(style, **values)

    def test_caption_zoom_continues_between_words_and_preserves_srt(self):
        from dataclasses import replace

        cue = Cue(0.2, 1.8, "Hola de nuevo", (Word(0.2, 0.5, "Hola"), Word(0.6, 0.8, "de"),
                                              Word(0.8, 1.8, "nuevo")))
        base = CaptionStyle.from_base("Resaltado")
        style = replace(base, zoom_in_ms=800, zoom_start=60, fade_in_ms=120)
        self.assertEqual(tuple(caption_intervals((cue,), style)), tuple(caption_intervals((cue,), base)))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "zoom.ass"
            save_cues(ass, (cue,), 320, 180, style)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"{\fscx60.0000\fscy60.0000\t(0,300,\fscx75.0000\fscy75.0000)}", data)
            self.assertIn(r"{\fscx75.0000\fscy75.0000\t(0,100,\fscx80.0000\fscy80.0000)}", data)
            self.assertIn(r"{\fscx90.0000\fscy90.0000\t(0,200,\fscx100.0000\fscy100.0000)}", data)
            progressive = replace(style, progressive_highlight=True)
            save_cues(ass, (cue,), 320, 180, progressive, overwrite=True)
            data = ass.read_text(encoding="utf-8")
            self.assertEqual(data.count(r"\t("), 1)
            self.assertIn(r"\t(0,800,\fscx100.0000\fscy100.0000)", data)
            self.assertIn(r"\kt40\kf20", data)
            self.assertIn(r"\fade(", data)
            save_cues(ass, (Cue(0, 0.16, "breve"),), 320, 180, style, overwrite=True)
            self.assertIn(r"\t(0,110,\fscx100.0000\fscy100.0000)", ass.read_text(encoding="utf-8"))
            save_cues(ass, (Cue(0, 0.04, "muy breve"),), 320, 180, style, overwrite=True)
            self.assertNotIn(r"\t(", ass.read_text(encoding="utf-8"))
            old, new = root / "original.srt", root / "zoom.srt"
            save_cues(old, (cue,), 320, 180, base)
            save_cues(new, (cue,), 320, 180, style)
            self.assertEqual(old.read_bytes(), new.read_bytes())
        for values in ({"zoom_in_ms": True}, {"zoom_in_ms": 5001}, {"zoom_start": 49}, {"zoom_start": 101}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(style, **values)

    def test_progressive_highlight_uses_absolute_word_offsets_and_preserves_literal_text(self):
        from dataclasses import replace

        cue = Cue(0.1, 2, "Árbol tierra fruto", (Word(0.1, 0.3, "Árbol"), Word(0.6, 0.9, "tierra"),
                                               Word(1.15, 1.6, "fruto", "#FF0000")))
        style = replace(CaptionStyle.from_base("Resaltado"), progressive_highlight=True, words_per_group=2,
                        fade_in_ms=80, letter_case="upper")
        self.assertEqual(tuple(caption_intervals((cue,), style)), ((0.1, 0.9), (1.15, 1.6)))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "progresivo.ass"
            save_cues(ass, (cue, Cue(2, 3, "Sin marcas")), 320, 180, style)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"{\kt0\kf20\1c&H87B4FF&\2c&HFFFFFF&}ÁRBOL", data)
            self.assertIn(r"{\kt50\kf30\1c&H87B4FF&\2c&HFFFFFF&}TIERRA", data)
            self.assertIn(r"{\kt0\kf45\1c&H0000FF&\2c&H0000FF&}FRUTO", data)
            self.assertNotIn(r"\kf", next(line for line in data.splitlines() if line.endswith("SIN MARCAS")))
            old, new = root / "original.srt", root / "progresivo.srt"
            save_cues(old, (cue,), 320, 180, "Resaltado")
            save_cues(new, (cue,), 320, 180, style)
            self.assertEqual(new.read_bytes(), old.read_bytes())
        with self.assertRaises(ValueError):
            replace(style, base="Clásico")
        with self.assertRaises(ValueError):
            replace(style, progressive_highlight=1)

    def test_caption_fade_keeps_its_phase_across_highlight_events_and_respects_short_groups(self):
        from dataclasses import replace

        cue = Cue(0.5, 1.5, "Una prueba", (Word(0.5, 0.75, "Una"), Word(0.8, 1.5, "prueba")))
        style = replace(CaptionStyle.from_base("Resaltado"), fade_in_ms=400, fade_out_ms=300)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "animado.ass"
            save_cues(ass, (cue,), 320, 180, style)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"{\fade(255,96,96,0,250,250,250)}", data)
            self.assertIn(r"{\fade(96,64,64,0,50,50,50)}", data)
            self.assertIn(r"{\fade(64,0,255,0,100,400,700)}", data)
            self.assertEqual(tuple(caption_intervals((cue,), style, visible_only=True))[0], (0.501, 0.75))
            short = Cue(0, 0.16, "corto")
            save_cues(ass, (short,), 320, 180, replace(style, fade_in_ms=500, fade_out_ms=500), overwrite=True)
            self.assertIn(r"{\fade(255,0,255,0,55,105,160)}corto", ass.read_text(encoding="utf-8"))
            save_cues(ass, (Cue(0, 0.04, "breve"),), 320, 180, style, overwrite=True)
            self.assertNotIn(r"\fade(", ass.read_text(encoding="utf-8"))
            old, new = root / "original.srt", root / "nuevo.srt"
            save_cues(old, (cue,), 320, 180, "Resaltado")
            save_cues(new, (cue,), 320, 180, style)
            self.assertEqual(new.read_bytes(), old.read_bytes())
        for values in ({"fade_in_ms": True}, {"fade_out_ms": -1}, {"fade_in_ms": 5001}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(style, **values)

    def test_caption_pages_use_word_times_or_proportional_times_without_changing_srt(self):
        from dataclasses import replace

        text = "Árbol uno\ndos tres cuatro cinco"
        starts = (0.1, 0.4, 1.2, 1.5, 2.6, 3.1)
        words = tuple(Word(t, t + 0.2, label, "#12AB34" if i == 4 else None)
                      for i, (t, label) in enumerate(zip(starts, text.split())))
        timed = Cue(0, 4, text, words)
        plain = Cue(0, 4, text)
        style = replace(CaptionStyle.from_base("Clásico"), max_lines=1, words_per_line=2,
                        words_per_group=3, letter_case="upper")
        self.assertEqual(tuple(caption_intervals((timed,), style)), ((0, 1.2), (1.2, 2.6), (2.6, 4)))
        self.assertEqual(tuple(caption_intervals((plain,), style)), ((0, 1.33), (1.33, 2.67), (2.67, 4)))
        self.assertFalse(caption_readability(timed, style, 4))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ass = root / "paginas.ass"
            save_cues(ass, (timed,), 320, 180, style)
            data = ass.read_text(encoding="utf-8")
            self.assertIn(r"{\q2}ÁRBOL UNO", data)
            self.assertIn(r"{\q2}{\c&H34AB12&}CUATRO{\c&HFFFFFF&} CINCO", data)
            two_lines = replace(style, max_lines=2, words_per_group=0)
            self.assertEqual(tuple(caption_intervals((timed,), two_lines)), ((0, 2.6), (2.6, 4)))
            save_cues(ass, (timed,), 500, 900, two_lines, overwrite=True)
            self.assertIn(r"{\q2}ÁRBOL UNO\NDOS TRES", ass.read_text(encoding="utf-8"))
            highlight = replace(style, base="Resaltado", max_lines=2, words_per_group=2, letter_case="lower")
            save_cues(ass, (timed,), 320, 180, highlight, overwrite=True)
            self.assertIn(r"{\c&H34AB12&}cuatro{\c&HFFFFFF&}", ass.read_text(encoding="utf-8"))
            old, new = root / "original.srt", root / "nuevo.srt"
            save_cues(old, (timed,), 320, 180, "Clásico")
            save_cues(new, (timed,), 320, 180, style)
            self.assertEqual(new.read_bytes(), old.read_bytes())
        self.assertEqual(timed.text, text)
        self.assertEqual(timed.words, words)
        with self.assertRaises(ValueError):
            Word(0, 1, "palabra", "rojo")

    def test_blank_transcript_lines_do_not_break_srt_or_vtt_blocks(self):
        cue = Cue(0.25, 2, "\n¡Hola!\n \nSegunda línea.\n\n")
        next_cue = Cue(2.5, 3, "Hasta luego.")
        with TemporaryDirectory() as directory:
            for suffix in ("srt", "vtt"):
                with self.subTest(suffix=suffix):
                    output = Path(directory) / f"alineado.{suffix}"
                    save_cues(output, (cue, next_cue), 320, 180, "Clásico")
                    self.assertEqual(import_cues(output), (Cue(0.25, 2, "¡Hola!\nSegunda línea."), next_cue))
        self.assertEqual(cue.text, "\n¡Hola!\n \nSegunda línea.\n\n")

    def test_subtitle_write_failure_keeps_existing_destination(self):
        cue = Cue(0.1, 1, "¡Hola, Ñuñoa!")
        write_text = Path.write_text
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for suffix in (".srt", ".vtt", ".ass"):
                with self.subTest(suffix=suffix):
                    target = root / f"salida{suffix}"
                    before = b"exportacion anterior"
                    target.write_bytes(before)

                    def fail_after_partial_write(path, *_args, **_kwargs):
                        write_text(path, "resultado incompleto", encoding="utf-8")
                        raise OSError("Escritura interrumpida")

                    with (patch.object(Path, "write_text", fail_after_partial_write),
                          self.assertRaisesRegex(OSError, "Escritura interrumpida")):
                        save_cues(target, (cue,), 320, 180, "Clásico", overwrite=True)
                    self.assertEqual(target.read_bytes(), before)
                    self.assertEqual(set(root.iterdir()), {target})
                    target.unlink()

    def test_subtitle_publication_checks_before_replacing(self):
        cue = Cue(0.12, 1.75, "Ñuñoa, 2 < 3 & 5 > 4.\nSegunda línea.")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "salida.srt"
            target.write_bytes(b"anterior")
            with self.assertRaises(FileExistsError):
                save_cues(target, (cue,), 320, 180, "Clásico")

            with (patch("mi_video_studio.subtitles.publish_output", side_effect=OSError("No se puede publicar")),
                  self.assertRaisesRegex(OSError, "No se puede publicar")):
                save_cues(target, (cue,), 320, 180, "Clásico", overwrite=True)
            self.assertEqual(target.read_bytes(), b"anterior")
            self.assertEqual(set(root.iterdir()), {target})

            write_text = Path.write_text

            def truncate(path, data, **options):
                return write_text(path, data[:10], **options)

            with (patch.object(Path, "write_text", truncate),
                  self.assertRaisesRegex(MediaError, "verificar")):
                save_cues(target, (cue,), 320, 180, "Clásico", overwrite=True)
            self.assertEqual(target.read_bytes(), b"anterior")
            self.assertEqual(set(root.iterdir()), {target})

            save_cues(target, (cue,), 320, 180, "Clásico", overwrite=True)
            self.assertEqual(import_cues(target), (cue,))
            vtt = root / "salida.vtt"
            save_cues(vtt, (cue,), 320, 180, "Clásico")
            self.assertEqual(import_cues(vtt), (cue,))
            self.assertIn("&lt;", vtt.read_text(encoding="utf-8"))

    def test_subtitle_export_protects_sources_and_rejects_empty_output(self):
        cue = Cue(0.001, 0.002, "Breve")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "entrada.srt"
            source.write_bytes(b"original")
            alias = root / "alias.srt"
            os.link(source, alias)
            for destination in (source, alias):
                with self.subTest(destination=destination), self.assertRaisesRegex(MediaError, "originales"):
                    save_cues(destination, (cue,), 320, 180, "Clásico", sources=(source,), overwrite=True)
            if os.name == "nt":
                with self.assertRaisesRegex(MediaError, "originales"):
                    save_cues(root / "ENTRADA.SRT", (cue,), 320, 180, "Clásico", sources=(source,), overwrite=True)
            self.assertEqual(source.read_bytes(), b"original")
            self.assertEqual(alias.read_bytes(), b"original")
            with self.assertRaisesRegex(ValueError, "No hay subtítulos"):
                save_cues(root / "vacio.vtt", (), 320, 180, "Clásico")
            with self.assertRaisesRegex(ValueError, "sin duración"):
                save_cues(root / "breve.ass", (cue,), 320, 180, "Clásico")
            self.assertEqual(set(root.iterdir()), {source, alias})

    def test_revise_cue_keeps_precision_and_word_order(self):
        original = Cue(0.1004, 2.8006, "si si mañana", (
            Word(0.1004, 0.3, "si"), Word(0.3, 0.7, "si"), Word(1, 2.8006, "mañana"),
        ), group_id=4)
        self.assertIs(revise_cue(original, original.start, original.end, original.text)[0], original)
        text = "Sí,  sí\n¡Mañana!"
        revised, reason = revise_cue(original, original.start, original.end, text)
        self.assertFalse(reason)
        self.assertEqual((revised.text, revised.group_id), (text, 4))
        self.assertEqual(revised.words, (Word(0.1004, 0.3, "Sí,"), Word(0.3, 0.7, "sí"),
                                         Word(1, 2.8006, "¡Mañana!")))
        extended, reason = revise_cue(revised, 0, 3, text)
        self.assertFalse(reason)
        self.assertEqual(extended.words, revised.words)
        moved, reason = revise_cue(revised, revised.start + 1, revised.end + 1, text)
        self.assertFalse(reason)
        for before, after in zip(revised.words, moved.words):
            self.assertAlmostEqual(after.start, before.start + 1)
            self.assertAlmostEqual(after.end, before.end + 1)
        for start, end, proposed in ((0, 3, "si mañana si"), (0, 3, "si si hasta mañana"),
                                     (0.2, 3, text), (0, 3, "")):
            with self.subTest(text=proposed, start=start):
                draft, reason = revise_cue(original, start, end, proposed)
                self.assertTrue(reason)
                self.assertFalse(draft and draft.words)
        unmatched = Cue(0, 2, "hola mundo", (Word(0.2, 1, "hola"),))
        draft, reason = revise_cue(unmatched, 0, 2, "Hola mundo")
        self.assertTrue(reason)
        self.assertFalse(draft.words)

    def test_custom_caption_style_ass_and_validation(self):
        from dataclasses import replace
        style = CaptionStyle("Promo", "Resaltado", "Verdana", 8, "#123456", 3, 0, "#ABCDEF", "#778899")
        cue = Cue(0, 1, "Hola mundo", (Word(0, 0.5, "Hola"), Word(0.5, 1, "mundo")))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "prueba.ass"
            save_cues(path, (cue,), 500, 900, style)
            data = path.read_text(encoding="utf-8")
            self.assertIn("Style: Captions,Verdana,40,&H00563412,&H00FFFFFF,&H00998877", data)
            self.assertIn(r"{\c&HEFCDAB&}Hola{\c&H563412&} mundo", data)
            self.assertEqual(caption_readability(cue, style, 1), caption_readability(cue, "Resaltado", 1))
            advanced = replace(style, background_color="#0000FF", background_opacity=50, text_opacity=60,
                               alignment="right", horizontal_position=75, character_spacing=20)
            save_cues(path, (cue,), 500, 900, advanced, caption_height=25, overwrite=True)
            data = path.read_text(encoding="utf-8")
            self.assertIn("Style: Captions,Verdana,40,&H66563412,&H66FFFFFF,&H66998877,&H80FF0000", data)
            self.assertIn(",100,100,8,0,4,3,6,3,31,125,225,1", data)
            old_srt = Path(directory) / "original.srt"
            new_srt = Path(directory) / "nuevo.srt"
            save_cues(old_srt, (cue,), 500, 900, style)
            save_cues(new_srt, (cue,), 500, 900, advanced)
            self.assertEqual(old_srt.read_bytes(), new_srt.read_bytes())
        for invalid in (dict(font="Arial,\n"), dict(border="black"), dict(size=float("nan")),
                        dict(shadow=True), dict(color="#0"), dict(name="clásico"), dict(background_color="red"),
                        dict(text_opacity=True), dict(background_opacity=-1), dict(alignment="top"),
                        dict(horizontal_position=101), dict(character_spacing=31)):
            with self.assertRaises(ValueError):
                replace(style, **invalid)

    def test_caption_readability_checks_visible_time_and_lines(self):
        self.assertEqual(caption_readability(Cue(0, 2, "Mañana seguimos."), "Clásico", 5), ())
        cue = Cue(1, 3, "Una frase de prueba que ocupa una línea muy larga.\nOtra línea.\nUna más.")
        notes = caption_readability(cue, "Clásico", 2)
        self.assertEqual(len(notes), 4)
        self.assertIn("caracteres por segundo", notes[0])
        self.assertIn("Línea escrita larga", notes[1])
        self.assertIn("Muchas líneas", notes[2])
        self.assertIn("Termina fuera", notes[3])
        self.assertEqual(caption_readability(Cue(2, 3, "Fuera"), "Clásico", 2), ("Empieza fuera del video.",))
        self.assertFalse(caption_readability(Cue(0, 1.667, "Hola"), "Clásico", 50 / 30))

    def test_caption_readability_uses_the_actual_per_word_display(self):
        cue = Cue(0, 2, "Foto panorámica", (Word(0.2, 0.8, "Foto"), Word(1, 1.22, "panorámica")))
        self.assertFalse(caption_readability(cue, "Clásico", 3))
        self.assertIn("45,5 caracteres por segundo", caption_readability(cue, "Por palabra", 3)[0])

    def test_split_uses_next_word_time_and_join_recovers_the_phrase(self):
        cue = Cue(0.1, 3, "Hola mundo. Aquí estamos.", (
            Word(0.3, 0.8, "Hola"), Word(0.9, 1.1, "mundo."),
            Word(1.5, 1.7, "Aquí"), Word(2, 2.35, "estamos."),
        ))
        left, right = split_cue(cue, 2)
        self.assertEqual(left, Cue(0.1, 1.5, "Hola mundo.", cue.words[:2]))
        self.assertEqual(right, Cue(1.5, 3, "Aquí estamos.", cue.words[2:]))
        self.assertEqual(join_cues(left, right), cue)

    def test_split_estimates_untimed_text_and_join_handles_overlapping_word_times(self):
        self.assertEqual(split_cue(Cue(0, 3, "A B C"), 1), (Cue(0, 1, "A"), Cue(1, 3, "B C")))
        first = Cue(0, 2, "Primero", (Word(0.5, 1.5, "Primero"),))
        second = Cue(1, 3, "Segundo", (Word(1.1, 1.6, "Segundo"),))
        self.assertEqual(join_cues(second, first), Cue(0, 3, "Primero Segundo"))
        with self.assertRaises(ValueError):
            split_cue(Cue(0, 0.001, "A B"), 1)

    def test_spanish_text_round_trips(self):
        cues = (Cue(0.12, 1.75, "¡Hola, Ñuñoa!\nOferta de hoy."), Cue(2, 2.8, "Última unidad"))
        with TemporaryDirectory() as directory:
            for extension in ("srt", "vtt", "ass"):
                with self.subTest(extension=extension):
                    file = Path(directory) / f"subtítulos.{extension}"
                    save_cues(file, cues, 720, 1280, "Clásico")
                    self.assertEqual(import_cues(file), cues)

    def test_vtt_cue_settings_and_tags(self):
        with TemporaryDirectory() as directory:
            file = Path(directory) / "entrada.vtt"
            file.write_text("WEBVTT\n\nsegmento\n00:00.250 --> 00:01.950 align:center\n<i>Pan &amp; té</i>\n",
                            encoding="utf-8-sig")
            self.assertEqual(import_cues(file), (Cue(0.25, 1.95, "Pan & té"),))

    def test_word_style_uses_provided_times(self):
        cue = Cue(0.2, 1.2, "Pan fresco", (Word(0.2, 0.55, "Pan"), Word(0.63, 1.2, "fresco")))
        with TemporaryDirectory() as directory:
            file = Path(directory) / "palabras.ass"
            save_cues(file, (cue,), 480, 854, "Por palabra")
            self.assertEqual(import_cues(file), (Cue(0.2, 0.55, "Pan"), Cue(0.63, 1.2, "fresco")))

    def test_highlight_follows_active_word_in_same_phrase(self):
        cue = Cue(0.2, 1.2, "Pan fresco", (Word(0.2, 0.55, "Pan"), Word(0.63, 1.2, "fresco")))
        with TemporaryDirectory() as directory:
            file = Path(directory) / "resaltado.ass"
            save_cues(file, (cue,), 480, 854, "Resaltado")
            data = file.read_text(encoding="utf-8")
            self.assertIn(r"{\c&H87B4FF&}Pan{\c&HFFFFFF&} fresco", data)
            self.assertIn(r"Pan {\c&H87B4FF&}fresco{\c&HFFFFFF&}", data)
            self.assertEqual(import_cues(file), (Cue(0.2, 0.55, "Pan fresco"), Cue(0.55, 0.63, "Pan fresco"),
                                                    Cue(0.63, 1.2, "Pan fresco")))

    def test_times_are_validated(self):
        self.assertEqual(format_time(parse_time("1:05:01,007")), "01:05:01.007")
        with self.assertRaises(ValueError):
            parse_time("99:99")
        with self.assertRaises(ValueError):
            Cue(1, 0.5, "Mal")
