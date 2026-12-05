from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from game.duel import PlayerProgress
from game.wordle import (
    HINT_MIN_GUESSES,
    MAX_ATTEMPTS,
    evaluate_guess,
    is_winning_tiles,
    normalize_word,
)

logger = logging.getLogger("discord.bot.daily")

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def get_today_date_str(tz_offset_hours: int = 7) -> str:
    tz = timezone(timedelta(hours=tz_offset_hours))
    return datetime.now(tz).date().isoformat()


def _blank_slots(length: int) -> str:
    return " ".join("_" for _ in range(length))


@dataclass
class DailyAttempt:
    guild_id: int
    date_str: str
    user_id: int
    puzzle: dict[str, Any]
    progress: PlayerProgress = field(init=False)
    started_at: float = field(default_factory=time.monotonic)
    finished: bool = False

    def __post_init__(self) -> None:
        self.progress = PlayerProgress(user_id=self.user_id)

    @property
    def answer(self) -> str:
        return normalize_word(str(self.puzzle["answer"]))

    @property
    def word_length(self) -> int:
        return len(self.answer)


def _build_daily_share_embed(
    user: discord.abc.User,
    puzzle: dict[str, Any],
    result: dict[str, Any],
    streak: dict[str, Any],
) -> discord.Embed:
    solved = bool(result["solved"])
    score_str = f"{result['attempts']}/{MAX_ATTEMPTS}" if solved else f"X/{MAX_ATTEMPTS}"
    hint_badge = " • 💡 Hint" if int(result.get("hints_used", 0)) > 0 else ""
    time_badge = (
        f" • ⚡ `{result['solve_time']:.2f}d`"
        if solved and result.get("solve_time") is not None
        else ""
    )
    streak_txt = f"🔥 Streak: **{streak['current_streak']} hari** (Terbaik: {streak['best_streak']})"

    embed = discord.Embed(
        title=f"📅 Wordle Matkul Harian #{puzzle['puzzle_number']} ({puzzle['date_str']})",
        description=(
            f"**{user.display_name}** ({user.mention}) • **{puzzle['matkul']}**\n"
            f"Hasil: **{score_str}**{time_badge}{hint_badge}\n"
            f"{streak_txt}\n\n"
            f"{result['grid_text'] or '_Tidak ada tebakan_'}"
        ),
        color=discord.Color.green() if solved else discord.Color.red(),
    )
    embed.set_footer(text="Bebas spoiler! Mainkan puzzle hari ini dengan /harian")
    return embed


class DailyShareView(discord.ui.View):
    """Button allowing a player to share their spoiler-free daily grid to the channel."""

    def __init__(
        self,
        puzzle: dict[str, Any],
        result: dict[str, Any],
        streak: dict[str, Any],
    ) -> None:
        super().__init__(timeout=300.0)
        self.puzzle = puzzle
        self.result = result
        self.streak = streak
        self.shared = False

    @discord.ui.button(
        label="Bagikan Hasil ke Channel",
        emoji="📢",
        style=discord.ButtonStyle.success,
    )
    async def share_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if self.shared:
            await interaction.response.send_message(
                "Hasil harianmu sudah dibagikan ke channel.",
                ephemeral=True,
            )
            return

        channel = interaction.channel
        if channel is None:
            await interaction.response.send_message(
                "Tidak bisa membagikan hasil di channel ini.",
                ephemeral=True,
            )
            return

        share_embed = _build_daily_share_embed(
            user=interaction.user,
            puzzle=self.puzzle,
            result=self.result,
            streak=self.streak,
        )
        try:
            await channel.send(embed=share_embed)
        except discord.HTTPException as exc:
            logger.warning("Failed to share daily Wordle result: %s", exc)
            await interaction.response.send_message(
                "Gagal mengirim hasil ke channel (pastikan bot punya izin Send Messages & Embed Links).",
                ephemeral=True,
            )
            return

        self.shared = True
        button.disabled = True
        button.label = "Sudah Dibagikan"
        self.stop()
        await interaction.response.edit_message(view=self)


class DailyGuessModal(discord.ui.Modal):
    """Modal for submitting a Daily Wordle guess."""

    def __init__(self, view: "DailyPlayView") -> None:
        word_len = view.attempt.word_length
        super().__init__(title=f"Wordle Harian ({word_len} Huruf)")
        self.play_view = view
        self.guess_input = discord.ui.TextInput(
            label=f"Masukkan tebakan ({word_len} huruf, A-Z)",
            placeholder=f"Contoh: {'A' * word_len}",
            min_length=word_len,
            max_length=word_len,
            required=True,
        )
        self.add_item(self.guess_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        view = self.play_view
        attempt = view.attempt

        if attempt.finished:
            await interaction.response.send_message(
                "Puzzle harianmu hari ini sudah selesai.",
                ephemeral=True,
            )
            return

        guess = normalize_word(self.guess_input.value)
        if not (guess.isascii() and guess.isalpha()):
            await interaction.response.send_message(
                "❌ Tebakan hanya boleh berisi huruf A-Z tanpa spasi atau simbol.",
                ephemeral=True,
            )
            return

        if len(guess) != attempt.word_length:
            await interaction.response.send_message(
                f"❌ Panjang tebakan harus tepat **{attempt.word_length} huruf**.",
                ephemeral=True,
            )
            return

        if any(prev == guess for prev, _ in attempt.progress.guesses):
            await interaction.response.send_message(
                f"❌ Kamu sudah pernah menebak `{guess}`. Coba kata lain!",
                ephemeral=True,
            )
            return

        tiles = evaluate_guess(guess, attempt.answer)
        attempt.progress.guesses.append((guess, tiles))
        solved = is_winning_tiles(tiles)

        if solved:
            attempt.progress.solved = True
            attempt.progress.solve_time = max(0.01, time.monotonic() - attempt.started_at)
            attempt.finished = True
        elif attempt.progress.attempts_used >= MAX_ATTEMPTS:
            attempt.finished = True

        if attempt.finished:
            embed, share_view = view.complete_attempt()
            await interaction.response.edit_message(embed=embed, view=share_view)
        else:
            await interaction.response.edit_message(embed=view.build_playing_embed(), view=view)


class DailyPlayView(discord.ui.View):
    """Ephemeral interactive Daily Matkul Wordle board."""

    def __init__(self, cog: "DailyCog", attempt: DailyAttempt) -> None:
        super().__init__(timeout=300.0)
        self.cog = cog
        self.attempt = attempt

    def build_playing_embed(self) -> discord.Embed:
        puzzle = self.attempt.puzzle
        embed = discord.Embed(
            title=f"📅 Wordle Matkul Harian #{puzzle['puzzle_number']} — {puzzle['matkul']}",
            description=(
                f"🗓️ **Tanggal:** `{puzzle['date_str']}`\n"
                f"**Clue Soal:**\n> {puzzle['clue']}\n\n"
                f"📏 Panjang kata: **{self.attempt.word_length} huruf** "
                f"(`{_blank_slots(self.attempt.word_length)}`)\n\n"
                f"{self.attempt.progress.render_private_board(MAX_ATTEMPTS, self.attempt.word_length)}"
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text=(
                f"1 soal yang sama untuk seluruh server hari ini | "
                f"Hint terbuka setelah {HINT_MIN_GUESSES} tebakan"
            )
        )
        return embed

    def complete_attempt(self) -> tuple[discord.Embed, DailyShareView]:
        self.stop()
        attempt = self.attempt
        puzzle = attempt.puzzle
        grid_text = attempt.progress.render_share_grid()

        streak = self.cog.bot.db.record_daily_result(
            guild_id=attempt.guild_id,
            date_str=attempt.date_str,
            user_id=attempt.user_id,
            solved=attempt.progress.solved,
            attempts=attempt.progress.attempts_used,
            solve_time=attempt.progress.solve_time,
            hints_used=attempt.progress.hints_used,
            grid_text=grid_text,
        )
        self.cog.clear_active_attempt(attempt.guild_id, attempt.date_str, attempt.user_id)

        result_dict = {
            "solved": 1 if attempt.progress.solved else 0,
            "attempts": attempt.progress.attempts_used,
            "solve_time": attempt.progress.solve_time,
            "hints_used": attempt.progress.hints_used,
            "grid_text": grid_text,
        }
        embed = _build_daily_completed_embed(
            puzzle=puzzle,
            result=result_dict,
            streak=streak,
            private_board=attempt.progress.render_private_board(MAX_ATTEMPTS, attempt.word_length),
        )
        share_view = DailyShareView(puzzle=puzzle, result=result_dict, streak=streak)
        return embed, share_view

    @discord.ui.button(label="Tebak Kata", emoji="✍️", style=discord.ButtonStyle.primary)
    async def guess_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.attempt.user_id:
            await interaction.response.send_message("Ini papan harian milik orang lain.", ephemeral=True)
            return
        if self.attempt.finished:
            await interaction.response.send_message(
                "Puzzle harianmu hari ini sudah selesai. Jalankan `/harian` untuk melihat hasil & tombol bagikan.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(DailyGuessModal(self))

    @discord.ui.button(label="Hint", emoji="💡", style=discord.ButtonStyle.secondary)
    async def hint_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.attempt.user_id:
            await interaction.response.send_message("Ini papan harian milik orang lain.", ephemeral=True)
            return
        if self.attempt.finished:
            await interaction.response.send_message(
                "Puzzle harianmu hari ini sudah selesai.",
                ephemeral=True,
            )
            return
        hint_res = self.attempt.progress.request_hint(self.attempt.answer, MAX_ATTEMPTS)
        if not hint_res.ok:
            await interaction.response.send_message(f"💡 {hint_res.error}", ephemeral=True)
            return
        await interaction.response.edit_message(embed=self.build_playing_embed(), view=self)

    @discord.ui.button(label="Menyerah", emoji="🏳️", style=discord.ButtonStyle.danger)
    async def give_up_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.attempt.user_id:
            await interaction.response.send_message("Ini papan harian milik orang lain.", ephemeral=True)
            return
        if self.attempt.finished:
            await interaction.response.send_message(
                "Puzzle harianmu hari ini sudah selesai.",
                ephemeral=True,
            )
            return
        self.attempt.progress.forfeited = True
        self.attempt.finished = True
        embed, share_view = self.complete_attempt()
        await interaction.response.edit_message(embed=embed, view=share_view)


def _build_daily_completed_embed(
    puzzle: dict[str, Any],
    result: dict[str, Any],
    streak: dict[str, Any],
    private_board: Optional[str] = None,
) -> discord.Embed:
    solved = bool(result["solved"])
    explanation_block = (
        f"\n📖 **Penjelasan:** {puzzle['explanation']}" if puzzle.get("explanation") else ""
    )
    hint_note = " (dengan 💡 Hint)" if int(result.get("hints_used", 0)) > 0 else ""

    if solved:
        time_txt = (
            f" dalam `{result['solve_time']:.2f} detik`"
            if result.get("solve_time") is not None
            else ""
        )
        headline = (
            f"🎉 **Berhasil!** Kamu menebak dalam **{result['attempts']}/{MAX_ATTEMPTS}** "
            f"percobaan{time_txt}{hint_note}!"
        )
        color = discord.Color.green()
    else:
        headline = f"❌ **Belum berhasil hari ini** ({result['attempts']}/{MAX_ATTEMPTS} percobaan)."
        color = discord.Color.red()

    board_display = private_board or result.get("grid_text") or "_Tidak ada tebakan_"
    embed = discord.Embed(
        title=f"📅 Wordle Matkul Harian #{puzzle['puzzle_number']} — {puzzle['matkul']}",
        description=(
            f"{headline}\n"
            f"🔥 **Streak Aktif:** `{streak['current_streak']} hari` • "
            f"🏅 **Streak Terbaik:** `{streak['best_streak']} hari` "
            f"(`{streak['total_solved']}/{streak['total_played']}` selesai)\n\n"
            f"**Clue:** {puzzle['clue']}\n"
            f"✅ **Jawaban Benar:** `{puzzle['answer']}`"
            f"{explanation_block}\n\n"
            f"{board_display}"
        ),
        color=color,
    )
    embed.set_footer(
        text="Klik 'Bagikan Hasil ke Channel' untuk share grid 🟩🟨⬛ tanpa spoiler!"
    )
    return embed


class DailyCog(commands.Cog):
    """Daily server-wide Matkul Wordle puzzle with spoiler-free sharing and streaks."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        # In-memory resume map: (guild_id, date_str, user_id) -> DailyAttempt
        self._active_attempts: dict[tuple[int, str, int], DailyAttempt] = {}

    def clear_active_attempt(self, guild_id: int, date_str: str, user_id: int) -> None:
        self._active_attempts.pop((guild_id, date_str, user_id), None)

    def _prune_old_attempts(self, today_str: str) -> None:
        stale_keys = [key for key in self._active_attempts if key[1] != today_str]
        for key in stale_keys:
            self._active_attempts.pop(key, None)

    @app_commands.command(
        name="harian",
        description="Mainkan Wordle Matkul Harian (1 soal bersama per hari + streak & share grid)!",
    )
    @app_commands.guild_only()
    async def harian(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Perintah `/harian` hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild.id
        today_str = get_today_date_str(self.bot.tz_offset_hours)
        self._prune_old_attempts(today_str)

        puzzle = self.bot.db.get_or_create_daily_puzzle(
            guild_id=guild_id,
            date_str=today_str,
            question_bank=self.bot.question_bank,
        )
        if puzzle is None:
            await interaction.response.send_message(
                "Bank soal masih kosong. Tambahkan soal dulu dengan `/tambahsoal`!",
                ephemeral=True,
            )
            return

        # Check if already completed today
        existing = self.bot.db.get_daily_result(guild_id, today_str, interaction.user.id)
        if existing is not None:
            streak = self.bot.db.get_daily_streak(guild_id, interaction.user.id, today_str)
            embed = _build_daily_completed_embed(puzzle=puzzle, result=existing, streak=streak)
            share_view = DailyShareView(puzzle=puzzle, result=existing, streak=streak)
            await interaction.response.send_message(embed=embed, view=share_view, ephemeral=True)
            return

        key = (guild_id, today_str, interaction.user.id)
        attempt = self._active_attempts.get(key)
        if attempt is None:
            attempt = DailyAttempt(
                guild_id=guild_id,
                date_str=today_str,
                user_id=interaction.user.id,
                puzzle=puzzle,
            )
            self._active_attempts[key] = attempt

        view = DailyPlayView(cog=self, attempt=attempt)
        await interaction.response.send_message(
            embed=view.build_playing_embed(),
            view=view,
            ephemeral=True,
        )

    @app_commands.command(
        name="harian-klasemen",
        description="Lihat siapa saja yang menyelesaikan Wordle Harian hari ini & top streak server.",
    )
    @app_commands.guild_only()
    async def harian_klasemen(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Perintah ini hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild.id
        today_str = get_today_date_str(self.bot.tz_offset_hours)

        today_rows = self.bot.db.get_daily_today_board(guild_id, today_str, limit=10)
        streak_rows = self.bot.db.get_daily_streak_leaderboard(guild_id, today_str, limit=10)

        embed = discord.Embed(
            title=f"📅 Klasemen Wordle Harian — {interaction.guild.name}",
            description=f"🗓️ Tanggal: `{today_str}`",
            color=discord.Color.gold(),
        )

        if today_rows:
            today_lines: list[str] = []
            for idx, row in enumerate(today_rows, start=1):
                badge = MEDALS.get(idx, f"`#{idx}`")
                if row["solved"]:
                    hint_tag = " • 💡" if int(row["hints_used"]) > 0 else ""
                    time_txt = (
                        f" • ⚡ `{row['solve_time']:.2f}d`"
                        if row["solve_time"] is not None
                        else ""
                    )
                    today_lines.append(
                        f"{badge} <@{row['user_id']}> — **{row['attempts']}/{MAX_ATTEMPTS}**{time_txt}{hint_tag}"
                    )
                else:
                    today_lines.append(
                        f"{badge} <@{row['user_id']}> — `X/{MAX_ATTEMPTS}`"
                    )
            embed.add_field(
                name="Hasil Hari Ini",
                value="\n".join(today_lines),
                inline=False,
            )
        else:
            embed.add_field(
                name="Hasil Hari Ini",
                value="_Belum ada yang menyelesaikan `/harian` hari ini. Jadilah yang pertama!_",
                inline=False,
            )

        if streak_rows:
            streak_lines: list[str] = []
            for idx, row in enumerate(streak_rows, start=1):
                badge = MEDALS.get(idx, f"`#{idx}`")
                streak_lines.append(
                    f"{badge} <@{row['user_id']}> — 🔥 **{row['active_streak']} hari** "
                    f"(Terbaik: `{row['best_streak']}` • Selesai: `{row['total_solved']}/{row['total_played']}`)"
                )
            embed.add_field(
                name="🔥 Top Streak Harian",
                value="\n".join(streak_lines),
                inline=False,
            )

        embed.set_footer(text="Mainkan puzzle bersama hari ini dengan /harian!")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DailyCog(bot))
