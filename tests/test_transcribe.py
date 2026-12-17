import unittest
from unittest.mock import patch
from ktvibes import lyrics, transcribe

def phrase(text, start, step=.5):
    return [[f" {w}", start + i * step, start + (i + 1) * step - .05] for i, w in enumerate(text.split())]

SONG = ["walking down the silver road tonight", "every little star is mine to keep", "carry me across the water"]

class TranscribeTests(unittest.IsolatedAsyncioTestCase):
    def test_published_words_fix_letters_and_mark_speech(self):
        heard = [phrase("walking down the silver toad tonight", 10), phrase("excuse me could you take our photo", 15), phrase("carry me across the water", 20)]
        self.assertGreater(transcribe.coverage(heard, SONG), .55)
        fixed = ["".join(w[0] for w in p).strip() for p in transcribe.correct(heard, SONG)]
        self.assertEqual(fixed, ["walking down the silver road tonight", "🎬 excuse me could you take our photo", "carry me across the water"])
        self.assertLess(transcribe.coverage([phrase("something else entirely about trains", 3)], SONG), .2)

    def test_lrc_round_trip(self):
        raw = transcribe.write([phrase("one two three", 59.9), phrase("four five", 70)], exact={1})
        lines = [l for l in lyrics.parse_lrc(raw) if l["text"]]
        self.assertEqual([(l["text"], l["t"]) for l in lines], [("one two three", 59.9), ("four five", 70)])
        self.assertTrue(lines[1]["exact"])
        self.assertEqual(sum(not l["text"] for l in lyrics.parse_lrc(raw)), 2)  # a rest clears the screen

    async def test_a_cover_in_another_script_is_found(self):
        record = {"artistName": "Cover", "trackName": "은하수", "duration": 200, "syncedLyrics": "\n".join(f"[00:{10 + i}.00]{l}" for i, l in enumerate(SONG))}
        async def search(query, duration):
            return {"Silver Road": [{"artistName": "X", "trackName": "Silver Road (은하수)", "syncedLyrics": "[00:01.00]unrelated words here"}], "은하수": [record]}.get(query, [])
        with patch.object(lyrics, "search", search):
            score, found = await transcribe.published("Band", "Silver Road MV [English subs] HD", 260, [phrase(l, i * 5) for i, l in enumerate(SONG)])
        self.assertEqual((score, found), (1, record))

    def test_clean_title(self):
        for title, clean in (("I choose to love you MV [English subs + Romanization + Hangul] HD", "I choose to love you"), ("Que Lloro (Video)", "Que Lloro"),
                             ("Alive", "Alive"), ("Olive (Remix)", "Olive (Remix)"), ("Video Games", "Video Games")):
            self.assertEqual(lyrics.clean_title(title), clean)
