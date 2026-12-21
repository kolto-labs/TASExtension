import tarfile
import tempfile
import unittest
from pathlib import Path

from kptas.libtas import KEYS, export_movie, import_movie, launch, read_frame, rewind_script
from kptas.score import compile_score, keys
from kptas.supervisor import TelosError


class Movies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.movie = Path(tmp.name) / "movie.ltm"

    def test_score_roundtrip(self):
        score = compile_score("""#!score v1 game=k2 hz=60
@alias confirm = enter
@mark choice
1 $confirm
2 .
@segment slow hz=30
2 m@250,110 lmb rmb wh-1
@segment resume
1 md-3,4 mmb lshift+w
""")
        self.assertEqual(export_movie(score, self.movie), 6)
        with tarfile.open(self.movie) as movie:
            data = movie.extractfile("inputs").read()
            self.assertEqual(data.splitlines(), [
                b"|Kff0d|M0:0:R:.....:0|", b"|M0:0:R:.....:0|", b"|M0:0:R:.....:0|",
                b"|M250:110:A:1.3..:-1|T30:1|", b"|M250:110:A:1.3..:0|T30:1|",
                b"|Kffe1:77|M-3:4:R:.2...:0|",
            ])
            self.assertIn(b"game_name=swkotor2.exe", movie.extractfile("config.ini").read())
            self.assertIn(b"1\\text=choice", movie.extractfile("editor.ini").read())
        score_path = self.movie.with_suffix(".score")
        self.assertEqual(import_movie(self.movie, score_path, "k2"), 6)
        second = self.movie.with_name("new.ltm")
        export_movie(compile_score(score_path), second)
        with tarfile.open(second) as movie:
            self.assertEqual(movie.extractfile("inputs").read(), data)

    def test_every_key(self):
        self.assertEqual(set(KEYS), set(keys.KEYS))
        for name, value in KEYS.items():
            self.assertEqual(read_frame(f"|K{value:x}|", 60), (60, name))

    def test_reject_unsupported_inputs(self):
        for line in ("|C1|", "|Kdead|", "|T60000:1001|", "|M1:2:A:...4.:0|", "|FR|"):
            with self.assertRaises(ValueError):
                read_frame(line, 60)
        with self.assertRaises(TelosError):
            export_movie(compile_score("#!score v1\n1 w\n@sync load.done\n"), self.movie)
        self.assertFalse(self.movie.exists())

    def test_deterministic_no_overwrite(self):
        score = compile_score("#!score v1\n2 f4\n2 .\n1 f5\n")
        export_movie(score, self.movie)
        other = self.movie.with_name("duplicate.ltm")
        export_movie(score, other)
        self.assertEqual(self.movie.read_bytes(), other.read_bytes())
        with self.assertRaises(FileExistsError):
            export_movie(score, self.movie)

    def test_rewind_bounds(self):
        for at, to, slot in [(12, 12, 1), (12, 13, 1), (12, 0, 1), (12, 1, 0), (12, 1, 11)]:
            with self.subTest(at=at, to=to, slot=slot), self.assertRaises(TelosError):
                rewind_script(at, to, slot, self.movie)

    def test_no_success_without_rewind(self):
        from unittest.mock import patch
        with patch("kptas.libtas.subprocess.run") as run:
            run.return_value.returncode = 0
            with self.assertRaisesRegex(TelosError, "rewind unconfirmed"):
                launch("libTAS", Path("/game.exe"), "--read", self.movie, (41, 12, 1))
            self.assertIn("--lua", run.call_args.args[0])
