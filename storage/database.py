from datetime import date, timedelta
from pathlib import Path
import sqlite3
import time
from typing import Any, Optional

from game.duel import DuelSession
from game.wordle import DRAW_POINTS, FORFEIT_WIN_POINTS


class LeaderboardDB:
    """SQLite storage for 1v1 duels, server leaderboards, and Daily Wordle streaks."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS matches (
                    match_id TEXT PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    matkul TEXT NOT NULL,
                    question_id INTEGER,
                    answer TEXT NOT NULL,
                    challenger_id INTEGER NOT NULL,
                    opponent_id INTEGER NOT NULL,
                    winner_id INTEGER,
                    finish_reason TEXT NOT NULL,
                    played_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS player_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    match_id TEXT NOT NULL,
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    matkul TEXT NOT NULL,
                    outcome TEXT NOT NULL CHECK (outcome IN ('win', 'loss', 'draw')),
                    points INTEGER NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    solve_time REAL,
                    played_at INTEGER NOT NULL,
                    FOREIGN KEY (match_id) REFERENCES matches(match_id)
                );

                CREATE INDEX IF NOT EXISTS idx_player_results_guild_user
                    ON player_results (guild_id, user_id);

                CREATE INDEX IF NOT EXISTS idx_player_results_guild_matkul
                    ON player_results (guild_id, matkul);

                CREATE TABLE IF NOT EXISTS daily_puzzles (
                    guild_id INTEGER NOT NULL,
                    date_str TEXT NOT NULL,
                    puzzle_number INTEGER NOT NULL,
                    question_id INTEGER,
                    matkul TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    clue TEXT NOT NULL,
                    explanation TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, date_str)
                );

                CREATE TABLE IF NOT EXISTS daily_results (
                    guild_id INTEGER NOT NULL,
                    date_str TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    solved INTEGER NOT NULL CHECK (solved IN (0, 1)),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    solve_time REAL,
                    hints_used INTEGER NOT NULL DEFAULT 0,
                    grid_text TEXT NOT NULL DEFAULT '',
                    completed_at INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, date_str, user_id)
                );

                CREATE TABLE IF NOT EXISTS daily_streaks (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    current_streak INTEGER NOT NULL DEFAULT 0,
                    best_streak INTEGER NOT NULL DEFAULT 0,
                    total_solved INTEGER NOT NULL DEFAULT 0,
                    total_played INTEGER NOT NULL DEFAULT 0,
                    last_solved_date TEXT,
                    last_played_date TEXT,
                    PRIMARY KEY (guild_id, user_id)
                );
                """
            )

    def record_duel(self, session: DuelSession) -> dict[int, int]:
        """Persist the current concluded round of a DuelSession and return awarded points."""
        played_at = int(time.time())
        round_match_id = session.round_match_id
        round_winner = session.round_winner_id
        awarded: dict[int, int] = {}
        rows: list[tuple[Any, ...]] = []

        # If a Best-of-N series finishes on a draw or forfeit round, grant series bonus to series winner
        extra_series_bonus_uid: Optional[int] = None
        if (
            session.finished
            and session.is_series
            and session.winner_id is not None
            and session.finish_reason != "solved"
        ):
            extra_series_bonus_uid = session.winner_id

        for uid, progress in session.players.items():
            if round_winner is None:
                outcome = "draw"
                pts = DRAW_POINTS if progress.attempts_used > 0 else 0
                solve_time = None
            elif uid == round_winner:
                outcome = "win"
                if session.finish_reason == "solved" and session.points_breakdown:
                    pts = session.points_breakdown["total"]
                    solve_time = progress.solve_time
                else:
                    pts = FORFEIT_WIN_POINTS
                    solve_time = None
            else:
                outcome = "loss"
                pts = 0
                solve_time = None

            if extra_series_bonus_uid == uid:
                pts += session.series_bonus_for_win()

            awarded[uid] = pts
            rows.append(
                (
                    round_match_id,
                    session.guild_id,
                    uid,
                    session.matkul,
                    outcome,
                    pts,
                    progress.attempts_used,
                    solve_time,
                    played_at,
                )
            )

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO matches (
                    match_id, guild_id, matkul, question_id, answer,
                    challenger_id, opponent_id, winner_id, finish_reason, played_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    round_match_id,
                    session.guild_id,
                    session.matkul,
                    session.question.get("id"),
                    session.answer,
                    session.challenger_id,
                    session.opponent_id,
                    round_winner,
                    session.finish_reason or "unknown",
                    played_at,
                ),
            )
            if cursor.rowcount == 0:
                return awarded
            conn.executemany(
                """
                INSERT INTO player_results (
                    match_id, guild_id, user_id, matkul, outcome,
                    points, attempts, solve_time, played_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

        return awarded

    def get_leaderboard(
        self,
        guild_id: int,
        matkul: Optional[str] = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        matkul_filter = matkul.strip() if matkul and matkul.strip() else None
        where_clause = "WHERE guild_id = ?"
        params: list[Any] = [guild_id]

        if matkul_filter:
            where_clause += " AND LOWER(matkul) = LOWER(?)"
            params.append(matkul_filter)

        params.append(limit)

        query = f"""
            SELECT
                user_id,
                SUM(points) AS total_points,
                SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
                SUM(CASE WHEN outcome = 'draw' THEN 1 ELSE 0 END) AS draws,
                COUNT(*) AS games,
                MIN(solve_time) AS best_time,
                AVG(solve_time) AS avg_time
            FROM player_results
            {where_clause}
            GROUP BY user_id
            ORDER BY
                total_points DESC,
                wins DESC,
                CASE WHEN best_time IS NULL THEN 1 ELSE 0 END ASC,
                best_time ASC
            LIMIT ?
        """

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()

        return [dict(row) for row in rows]

    def get_player_stats(
        self,
        guild_id: int,
        user_id: int,
        matkul: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        matkul_filter = matkul.strip() if matkul and matkul.strip() else None
        where_clause = "WHERE guild_id = ? AND user_id = ?"
        params: list[Any] = [guild_id, user_id]

        if matkul_filter:
            where_clause += " AND LOWER(matkul) = LOWER(?)"
            params.append(matkul_filter)

        query = f"""
            SELECT
                user_id,
                SUM(points) AS total_points,
                SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
                SUM(CASE WHEN outcome = 'draw' THEN 1 ELSE 0 END) AS draws,
                COUNT(*) AS games,
                MIN(solve_time) AS best_time,
                AVG(solve_time) AS avg_time,
                AVG(CASE WHEN outcome = 'win' AND solve_time IS NOT NULL THEN attempts END) AS avg_win_attempts
            FROM player_results
            {where_clause}
            GROUP BY user_id
        """

        with self._connect() as conn:
            row = conn.execute(query, params).fetchone()
            if row is None:
                return None
            stats = dict(row)

            all_ranked = self.get_leaderboard(guild_id=guild_id, matkul=matkul_filter, limit=10000)
            rank = next(
                (idx for idx, entry in enumerate(all_ranked, start=1) if entry["user_id"] == user_id),
                None,
            )
            stats["rank"] = rank
            stats["total_players"] = len(all_ranked)

            if not matkul_filter:
                fav = conn.execute(
                    """
                    SELECT matkul, SUM(points) AS pts, SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins
                    FROM player_results
                    WHERE guild_id = ? AND user_id = ?
                    GROUP BY LOWER(matkul)
                    ORDER BY pts DESC, wins DESC
                    LIMIT 1
                    """,
                    (guild_id, user_id),
                ).fetchone()
                stats["top_matkul"] = fav["matkul"] if fav else None
            else:
                stats["top_matkul"] = None

        return stats

    def get_recorded_matkul(self, guild_id: int) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT matkul
                FROM player_results
                WHERE guild_id = ?
                ORDER BY LOWER(matkul) ASC
                """,
                (guild_id,),
            ).fetchall()
        return [str(r["matkul"]) for r in rows]

    # --- Daily Matkul Wordle ---

    def get_or_create_daily_puzzle(
        self,
        guild_id: int,
        date_str: str,
        question_bank: Any,
    ) -> Optional[dict[str, Any]]:
        """Get today's server-wide daily puzzle, creating one with anti-repeat if needed."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM daily_puzzles WHERE guild_id = ? AND date_str = ?",
                (guild_id, date_str),
            ).fetchone()
            if existing is not None:
                return dict(existing)

            recent_rows = conn.execute(
                """
                SELECT question_id
                FROM daily_puzzles
                WHERE guild_id = ? AND question_id IS NOT NULL
                ORDER BY date_str DESC
                LIMIT 14
                """,
                (guild_id,),
            ).fetchall()
            recent_ids = {int(r["question_id"]) for r in recent_rows}

            question = question_bank.get_random_question(
                guild_id=guild_id,
                exclude_ids=recent_ids,
            )
            if question is None:
                return None

            num_row = conn.execute(
                "SELECT COALESCE(MAX(puzzle_number), 0) AS max_num FROM daily_puzzles WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
            next_num = int(num_row["max_num"]) + 1 if num_row else 1

            conn.execute(
                """
                INSERT OR IGNORE INTO daily_puzzles (
                    guild_id, date_str, puzzle_number, question_id,
                    matkul, answer, clue, explanation, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    guild_id,
                    date_str,
                    next_num,
                    question.get("id"),
                    question["matkul"],
                    question["answer"],
                    question["clue"],
                    question.get("explanation") or "",
                    int(time.time()),
                ),
            )
            stored = conn.execute(
                "SELECT * FROM daily_puzzles WHERE guild_id = ? AND date_str = ?",
                (guild_id, date_str),
            ).fetchone()
            return dict(stored) if stored is not None else None

    def get_daily_result(
        self,
        guild_id: int,
        date_str: str,
        user_id: int,
    ) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM daily_results
                WHERE guild_id = ? AND date_str = ? AND user_id = ?
                """,
                (guild_id, date_str, user_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def record_daily_result(
        self,
        guild_id: int,
        date_str: str,
        user_id: int,
        solved: bool,
        attempts: int,
        solve_time: Optional[float],
        hints_used: int,
        grid_text: str,
    ) -> dict[str, Any]:
        """Persist a player's completed daily puzzle and update their daily streak."""
        yesterday_str = (date.fromisoformat(date_str) - timedelta(days=1)).isoformat()
        completed_at = int(time.time())

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO daily_results (
                    guild_id, date_str, user_id, solved, attempts,
                    solve_time, hints_used, grid_text, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    guild_id,
                    date_str,
                    user_id,
                    1 if solved else 0,
                    attempts,
                    solve_time if solved else None,
                    hints_used,
                    grid_text,
                    completed_at,
                ),
            )
            if cur.rowcount == 0:
                streak = self._read_streak_locked(conn, guild_id, user_id, date_str)
                streak["newly_recorded"] = False
                return streak

            prev = conn.execute(
                "SELECT * FROM daily_streaks WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            ).fetchone()

            if prev is None:
                old_current = 0
                old_best = 0
                old_solved = 0
                old_played = 0
                old_last_solved: Optional[str] = None
            else:
                old_current = int(prev["current_streak"])
                old_best = int(prev["best_streak"])
                old_solved = int(prev["total_solved"])
                old_played = int(prev["total_played"])
                old_last_solved = prev["last_solved_date"]

            if solved:
                if old_last_solved == yesterday_str:
                    new_current = old_current + 1
                elif old_last_solved == date_str:
                    new_current = old_current
                else:
                    new_current = 1
                new_best = max(old_best, new_current)
                new_solved = old_solved + 1
                new_last_solved = date_str
            else:
                new_current = 0
                new_best = old_best
                new_solved = old_solved
                new_last_solved = old_last_solved

            new_played = old_played + 1

            conn.execute(
                """
                INSERT INTO daily_streaks (
                    guild_id, user_id, current_streak, best_streak,
                    total_solved, total_played, last_solved_date, last_played_date
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    current_streak = excluded.current_streak,
                    best_streak = excluded.best_streak,
                    total_solved = excluded.total_solved,
                    total_played = excluded.total_played,
                    last_solved_date = excluded.last_solved_date,
                    last_played_date = excluded.last_played_date
                """,
                (
                    guild_id,
                    user_id,
                    new_current,
                    new_best,
                    new_solved,
                    new_played,
                    new_last_solved,
                    date_str,
                ),
            )

            return {
                "newly_recorded": True,
                "current_streak": new_current,
                "best_streak": new_best,
                "total_solved": new_solved,
                "total_played": new_played,
                "last_solved_date": new_last_solved,
            }

    def _read_streak_locked(
        self,
        conn: sqlite3.Connection,
        guild_id: int,
        user_id: int,
        today_str: Optional[str] = None,
    ) -> dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM daily_streaks WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        if row is None:
            return {
                "current_streak": 0,
                "best_streak": 0,
                "total_solved": 0,
                "total_played": 0,
                "last_solved_date": None,
            }

        active_streak = int(row["current_streak"])
        last_solved = row["last_solved_date"]
        if today_str and last_solved:
            yesterday_str = (date.fromisoformat(today_str) - timedelta(days=1)).isoformat()
            if last_solved < yesterday_str:
                active_streak = 0

        return {
            "current_streak": active_streak,
            "best_streak": int(row["best_streak"]),
            "total_solved": int(row["total_solved"]),
            "total_played": int(row["total_played"]),
            "last_solved_date": last_solved,
        }

    def get_daily_streak(
        self,
        guild_id: int,
        user_id: int,
        today_str: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            return self._read_streak_locked(conn, guild_id, user_id, today_str)

    def get_daily_today_board(
        self,
        guild_id: int,
        date_str: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT user_id, solved, attempts, solve_time, hints_used
                FROM daily_results
                WHERE guild_id = ? AND date_str = ?
                ORDER BY
                    solved DESC,
                    attempts ASC,
                    hints_used ASC,
                    CASE WHEN solve_time IS NULL THEN 1 ELSE 0 END ASC,
                    solve_time ASC
                LIMIT ?
                """,
                (guild_id, date_str, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_daily_streak_leaderboard(
        self,
        guild_id: int,
        today_str: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        yesterday_str = (date.fromisoformat(today_str) - timedelta(days=1)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    user_id,
                    CASE
                        WHEN last_solved_date >= ? THEN current_streak
                        ELSE 0
                    END AS active_streak,
                    best_streak,
                    total_solved,
                    total_played
                FROM daily_streaks
                WHERE guild_id = ? AND total_played > 0
                ORDER BY
                    active_streak DESC,
                    best_streak DESC,
                    total_solved DESC
                LIMIT ?
                """,
                (yesterday_str, guild_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]
