from pathlib import Path
import tempfile
import unittest

from game.duel import DuelSession, PlayerProgress
from game.wordle import (
    BLACK,
    DRAW_POINTS,
    FORFEIT_WIN_POINTS,
    GREEN,
    HINT_MIN_GUESSES,
    HINT_PENALTY,
    SERIES_BONUS_BO3,
    YELLOW,
    calculate_win_points,
    evaluate_guess,
    pick_hint_position,
    validate_word,
)
from storage.database import LeaderboardDB
from storage.questions import QuestionBank

BASE_DIR = Path(__file__).resolve().parent.parent


class TestWordleEngine(unittest.TestCase):
    def test_exact_match(self) -> None:
        self.assertEqual(evaluate_guess("stack", "STACK"), [GREEN] * 5)

    def test_duplicate_letters_two_pass(self) -> None:
        self.assertEqual(
            evaluate_guess("SASSY", "STACK"),
            [GREEN, YELLOW, BLACK, BLACK, BLACK],
        )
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

    def test_calculate_win_points_with_hint_and_series_bonus(self) -> None:
        clean = calculate_win_points(attempts=2, solve_seconds=10.0, time_limit=120)
        with_hint = calculate_win_points(
            attempts=2,
            solve_seconds=10.0,
            time_limit=120,
            hints_used=1,
        )
        self.assertEqual(with_hint["hint_penalty"], HINT_PENALTY)
        self.assertEqual(with_hint["total"], clean["total"] - HINT_PENALTY)

        with_series = calculate_win_points(
            attempts=2,
            solve_seconds=10.0,
            time_limit=120,
            series_bonus=SERIES_BONUS_BO3,
        )
        self.assertEqual(with_series["total"], clean["total"] + SERIES_BONUS_BO3)

    def test_pick_hint_skips_green_positions(self) -> None:
        # Guesses already found index 0 (S) and index 4 (K) as GREEN
        guesses = [("SMOGK", evaluate_guess("SMOGK", "STACK"))]
        picked = pick_hint_position("STACK", guesses)
        self.assertIsNotNone(picked)
        assert picked is not None
        idx, char = picked
        self.assertIn(idx, {1, 2, 3})
        self.assertEqual(char, "STACK"[idx])

    def test_share_grid_is_spoiler_free_and_private_board_shows_hint(self) -> None:
        progress = PlayerProgress(user_id=7)
        for word in ("AAAAA", "BBBBB", "DDDDD"):
            progress.guesses.append((word, evaluate_guess(word, "STACK")))
        hint = progress.request_hint("STACK")
        self.assertTrue(hint.ok)

        share_grid = progress.render_share_grid()
        self.assertNotIn("A", share_grid)
        self.assertNotIn("STACK", share_grid)

        private_board = progress.render_private_board(word_length=5)
        self.assertIn("Hint terbuka", private_board)


class TestDuelSession(unittest.TestCase):
    def _make_session(self, total_rounds: int = 1) -> DuelSession:
        return DuelSession(
            guild_id=100,
            channel_id=200,
            challenger_id=1,
            opponent_id=2,
            total_rounds=total_rounds,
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
        self.assertTrue(win.round_finished)
        self.assertTrue(win.match_finished)
        self.assertTrue(session.finished)
        self.assertEqual(session.winner_id, 2)
        self.assertEqual(session.finish_reason, "solved")
        self.assertIsNotNone(session.points_breakdown)

        after = session.submit_guess(1, "STACK")
        self.assertFalse(after.ok)

    def test_hint_unlocks_after_three_guesses_and_penalizes_score(self) -> None:
        session = self._make_session()

        # Too early before 3 guesses
        early = session.request_hint(1)
        self.assertFalse(early.ok)

        for guess in ("AAAAA", "BBBBB", "DDDDD"):
            self.assertTrue(session.submit_guess(1, guess).ok)
        self.assertEqual(session.players[1].attempts_used, HINT_MIN_GUESSES)

        hint = session.request_hint(1)
        self.assertTrue(hint.ok)
        self.assertIsNotNone(hint.position)
        self.assertEqual(session.players[1].hints_used, 1)

        # Second hint in same round is denied
        second = session.request_hint(1)
        self.assertFalse(second.ok)

        win = session.submit_guess(1, "STACK")
        self.assertTrue(win.solved)
        self.assertIsNotNone(session.points_breakdown)
        assert session.points_breakdown is not None
        self.assertEqual(session.points_breakdown["hint_penalty"], HINT_PENALTY)

    def test_best_of_three_series_flow(self) -> None:
        session = self._make_session(total_rounds=3)
        self.assertTrue(session.is_series)
        self.assertEqual(session.wins_needed, 2)

        # Round 1: Player 1 wins -> 1-0, series continues
        r1 = session.submit_guess(1, "STACK")
        self.assertTrue(r1.round_finished)
        self.assertFalse(r1.match_finished)
        self.assertFalse(session.finished)
        self.assertEqual(session.series_scores[1], 1)
        self.assertEqual(session.round_match_id, f"{session.match_id}-r1")
        session.record_round_summary({1: 180, 2: 0})

        # Advance to Round 2 with a new question
        session.start_next_round(
            {
                "id": 2,
                "matkul": "Basis Data",
                "answer": "INDEX",
                "clue": "Struktur bantu pencarian.",
            }
        )
        self.assertEqual(session.current_round, 2)
        self.assertEqual(session.used_question_ids, {1, 2})
        self.assertFalse(session.round_finished)

        # Round 2: Player 2 wins -> 1-1, series continues
        r2 = session.submit_guess(2, "INDEX")
        self.assertTrue(r2.round_finished)
        self.assertFalse(r2.match_finished)
        self.assertEqual(session.series_scores, {1: 1, 2: 1})
        session.record_round_summary({1: 0, 2: 175})

        # Advance to Round 3
        session.start_next_round(
            {
                "id": 3,
                "matkul": "Sistem Operasi",
                "answer": "MUTEX",
                "clue": "Mutual exclusion.",
            }
        )
        r3 = session.submit_guess(1, "MUTEX")
        self.assertTrue(r3.round_finished)
        self.assertTrue(r3.match_finished)
        self.assertTrue(session.finished)
        self.assertEqual(session.winner_id, 1)
        self.assertEqual(session.series_scores, {1: 2, 2: 1})
        assert session.points_breakdown is not None
        self.assertEqual(session.points_breakdown["series_bonus"], SERIES_BONUS_BO3)

    def test_both_exhausted_ends_in_draw(self) -> None:
        session = self._make_session()
        wrong_words = ["AAAAA", "BBBBB", "DDDDD", "EEEEE", "FFFFF", "GGGGG"]
        for word in wrong_words:
            self.assertTrue(session.submit_guess(1, word).ok)
        self.assertFalse(session.finished)

        for idx, word in enumerate(wrong_words):
            self.assertTrue(session.submit_guess(2, word).ok)
            if idx < len(wrong_words) - 1:
                self.assertFalse(session.finished)
        self.assertTrue(session.finished)
        self.assertIsNone(session.winner_id)
        self.assertEqual(session.finish_reason, "exhausted")

    def test_forfeit_ends_series_immediately(self) -> None:
        session = self._make_session(total_rounds=3)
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

    def test_question_bank_anti_repeat_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            qpath = Path(tmpdir) / "questions.json"
            bank = QuestionBank(qpath)

            q1 = bank.add_question(
                matkul="Algoritma",
                answer="greedy",
                clue="Strategi memilih opsi lokal terbaik di tiap langkah.",
                guild_id=999,
                added_by=42,
            )
            q2 = bank.add_question(
                matkul="algoritma",
                answer="divide",
                clue="Memecah masalah besar menjadi submasalah kecil.",
                guild_id=999,
                added_by=42,
            )
            self.assertEqual(q1["answer"], "GREEDY")
            self.assertEqual(q2["matkul"], "Algoritma")

            # Excluding q1 must pick q2
            picked = bank.get_random_question(guild_id=999, matkul="Algoritma", exclude_ids={q1["id"]})
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked["id"], q2["id"])

            # Excluding all still gracefully falls back to pool
            fallback = bank.get_random_question(
                guild_id=999,
                matkul="Algoritma",
                exclude_ids={q1["id"], q2["id"]},
            )
            self.assertIsNotNone(fallback)

            # Duplicate answer raises ValueError
            with self.assertRaises(ValueError):
                bank.add_question(
                    matkul="Algoritma",
                    answer="GREEDY",
                    clue="Clue lain.",
                    guild_id=999,
                )

            deleted = bank.delete_question(q1["id"], guild_id=999)
            self.assertIsNotNone(deleted)
            self.assertEqual(len(bank.get_questions(guild_id=999)), 1)

    def test_leaderboard_and_daily_streaks_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = LeaderboardDB(Path(tmpdir) / "leaderboard.db")
            bank = QuestionBank(BASE_DIR / "data" / "questions.json")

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
            db.record_duel(s1)  # Idempotent

            # Match 2: Player 2 wins by forfeit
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

            lb_all = db.get_leaderboard(guild_id=10)
            self.assertEqual(lb_all[0]["user_id"], 1)

            stats_p1 = db.get_player_stats(guild_id=10, user_id=1)
            self.assertIsNotNone(stats_p1)
            assert stats_p1 is not None
            self.assertEqual(stats_p1["rank"], 1)

            # Daily Wordle: same guild + date returns identical puzzle
            p_day1_a = db.get_or_create_daily_puzzle(10, "2026-12-01", bank)
            p_day1_b = db.get_or_create_daily_puzzle(10, "2026-12-01", bank)
            self.assertIsNotNone(p_day1_a)
            assert p_day1_a is not None and p_day1_b is not None
            self.assertEqual(p_day1_a["question_id"], p_day1_b["question_id"])
            self.assertEqual(p_day1_a["puzzle_number"], 1)

            # Next day gets puzzle #2 and avoids repeating day 1
            p_day2 = db.get_or_create_daily_puzzle(10, "2026-12-02", bank)
            assert p_day2 is not None
            self.assertEqual(p_day2["puzzle_number"], 2)
            self.assertNotEqual(p_day2["question_id"], p_day1_a["question_id"])

            # Streak increments across consecutive days
            st1 = db.record_daily_result(10, "2026-12-01", 1, True, 3, 14.5, 0, "🟩🟩🟩🟩🟩")
            self.assertEqual(st1["current_streak"], 1)
            self.assertEqual(st1["best_streak"], 1)

            st2 = db.record_daily_result(10, "2026-12-02", 1, True, 2, 9.2, 0, "🟩🟩🟩🟩🟩")
            self.assertEqual(st2["current_streak"], 2)
            self.assertEqual(st2["best_streak"], 2)

            # Missing a day resets displayed active streak on 2026-12-05
            stale = db.get_daily_streak(10, 1, today_str="2026-12-05")
            self.assertEqual(stale["current_streak"], 0)
            self.assertEqual(stale["best_streak"], 2)

            # Failing breaks streak while preserving best_streak
            st3 = db.record_daily_result(10, "2026-12-03", 1, False, 6, None, 1, "⬛⬛⬛⬛⬛")
            self.assertEqual(st3["current_streak"], 0)
            self.assertEqual(st3["best_streak"], 2)

            today_board = db.get_daily_today_board(10, "2026-12-02")
            self.assertEqual(len(today_board), 1)
            self.assertEqual(today_board[0]["user_id"], 1)


if __name__ == "__main__":
    unittest.main()
