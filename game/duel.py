import asyncio
from dataclasses import dataclass, field
import time
from typing import Any, Optional
import uuid

from game.wordle import (
    DEFAULT_TIME_LIMIT_SECONDS,
    HINT_MIN_GUESSES,
    MAX_ATTEMPTS,
    SERIES_BONUS_BO3,
    SERIES_BONUS_BO5,
    build_keyboard_summary,
    calculate_win_points,
    evaluate_guess,
    format_emoji_row,
    format_hint_pattern,
    format_private_row,
    is_winning_tiles,
    normalize_word,
    pick_hint_position,
)


@dataclass
class GuessResult:
    ok: bool
    error: Optional[str] = None
    guess: str = ""
    tiles: list[str] = field(default_factory=list)
    solved: bool = False
    player_exhausted: bool = False
    round_finished: bool = False
    match_finished: bool = False
    winner_id: Optional[int] = None


@dataclass
class HintResult:
    ok: bool
    error: Optional[str] = None
    position: Optional[int] = None
    letter: str = ""
    pattern: str = ""


@dataclass
class PlayerProgress:
    user_id: int
    guesses: list[tuple[str, list[str]]] = field(default_factory=list)
    solved: bool = False
    solve_time: Optional[float] = None
    forfeited: bool = False
    hints_used: int = 0
    revealed_positions: dict[int, str] = field(default_factory=dict)

    @property
    def attempts_used(self) -> int:
        return len(self.guesses)

    def is_done(self, max_attempts: int = MAX_ATTEMPTS) -> bool:
        return self.solved or self.forfeited or len(self.guesses) >= max_attempts

    def request_hint(
        self,
        answer: str,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> HintResult:
        """Reveal 1 unrevealed letter after HINT_MIN_GUESSES guesses (max 1 per round)."""
        if self.is_done(max_attempts):
            return HintResult(ok=False, error="Sesi menebak kamu sudah selesai.")

        if self.hints_used >= 1:
            pattern = format_hint_pattern(len(normalize_word(answer)), self.revealed_positions)
            return HintResult(
                ok=False,
                error=f"Kamu sudah memakai hint di ronde ini (`{pattern}`).",
            )

        if self.attempts_used < HINT_MIN_GUESSES:
            remaining = HINT_MIN_GUESSES - self.attempts_used
            return HintResult(
                ok=False,
                error=(
                    f"Hint baru terbuka setelah minimal **{HINT_MIN_GUESSES} tebakan** "
                    f"(butuh {remaining} tebakan lagi)."
                ),
            )

        picked = pick_hint_position(answer, self.guesses, self.revealed_positions)
        if picked is None:
            return HintResult(
                ok=False,
                error="Semua posisi huruf sudah terbuka di tebakanmu!",
            )

        pos, letter = picked
        self.revealed_positions[pos] = letter
        self.hints_used += 1
        pattern = format_hint_pattern(len(normalize_word(answer)), self.revealed_positions)
        return HintResult(
            ok=True,
            position=pos,
            letter=letter,
            pattern=pattern,
        )

    def render_share_grid(self) -> str:
        """Render pure spoiler-free emoji rows for sharing."""
        if not self.guesses:
            return "_Tidak ada tebakan_"
        return "\n".join(format_emoji_row(tiles) for _, tiles in self.guesses)

    def render_public_grid(self, max_attempts: int = MAX_ATTEMPTS) -> str:
        """Render anonymized emoji rows (no letters) for the public match embed."""
        hint_tag = " • 💡" if self.hints_used > 0 else ""
        status_tag = f"**{self.attempts_used}/{max_attempts}** percobaan{hint_tag}"
        if self.solved and self.solve_time is not None:
            status_tag = (
                f"✅ Selesai ({self.attempts_used}/{max_attempts}, `{self.solve_time:.2f}d`){hint_tag}"
            )
        elif self.forfeited:
            status_tag = f"🏳️ Menyerah ({self.attempts_used}/{max_attempts}){hint_tag}"
        elif self.attempts_used >= max_attempts:
            status_tag = f"❌ Habis ({max_attempts}/{max_attempts}){hint_tag}"

        if not self.guesses:
            return f"{status_tag}\n_Belum menebak..._"

        rows = "\n".join(format_emoji_row(tiles) for _, tiles in self.guesses)
        return f"{status_tag}\n{rows}"

    def render_private_board(
        self,
        max_attempts: int = MAX_ATTEMPTS,
        word_length: Optional[int] = None,
    ) -> str:
        """Render full Wordle board with letters, hints, and keyboard summary."""
        if not self.guesses:
            return "_Belum ada tebakan. Klik **Tebak Kata** untuk mulai!_"

        rows = [
            format_private_row(idx, word, tiles)
            for idx, (word, tiles) in enumerate(self.guesses, start=1)
        ]
        remaining = max(0, max_attempts - self.attempts_used)
        keyboard = build_keyboard_summary(self.guesses)

        hint_section = ""
        if self.revealed_positions:
            inferred_len = word_length or len(self.guesses[0][0])
            pattern = format_hint_pattern(inferred_len, self.revealed_positions)
            hint_section = f"\n💡 Hint terbuka: `{pattern}`"

        return (
            "\n".join(rows)
            + f"\n\nSisa percobaan: **{remaining}/{max_attempts}**"
            + hint_section
            + "\n\n"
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
    total_rounds: int = 1
    selected_matkul: Optional[str] = None
    match_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    started_at_mono: float = field(default_factory=time.monotonic)
    started_at_unix: int = field(default_factory=lambda: int(time.time()))
    current_round: int = 1
    players: dict[int, PlayerProgress] = field(default_factory=dict)
    series_scores: dict[int, int] = field(default_factory=dict)
    series_points: dict[int, int] = field(default_factory=dict)
    used_question_ids: set[int] = field(default_factory=set)
    round_history: list[dict[str, Any]] = field(default_factory=list)
    round_finished: bool = False
    finished: bool = False
    round_winner_id: Optional[int] = None
    winner_id: Optional[int] = None
    finish_reason: Optional[str] = None
    points_breakdown: Optional[dict[str, int]] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        if self.total_rounds not in (1, 3, 5):
            self.total_rounds = 1
        if not self.players:
            self.players = {
                self.challenger_id: PlayerProgress(user_id=self.challenger_id),
                self.opponent_id: PlayerProgress(user_id=self.opponent_id),
            }
        if not self.series_scores:
            self.series_scores = {
                self.challenger_id: 0,
                self.opponent_id: 0,
            }
        if not self.series_points:
            self.series_points = {
                self.challenger_id: 0,
                self.opponent_id: 0,
            }
        q_id = self.question.get("id")
        if q_id is not None:
            self.used_question_ids.add(int(q_id))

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

    @property
    def wins_needed(self) -> int:
        return (self.total_rounds // 2) + 1

    @property
    def is_series(self) -> bool:
        return self.total_rounds > 1

    @property
    def round_match_id(self) -> str:
        if not self.is_series:
            return self.match_id
        return f"{self.match_id}-r{self.current_round}"

    def series_bonus_for_win(self) -> int:
        if self.total_rounds == 3:
            return SERIES_BONUS_BO3
        if self.total_rounds == 5:
            return SERIES_BONUS_BO5
        return 0

    def is_participant(self, user_id: int) -> bool:
        return user_id in self.players

    def other_player_id(self, user_id: int) -> int:
        return self.opponent_id if user_id == self.challenger_id else self.challenger_id

    def elapsed_seconds(self) -> float:
        return max(0.01, time.monotonic() - self.started_at_mono)

    def _conclude_round(self, round_winner_id: Optional[int], finish_reason: str) -> None:
        self.round_finished = True
        self.round_winner_id = round_winner_id
        self.finish_reason = finish_reason

        if finish_reason == "forfeit":
            if round_winner_id is not None:
                self.series_scores[round_winner_id] += 1
            self.finished = True
            self.winner_id = round_winner_id
            return

        if round_winner_id is not None:
            self.series_scores[round_winner_id] += 1

        p1_score = self.series_scores[self.challenger_id]
        p2_score = self.series_scores[self.opponent_id]
        reached_target = p1_score >= self.wins_needed or p2_score >= self.wins_needed
        last_round = self.current_round >= self.total_rounds

        if reached_target or last_round:
            self.finished = True
            if p1_score > p2_score:
                self.winner_id = self.challenger_id
            elif p2_score > p1_score:
                self.winner_id = self.opponent_id
            else:
                self.winner_id = None

        if finish_reason == "solved" and round_winner_id is not None:
            winner_progress = self.players[round_winner_id]
            series_bonus = (
                self.series_bonus_for_win()
                if (self.finished and self.winner_id == round_winner_id)
                else 0
            )
            self.points_breakdown = calculate_win_points(
                attempts=winner_progress.attempts_used,
                solve_seconds=winner_progress.solve_time or self.elapsed_seconds(),
                time_limit=self.time_limit,
                max_attempts=self.max_attempts,
                hints_used=winner_progress.hints_used,
                series_bonus=series_bonus,
            )

    def record_round_summary(self, awarded_points: dict[int, int]) -> None:
        """Append the concluded round's snapshot to round_history and accumulate points."""
        for uid, pts in awarded_points.items():
            self.series_points[uid] = self.series_points.get(uid, 0) + pts

        winner_prog = (
            self.players[self.round_winner_id]
            if self.round_winner_id is not None
            else None
        )
        self.round_history.append(
            {
                "round": self.current_round,
                "matkul": self.matkul,
                "answer": self.answer,
                "winner_id": self.round_winner_id,
                "finish_reason": self.finish_reason,
                "solve_time": winner_prog.solve_time if winner_prog else None,
                "attempts": winner_prog.attempts_used if winner_prog else None,
                "awarded_points": dict(awarded_points),
            }
        )

    def start_next_round(self, next_question: dict[str, Any]) -> None:
        """Advance a Best-of-N series to the next round with a fresh question. Call under self.lock."""
        if self.finished:
            raise RuntimeError("Cannot start next round on a finished duel.")

        self.current_round += 1
        self.question = next_question
        q_id = next_question.get("id")
        if q_id is not None:
            self.used_question_ids.add(int(q_id))

        self.players = {
            self.challenger_id: PlayerProgress(user_id=self.challenger_id),
            self.opponent_id: PlayerProgress(user_id=self.opponent_id),
        }
        self.started_at_mono = time.monotonic()
        self.started_at_unix = int(time.time())
        self.round_finished = False
        self.round_winner_id = None
        self.finish_reason = None
        self.points_breakdown = None

    def request_hint(self, user_id: int) -> HintResult:
        """Request a hint for user_id in the active round. Call under self.lock."""
        if self.finished or self.round_finished:
            return HintResult(ok=False, error="Ronde ini sudah berakhir.")
        if user_id not in self.players:
            return HintResult(ok=False, error="Kamu bukan peserta di duel ini.")
        return self.players[user_id].request_hint(self.answer, self.max_attempts)

    def submit_guess(self, user_id: int, raw_guess: str) -> GuessResult:
        """Validate and apply a player's guess. Call while holding self.lock."""
        if self.finished or self.round_finished:
            return GuessResult(ok=False, error="Ronde atau duel ini sudah berakhir.")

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
                error=(
                    f"Panjang tebakan harus tepat **{self.word_length} huruf** "
                    f"(kamu memasukkan {len(guess)} huruf)."
                ),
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
            self._conclude_round(round_winner_id=user_id, finish_reason="solved")
        elif all(p.is_done(self.max_attempts) for p in self.players.values()):
            self._conclude_round(round_winner_id=None, finish_reason="exhausted")

        return GuessResult(
            ok=True,
            guess=guess,
            tiles=tiles,
            solved=solved,
            player_exhausted=player.is_done(self.max_attempts),
            round_finished=self.round_finished,
            match_finished=self.finished,
            winner_id=self.round_winner_id if self.round_finished else None,
        )

    def forfeit(self, user_id: int) -> bool:
        """Forfeit the entire duel/series for user_id. Call while holding self.lock."""
        if self.finished or self.round_finished or user_id not in self.players:
            return False

        self.players[user_id].forfeited = True
        self._conclude_round(
            round_winner_id=self.other_player_id(user_id),
            finish_reason="forfeit",
        )
        return True

    def expire(self) -> bool:
        """End the active round due to timeout. Call while holding self.lock."""
        if self.finished or self.round_finished:
            return False

        self._conclude_round(round_winner_id=None, finish_reason="timeout")
        return True
