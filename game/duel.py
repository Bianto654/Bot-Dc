import asyncio
from dataclasses import dataclass, field
import time
from typing import Any, Optional
import uuid

from game.wordle import (
    DEFAULT_TIME_LIMIT_SECONDS,
    MAX_ATTEMPTS,
    build_keyboard_summary,
    calculate_win_points,
    evaluate_guess,
    format_emoji_row,
    format_private_row,
    is_winning_tiles,
    normalize_word,
)


@dataclass
class GuessResult:
    ok: bool
    error: Optional[str] = None
    guess: str = ""
    tiles: list[str] = field(default_factory=list)
    solved: bool = False
    player_exhausted: bool = False
    match_finished: bool = False
    winner_id: Optional[int] = None


@dataclass
class PlayerProgress:
    user_id: int
    guesses: list[tuple[str, list[str]]] = field(default_factory=list)
    solved: bool = False
    solve_time: Optional[float] = None
    forfeited: bool = False

    @property
    def attempts_used(self) -> int:
        return len(self.guesses)

    def is_done(self, max_attempts: int = MAX_ATTEMPTS) -> bool:
        return self.solved or self.forfeited or len(self.guesses) >= max_attempts

    def render_public_grid(self, max_attempts: int = MAX_ATTEMPTS) -> str:
        """Render anonymized emoji rows (no letters) for the public match embed."""
        status_tag = f"**{self.attempts_used}/{max_attempts}** percobaan"
        if self.solved and self.solve_time is not None:
            status_tag = f"✅ Selesai ({self.attempts_used}/{max_attempts}, `{self.solve_time:.2f}d`)"
        elif self.forfeited:
            status_tag = f"🏳️ Menyerah ({self.attempts_used}/{max_attempts})"
        elif self.attempts_used >= max_attempts:
            status_tag = f"❌ Habis ({max_attempts}/{max_attempts})"

        if not self.guesses:
            return f"{status_tag}\n_Belum menebak..._"

        rows = "\n".join(format_emoji_row(tiles) for _, tiles in self.guesses)
        return f"{status_tag}\n{rows}"

    def render_private_board(self, max_attempts: int = MAX_ATTEMPTS) -> str:
        """Render full Wordle board with letters and keyboard hints for the player."""
        if not self.guesses:
            return "_Belum ada tebakan. Klik **Tebak Kata** untuk mulai!_"

        rows = [
            format_private_row(idx, word, tiles)
            for idx, (word, tiles) in enumerate(self.guesses, start=1)
        ]
        remaining = max(0, max_attempts - self.attempts_used)
        keyboard = build_keyboard_summary(self.guesses)
        return (
            "\n".join(rows)
            + f"\n\nSisa percobaan: **{remaining}/{max_attempts}**\n\n"
            + keyboard
        )


@dataclass
class DuelSession:
    guild_id: int
    channel_id: int
    challenger_id: int
    opponent_id: int
    question: dict[str, Any]
    max_attempts: int = MAX_ATTEMPTS
    time_limit: int = DEFAULT_TIME_LIMIT_SECONDS
    match_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    started_at_mono: float = field(default_factory=time.monotonic)
    started_at_unix: int = field(default_factory=lambda: int(time.time()))
    players: dict[int, PlayerProgress] = field(default_factory=dict)
    finished: bool = False
    winner_id: Optional[int] = None
    finish_reason: Optional[str] = None
    points_breakdown: Optional[dict[str, int]] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        if not self.players:
            self.players = {
                self.challenger_id: PlayerProgress(user_id=self.challenger_id),
                self.opponent_id: PlayerProgress(user_id=self.opponent_id),
            }

    @property
    def answer(self) -> str:
        return normalize_word(str(self.question["answer"]))

    @property
    def word_length(self) -> int:
        return len(self.answer)

    @property
    def matkul(self) -> str:
        return str(self.question["matkul"])

    @property
    def clue(self) -> str:
        return str(self.question["clue"])

    @property
    def explanation(self) -> str:
        return str(self.question.get("explanation") or "")

    @property
    def ends_at_unix(self) -> int:
        return self.started_at_unix + self.time_limit

    def is_participant(self, user_id: int) -> bool:
        return user_id in self.players

    def other_player_id(self, user_id: int) -> int:
        return self.opponent_id if user_id == self.challenger_id else self.challenger_id

    def elapsed_seconds(self) -> float:
        return max(0.01, time.monotonic() - self.started_at_mono)

    def submit_guess(self, user_id: int, raw_guess: str) -> GuessResult:
        """Validate and apply a player's guess. Call while holding self.lock."""
        if self.finished:
            return GuessResult(ok=False, error="Duel ini sudah berakhir.")

        if user_id not in self.players:
            return GuessResult(ok=False, error="Kamu bukan peserta di duel ini.")

        player = self.players[user_id]
        if player.is_done(self.max_attempts):
            return GuessResult(ok=False, error="Kesempatan menebak kamu sudah habis.")

        guess = normalize_word(raw_guess)
        if not (guess.isascii() and guess.isalpha()):
            return GuessResult(
                ok=False,
                error="Tebakan hanya boleh berisi huruf A-Z tanpa spasi atau simbol.",
            )

        if len(guess) != self.word_length:
            return GuessResult(
                ok=False,
                error=f"Panjang tebakan harus tepat **{self.word_length} huruf** (kamu memasukkan {len(guess)} huruf).",
            )

        if any(prev_word == guess for prev_word, _ in player.guesses):
            return GuessResult(
                ok=False,
                error=f"Kamu sudah pernah menebak `{guess}`. Coba kata lain!",
            )

        tiles = evaluate_guess(guess, self.answer)
        player.guesses.append((guess, tiles))
        solved = is_winning_tiles(tiles)

        if solved:
            player.solved = True
            player.solve_time = self.elapsed_seconds()
            self.finished = True
            self.winner_id = user_id
            self.finish_reason = "solved"
            self.points_breakdown = calculate_win_points(
                attempts=player.attempts_used,
                solve_seconds=player.solve_time,
                time_limit=self.time_limit,
                max_attempts=self.max_attempts,
            )
        elif all(p.is_done(self.max_attempts) for p in self.players.values()):
            self.finished = True
            self.winner_id = None
            self.finish_reason = "exhausted"

        return GuessResult(
            ok=True,
            guess=guess,
            tiles=tiles,
            solved=solved,
            player_exhausted=player.is_done(self.max_attempts),
            match_finished=self.finished,
            winner_id=self.winner_id,
        )

    def forfeit(self, user_id: int) -> bool:
        """Forfeit the duel for user_id. Call while holding self.lock."""
        if self.finished or user_id not in self.players:
            return False

        self.players[user_id].forfeited = True
        self.finished = True
        self.winner_id = self.other_player_id(user_id)
        self.finish_reason = "forfeit"
        return True

    def expire(self) -> bool:
        """End the duel due to timeout. Call while holding self.lock."""
        if self.finished:
            return False

        self.finished = True
        self.winner_id = None
        self.finish_reason = "timeout"
        return True
