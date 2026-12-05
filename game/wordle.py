from collections import Counter
import random
from typing import Optional

MAX_ATTEMPTS = 6
DEFAULT_TIME_LIMIT_SECONDS = 120
MIN_WORD_LENGTH = 3
MAX_WORD_LENGTH = 12

GREEN = "🟩"
YELLOW = "🟨"
BLACK = "⬛"

_TILE_PRIORITY = {
    BLACK: 1,
    YELLOW: 2,
    GREEN: 3,
}

DRAW_POINTS = 25
FORFEIT_WIN_POINTS = 75
HINT_MIN_GUESSES = 3
HINT_PENALTY = 25
SERIES_BONUS_BO3 = 50
SERIES_BONUS_BO5 = 100


def normalize_word(word: str) -> str:
    """Trim whitespace and convert a word to uppercase."""
    return word.strip().upper()


def validate_word(word: str) -> Optional[str]:
    """Validate an answer word for the question bank. Returns an error string or None."""
    cleaned = normalize_word(word)
    if not cleaned:
        return "Kata jawaban tidak boleh kosong."
    if not (cleaned.isascii() and cleaned.isalpha()):
        return "Kata jawaban hanya boleh berisi huruf A-Z (tanpa spasi, angka, atau simbol)."
    if len(cleaned) < MIN_WORD_LENGTH or len(cleaned) > MAX_WORD_LENGTH:
        return (
            f"Panjang kata jawaban harus antara {MIN_WORD_LENGTH} sampai "
            f"{MAX_WORD_LENGTH} huruf."
        )
    return None


def evaluate_guess(guess: str, target: str) -> list[str]:
    """Evaluate a Wordle guess using authentic two-pass duplicate letter rules."""
    guess_norm = normalize_word(guess)
    target_norm = normalize_word(target)

    if len(guess_norm) != len(target_norm):
        raise ValueError(
            f"Guess length ({len(guess_norm)}) must match target length ({len(target_norm)})."
        )

    result = [BLACK] * len(target_norm)
    remaining: Counter[str] = Counter()

    # Pass 1: exact matches (Green)
    for idx, (g_char, t_char) in enumerate(zip(guess_norm, target_norm)):
        if g_char == t_char:
            result[idx] = GREEN
        else:
            remaining[t_char] += 1

    # Pass 2: wrong-position matches (Yellow) respecting remaining letter counts
    for idx, g_char in enumerate(guess_norm):
        if result[idx] == GREEN:
            continue
        if remaining[g_char] > 0:
            result[idx] = YELLOW
            remaining[g_char] -= 1

    return result


def is_winning_tiles(tiles: list[str]) -> bool:
    """Return True if all tiles are GREEN."""
    return bool(tiles) and all(tile == GREEN for tile in tiles)


def format_emoji_row(tiles: list[str]) -> str:
    """Join tile emojis into a single string."""
    return "".join(tiles)


def format_private_row(index: int, guess: str, tiles: list[str]) -> str:
    """Format a private guess row showing both colored tiles and guessed letters."""
    spaced_letters = " ".join(normalize_word(guess))
    return f"`{index}.` {format_emoji_row(tiles)}  `{spaced_letters}`"


def pick_hint_position(
    target: str,
    guesses: list[tuple[str, list[str]]],
    already_revealed: Optional[dict[int, str]] = None,
) -> Optional[tuple[int, str]]:
    """Pick an unrevealed letter index not yet discovered as GREEN."""
    target_norm = normalize_word(target)
    known_indices: set[int] = set(already_revealed.keys()) if already_revealed else set()

    for _, tiles in guesses:
        for idx, tile in enumerate(tiles):
            if tile == GREEN:
                known_indices.add(idx)

    candidates = [idx for idx in range(len(target_norm)) if idx not in known_indices]
    if not candidates:
        return None

    chosen = random.choice(candidates)
    return chosen, target_norm[chosen]


def format_hint_pattern(word_length: int, revealed_positions: dict[int, str]) -> str:
    """Render a masked word showing only revealed hint letters."""
    return " ".join(revealed_positions.get(idx, "_") for idx in range(word_length))


def build_keyboard_summary(guesses: list[tuple[str, list[str]]]) -> str:
    """Summarize best known letter states across guesses."""
    if not guesses:
        return "_Belum ada huruf yang ditebak._"

    letter_states: dict[str, str] = {}
    for guess, tiles in guesses:
        for char, tile in zip(normalize_word(guess), tiles):
            prev = letter_states.get(char)
            if prev is None or _TILE_PRIORITY[tile] > _TILE_PRIORITY[prev]:
                letter_states[char] = tile

    greens = sorted(ch for ch, st in letter_states.items() if st == GREEN)
    yellows = sorted(ch for ch, st in letter_states.items() if st == YELLOW)
    blacks = sorted(ch for ch, st in letter_states.items() if st == BLACK)

    lines: list[str] = []
    if greens:
        lines.append(f"{GREEN} Posisi benar: `{' '.join(greens)}`")
    if yellows:
        lines.append(f"{YELLOW} Ada di kata: `{' '.join(yellows)}`")
    if blacks:
        lines.append(f"{BLACK} Tidak ada: `{' '.join(blacks)}`")

    return "\n".join(lines) if lines else "_Belum ada huruf yang ditebak._"


def calculate_win_points(
    attempts: int,
    solve_seconds: float,
    time_limit: int = DEFAULT_TIME_LIMIT_SECONDS,
    max_attempts: int = MAX_ATTEMPTS,
    hints_used: int = 0,
    series_bonus: int = 0,
) -> dict[str, int]:
    """Calculate victory points rewarding accuracy and solve speed, minus hint penalty."""
    base = 100
    attempt_bonus = max(0, (max_attempts - attempts) * 15)
    safe_limit = max(1, time_limit)
    speed_ratio = max(0.0, min(1.0, 1.0 - (solve_seconds / safe_limit)))
    speed_bonus = round(50 * speed_ratio)
    hint_penalty = max(0, hints_used) * HINT_PENALTY
    round_total = max(50, base + attempt_bonus + speed_bonus - hint_penalty)
    clean_series_bonus = max(0, series_bonus)
    total = round_total + clean_series_bonus

    return {
        "base": base,
        "attempt_bonus": attempt_bonus,
        "speed_bonus": speed_bonus,
        "hint_penalty": hint_penalty,
        "series_bonus": clean_series_bonus,
        "total": total,
    }
