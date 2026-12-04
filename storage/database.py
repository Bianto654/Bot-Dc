from pathlib import Path
import sqlite3
import time
from typing import Any, Optional

from game.duel import DuelSession
from game.wordle import DRAW_POINTS, FORFEIT_WIN_POINTS


class LeaderboardDB:
    """SQLite storage for 1v1 duel history, server leaderboards, and player stats."""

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
                """
            )

    def record_duel(self, session: DuelSession) -> dict[int, int]:
        """Persist a finished DuelSession and return awarded points per user_id."""
        played_at = int(time.time())
        awarded: dict[int, int] = {}
        rows: list[tuple[Any, ...]] = []

        for uid, progress in session.players.items():
            if session.winner_id is None:
                outcome = "draw"
                pts = DRAW_POINTS if progress.attempts_used > 0 else 0
                solve_time = None
            elif uid == session.winner_id:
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

            awarded[uid] = pts
            rows.append(
                (
                    session.match_id,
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
                    session.match_id,
                    session.guild_id,
                    session.matkul,
                    session.question.get("id"),
                    session.answer,
                    session.challenger_id,
                    session.opponent_id,
                    session.winner_id,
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

            # Determine rank within this guild (and optional matkul filter)
            all_ranked = self.get_leaderboard(guild_id=guild_id, matkul=matkul_filter, limit=10000)
            rank = next(
                (idx for idx, entry in enumerate(all_ranked, start=1) if entry["user_id"] == user_id),
                None,
            )
            stats["rank"] = rank
            stats["total_players"] = len(all_ranked)

            # Best matkul when viewing overall stats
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
