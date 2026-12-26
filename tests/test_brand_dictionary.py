import unittest

from mi_video_studio.brand_dictionary import Rule, apply_suggestions, read_profiles, suggestions, write_profiles
from mi_video_studio.subtitles import Cue, Word


class BrandDictionaryTests(unittest.TestCase):
    def test_selects_whole_words_and_retains_precise_intervals(self):
        text = "¡Sol! consola, sol; CAFE\u0301. caña cana"
        words = tuple(Word(0.1004 + i, 0.5009 + i, value) for i, value in enumerate(text.split()))
        cue = Cue(0.1004, 5.5009, text, words, group_id=4)
        rules = (Rule("sol", "SolPro"), Rule("Café", "Kafé"), Rule("cana", "Cana"))
        found = suggestions((cue,), rules)
        self.assertEqual([item.heard for item in found], ["Sol", "sol", "CAFE\u0301", "cana"])
        (changed,) = apply_suggestions((cue,), found[1:3])
        self.assertEqual(changed.text, "¡Sol! consola, SolPro; Kafé. caña cana")
        self.assertEqual((changed.start, changed.end, changed.group_id), (cue.start, cue.end, cue.group_id))
        self.assertEqual([(word.start, word.end) for word in changed.words],
                         [(word.start, word.end) for word in words])
        self.assertEqual(changed.words[0], words[0])
        self.assertEqual(changed.words[2].text, "SolPro;")
        self.assertEqual(changed.words[3].text, "Kafé.")
        self.assertIs(apply_suggestions((cue,), ())[0], cue)
        self.assertEqual(suggestions((Cue(0, 1, "Sol", (Word(0, 1, "Otra"),)),), rules), ())

    def test_selected_occurrences_do_not_cascade(self):
        cue = Cue(0, 2, "a b", (Word(0, 1, "a"), Word(1, 2, "b")))
        rules = (Rule("a", "b"), Rule("b", "c"))
        changed = apply_suggestions((cue,), suggestions((cue,), rules))[0]
        self.assertEqual(changed, Cue(0, 2, "b c", (Word(0, 1, "b"), Word(1, 2, "c"))))

    def test_profiles_roundtrip_and_reject_conflicting_or_invalid_rules(self):
        profiles = {"Estudio": (Rule("Café", "Kafé"),), "Cliente": (Rule("sol", "SolPro"),)}
        self.assertEqual(read_profiles(write_profiles(profiles, "Cliente")), (profiles, "Cliente"))
        self.assertEqual(read_profiles(write_profiles(profiles, None)), (profiles, None))
        self.assertEqual(read_profiles(""), ({}, None))
        for raw in ("{}", '{"version":2}', write_profiles(profiles, "Otro"),
                    write_profiles({"Uno": (Rule("Café", "Kafé"), Rule("cafe", "Otro"))}, "Uno")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read_profiles(raw)
        with self.assertRaises(ValueError):
            Rule("dos palabras", "Una")
