from collections import Counter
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
) -> dict[str, int]:
    """Calculate victory points rewarding accuracy and solve speed."""
    base = 100
    attempt_bonus = max(0, (max_attempts - attempts) * 15)
    safe_limit = max(1, time_limit)
    speed_ratio = max(0.0, min(1.0, 1.0 - (solve_seconds / safe_limit)))
    speed_bonus = round(50 * speed_ratio)
    total = base + attempt_bonus + speed_bonus

    return {
        "base": base,
        "attempt_bonus": attempt_bonus,
        "speed_bonus": speed_bonus,
        "total": total,
    }
