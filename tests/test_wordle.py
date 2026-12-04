from pathlib import Path
import tempfile
import unittest

from game.duel import DuelSession
from game.wordle import (
    BLACK,
    DRAW_POINTS,
    FORFEIT_WIN_POINTS,
    GREEN,
    YELLOW,
    calculate_win_points,
    evaluate_guess,
    validate_word,
)
from storage.database import LeaderboardDB
from storage.questions import QuestionBank

BASE_DIR = Path(__file__).resolve().parent.parent


class TestWordleEngine(unittest.TestCase):
    def test_exact_match(self) -> None:
        self.assertEqual(evaluate_guess("stack", "STACK"), [GREEN] * 5)

    def test_duplicate_letters_two_pass(self) -> None:
        # Target STACK has only one S; extra S letters should be BLACK
        self.assertEqual(
            evaluate_guess("SASSY", "STACK"),
            [GREEN, YELLOW, BLACK, BLACK, BLACK],
        )
        # Target ARRAY vs RADAR: A at idx 3 is GREEN, remaining R=2, A=1
        self.assertEqual(
            evaluate_guess("RADAR", "ARRAY"),
            [YELLOW, YELLOW, BLACK, GREEN, YELLOW],
        )

    def test_validate_word(self) -> None:
        self.assertIsNone(validate_word("STACK"))
        self.assertIsNone(validate_word("deadlock"))
        self.assertIsNotNone(validate_word("AB"))
        self.assertIsNotNone(validate_word("TWO WORDS"))
        self.assertIsNotNone(validate_word("SQL3"))

    def test_calculate_win_points(self) -> None:
        fast = calculate_win_points(attempts=1, solve_seconds=6.0, time_limit=120)
        slow = calculate_win_points(attempts=6, solve_seconds=115.0, time_limit=120)
        self.assertGreater(fast["total"], slow["total"])
        self.assertEqual(fast["base"], 100)
        self.assertEqual(fast["attempt_bonus"], 75)


class TestDuelSession(unittest.TestCase):
    def _make_session(self) -> DuelSession:
        return DuelSession(
            guild_id=100,
            channel_id=200,
            challenger_id=1,
            opponent_id=2,
            question={
                "id": 1,
                "matkul": "Struktur Data",
                "answer": "STACK",
                "clue": "Prinsip LIFO.",
                "explanation": "Last In First Out.",
            },
        )

    def test_speed_win_and_validation(self) -> None:
        session = self._make_session()

        bad_len = session.submit_guess(1, "CAT")
        self.assertFalse(bad_len.ok)
        self.assertEqual(session.players[1].attempts_used, 0)

        miss = session.submit_guess(1, "QUEUE")
        self.assertTrue(miss.ok)
        self.assertFalse(miss.solved)
        self.assertFalse(session.finished)

        dup = session.submit_guess(1, "QUEUE")
        self.assertFalse(dup.ok)
        self.assertEqual(session.players[1].attempts_used, 1)

        win = session.submit_guess(2, "STACK")
        self.assertTrue(win.ok)
        self.assertTrue(win.solved)
        self.assertTrue(session.finished)
        self.assertEqual(session.winner_id, 2)
        self.assertEqual(session.finish_reason, "solved")
        self.assertIsNotNone(session.points_breakdown)

        after = session.submit_guess(1, "STACK")
        self.assertFalse(after.ok)

    def test_both_exhausted_ends_in_draw(self) -> None:
        session = self._make_session()
        wrong_words = ["AAAAA", "BBBBB", "DDDDD", "EEEEE", "FFFFF", "GGGGG"]
        for word in wrong_words:
            res = session.submit_guess(1, word)
            self.assertTrue(res.ok)
        self.assertFalse(session.finished)

        for idx, word in enumerate(wrong_words):
            res = session.submit_guess(2, word)
            self.assertTrue(res.ok)
            if idx < len(wrong_words) - 1:
                self.assertFalse(session.finished)
        self.assertTrue(session.finished)
        self.assertIsNone(session.winner_id)
        self.assertEqual(session.finish_reason, "exhausted")

    def test_forfeit(self) -> None:
        session = self._make_session()
        self.assertTrue(session.forfeit(1))
        self.assertTrue(session.finished)
        self.assertEqual(session.winner_id, 2)
        self.assertEqual(session.finish_reason, "forfeit")


class TestStorage(unittest.TestCase):
    def test_starter_questions_json_valid(self) -> None:
        bank = QuestionBank(BASE_DIR / "data" / "questions.json")
        questions = bank.get_questions()
        self.assertGreaterEqual(len(questions), 30)
        seen_ids = set()
        for q in questions:
            self.assertNotIn(q["id"], seen_ids)
            seen_ids.add(q["id"])
            self.assertIsNone(validate_word(q["answer"]))
            self.assertTrue(q["clue"])
            self.assertTrue(q["matkul"])

    def test_question_bank_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            qpath = Path(tmpdir) / "questions.json"
            bank = QuestionBank(qpath)

            created = bank.add_question(
                matkul="Algoritma",
                answer="greedy",
                clue="Strategi memilih opsi lokal terbaik di tiap langkah.",
                guild_id=999,
                added_by=42,
            )
            self.assertEqual(created["answer"], "GREEDY")
            self.assertEqual(len(bank.get_questions(guild_id=999)), 1)
            self.assertEqual(len(bank.get_questions(guild_id=111)), 0)

            # Duplicate answer in same matkul should raise ValueError
            with self.assertRaises(ValueError):
                bank.add_question(
                    matkul="algoritma",
                    answer="GREEDY",
                    clue="Clue lain untuk jawaban yang sama.",
                    guild_id=999,
                )

            # Reload from disk
            reloaded = QuestionBank(qpath)
            self.assertEqual(len(reloaded.get_questions(guild_id=999)), 1)

            deleted = reloaded.delete_question(created["id"], guild_id=999)
            self.assertIsNotNone(deleted)
            self.assertEqual(len(reloaded.get_questions(guild_id=999)), 0)

    def test_leaderboard_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = LeaderboardDB(Path(tmpdir) / "leaderboard.db")

            # Match 1: Player 1 solves fast
            s1 = DuelSession(
                guild_id=10,
                channel_id=20,
                challenger_id=1,
                opponent_id=2,
                question={"id": 1, "matkul": "Basis Data", "answer": "INDEX", "clue": "Clue"},
            )
            s1.submit_guess(1, "INDEX")
            awarded1 = db.record_duel(s1)
            self.assertGreater(awarded1[1], 100)
            self.assertEqual(awarded1[2], 0)

            # Idempotent repeat call must not double-count
            db.record_duel(s1)

            # Match 2: Player 2 wins by forfeit in another matkul
            s2 = DuelSession(
                guild_id=10,
                channel_id=20,
                challenger_id=1,
                opponent_id=2,
                question={"id": 2, "matkul": "Sistem Operasi", "answer": "MUTEX", "clue": "Clue"},
            )
            s2.forfeit(1)
            awarded2 = db.record_duel(s2)
            self.assertEqual(awarded2[2], FORFEIT_WIN_POINTS)

            # Match 3: Draw with guesses
            s3 = DuelSession(
                guild_id=10,
                channel_id=20,
                challenger_id=1,
                opponent_id=2,
                question={"id": 3, "matkul": "Basis Data", "answer": "QUERY", "clue": "Clue"},
            )
            s3.submit_guess(1, "INDEX")
            s3.expire()
            awarded3 = db.record_duel(s3)
            self.assertEqual(awarded3[1], DRAW_POINTS)
            self.assertEqual(awarded3[2], 0)

            lb_all = db.get_leaderboard(guild_id=10)
            self.assertEqual(len(lb_all), 2)
            self.assertEqual(lb_all[0]["user_id"], 1)

            lb_os = db.get_leaderboard(guild_id=10, matkul="Sistem Operasi")
            self.assertEqual(lb_os[0]["user_id"], 2)

            stats_p1 = db.get_player_stats(guild_id=10, user_id=1)
            self.assertIsNotNone(stats_p1)
            assert stats_p1 is not None
            self.assertEqual(stats_p1["rank"], 1)
            self.assertEqual(stats_p1["wins"], 1)
            self.assertEqual(stats_p1["losses"], 1)
            self.assertEqual(stats_p1["draws"], 1)
            self.assertEqual(stats_p1["top_matkul"], "Basis Data")


if __name__ == "__main__":
    unittest.main()
