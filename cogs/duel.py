import asyncio
from collections import deque
import logging
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from game.duel import DuelSession, PlayerProgress
from game.wordle import (
    DEFAULT_TIME_LIMIT_SECONDS,
    HINT_MIN_GUESSES,
    HINT_PENALTY,
    MAX_ATTEMPTS,
    evaluate_guess,
    is_winning_tiles,
    normalize_word,
)

logger = logging.getLogger("discord.bot.duel")

ROUND_TRANSITION_SECONDS = 5

ROUND_CHOICES = [
    app_commands.Choice(name="1 Ronde (Cepat)", value=1),
    app_commands.Choice(name="Best of 3 (2 menang)", value=3),
    app_commands.Choice(name="Best of 5 (3 menang)", value=5),
]


def _blank_slots(length: int) -> str:
    return " ".join("_" for _ in range(length))


def _format_rounds_label(total_rounds: int) -> str:
    if total_rounds == 1:
        return "1 Ronde"
    return f"Best of {total_rounds} ({(total_rounds // 2) + 1} menang)"


def _format_breakdown(breakdown: Optional[dict[str, int]]) -> str:
    if not breakdown:
        return ""
    parts = [
        f"`{breakdown['base']} menang`",
        f"`+{breakdown['attempt_bonus']} percobaan`",
        f"`+{breakdown['speed_bonus']} kecepatan`",
    ]
    if breakdown.get("hint_penalty", 0) > 0:
        parts.append(f"`-{breakdown['hint_penalty']} hint`")
    if breakdown.get("series_bonus", 0) > 0:
        parts.append(f"`+{breakdown['series_bonus']} seri`")
    return " (" + " ".join(parts) + ")"


def _build_live_duel_embed(session: DuelSession) -> discord.Embed:
    p1_score = session.series_scores[session.challenger_id]
    p2_score = session.series_scores[session.opponent_id]

    if session.is_series:
        title = (
            f"⚔️ Duel Wordle — Ronde {session.current_round}/{session.total_rounds} "
            f"({session.matkul})"
        )
        series_line = (
            f"📊 **Skor Seri (Bo{session.total_rounds}):** "
            f"<@{session.challenger_id}> **{p1_score} – {p2_score}** <@{session.opponent_id}>\n\n"
        )
    else:
        title = f"⚔️ Duel Wordle Matkul — {session.matkul}"
        series_line = ""

    embed = discord.Embed(
        title=title,
        description=(
            f"{series_line}"
            f"**Clue Soal:**\n> {session.clue}\n\n"
            f"📏 Panjang jawaban: **{session.word_length} huruf** (`{_blank_slots(session.word_length)}`)\n"
            f"⏱️ Batas waktu berakhir: <t:{session.ends_at_unix}:R>\n"
            "⚡ **Siapa paling cepat menebak benar memenangkan ronde ini!**"
        ),
        color=discord.Color.blurple(),
    )

    p1 = session.players[session.challenger_id]
    p2 = session.players[session.opponent_id]

    p1_name = f"Pemain 1 • Skor {p1_score}" if session.is_series else "Pemain 1"
    p2_name = f"Pemain 2 • Skor {p2_score}" if session.is_series else "Pemain 2"

    embed.add_field(
        name=p1_name,
        value=f"<@{session.challenger_id}>\n{p1.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.add_field(
        name=p2_name,
        value=f"<@{session.opponent_id}>\n{p2.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.set_footer(
        text=(
            f"Tebak Kata (rahasia) • Hint terbuka setelah {HINT_MIN_GUESSES} tebakan "
            f"(-{HINT_PENALTY} poin) | 🟩 Benar • 🟨 Salah posisi • ⬛ Tidak ada"
        )
    )
    return embed


def _build_round_intermission_embed(
    session: DuelSession,
    awarded_points: dict[int, int],
) -> discord.Embed:
    p1_score = session.series_scores[session.challenger_id]
    p2_score = session.series_scores[session.opponent_id]

    if session.round_winner_id is not None:
        winner = session.players[session.round_winner_id]
        pts = awarded_points.get(session.round_winner_id, 0)
        headline = (
            f"🏆 **Pemenang Ronde {session.current_round}: <@{session.round_winner_id}>**\n"
            f"Selesai dalam **`{(winner.solve_time or 0.0):.2f} detik`** "
            f"({winner.attempts_used}/{session.max_attempts} percobaan) • **+{pts} poin**"
            f"{_format_breakdown(session.points_breakdown)}"
        )
        color = discord.Color.green()
    else:
        reason = (
            "Waktu habis sebelum ada yang menebak benar."
            if session.finish_reason == "timeout"
            else "Kedua pemain kehabisan percobaan."
        )
        headline = f"🤝 **Ronde {session.current_round} Seri!**\n{reason}"
        color = discord.Color.light_grey()

    explanation_block = (
        f"\n📖 **Penjelasan:** {session.explanation}" if session.explanation else ""
    )

    embed = discord.Embed(
        title=f"🔔 Hasil Ronde {session.current_round}/{session.total_rounds} — {session.matkul}",
        description=(
            f"{headline}\n\n"
            f"📊 **Skor Sementara:** <@{session.challenger_id}> **{p1_score} – {p2_score}** "
            f"<@{session.opponent_id}>\n"
            f"✅ **Jawaban Benar:** `{session.answer}`"
            f"{explanation_block}\n\n"
            f"⏳ **Ronde {session.current_round + 1}/{session.total_rounds} dimulai dalam "
            f"{ROUND_TRANSITION_SECONDS} detik...**"
        ),
        color=color,
    )

    p1 = session.players[session.challenger_id]
    p2 = session.players[session.opponent_id]
    embed.add_field(
        name=f"Pemain 1 (+{awarded_points.get(session.challenger_id, 0)} poin)",
        value=f"<@{session.challenger_id}>\n{p1.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.add_field(
        name=f"Pemain 2 (+{awarded_points.get(session.opponent_id, 0)} poin)",
        value=f"<@{session.opponent_id}>\n{p2.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    return embed


def _build_finished_duel_embed(
    session: DuelSession,
    awarded_points: dict[int, int],
) -> discord.Embed:
    p1_score = session.series_scores[session.challenger_id]
    p2_score = session.series_scores[session.opponent_id]
    p1_total_pts = session.series_points.get(session.challenger_id, 0)
    p2_total_pts = session.series_points.get(session.opponent_id, 0)

    if session.winner_id is not None:
        color = discord.Color.gold()
        if session.is_series:
            winner_total_pts = session.series_points.get(session.winner_id, 0)
            if session.finish_reason == "forfeit":
                detail = "(lawan menyerah)"
            else:
                detail = f"dengan skor **{p1_score} – {p2_score}**!"
            headline = (
                f"🏆 **Juara Seri Bo{session.total_rounds}: <@{session.winner_id}>** {detail}\n"
                f"🎯 Total Poin Seri: **+{winner_total_pts}**"
            )
        else:
            winner = session.players[session.winner_id]
            pts = awarded_points.get(session.winner_id, 0)
            if session.finish_reason == "solved" and winner.solve_time is not None:
                headline = (
                    f"🏆 **Pemenang: <@{session.winner_id}>**\n"
                    f"Menjawab benar dalam **`{winner.solve_time:.2f} detik`** "
                    f"({winner.attempts_used}/{session.max_attempts} percobaan)!\n"
                    f"🎯 Poin: **+{pts}**{_format_breakdown(session.points_breakdown)}"
                )
            else:
                headline = (
                    f"🏆 **Pemenang: <@{session.winner_id}>** (lawan menyerah)\n"
                    f"🎯 Poin: **+{pts}**"
                )
    else:
        color = discord.Color.light_grey()
        if session.is_series:
            headline = (
                f"🤝 **Hasil Seri Bo{session.total_rounds}: Imbang ({p1_score} – {p2_score})!**"
            )
        else:
            reason_text = (
                "Waktu habis sebelum ada yang menjawab benar."
                if session.finish_reason == "timeout"
                else "Kedua pemain kehabisan kesempatan menebak."
            )
            headline = f"🤝 **Hasil: Seri!**\n{reason_text}"

    explanation_block = (
        f"\n📖 **Penjelasan:** {session.explanation}" if session.explanation else ""
    )

    title = (
        f"🏁 Seri Bo{session.total_rounds} Selesai!"
        if session.is_series
        else f"🏁 Duel Selesai — {session.matkul}"
    )

    embed = discord.Embed(
        title=title,
        description=(
            f"{headline}\n\n"
            f"**Clue Ronde Terakhir ({session.matkul}):** {session.clue}\n"
            f"✅ **Jawaban Benar:** `{session.answer}`"
            f"{explanation_block}"
        ),
        color=color,
    )

    if session.is_series and session.round_history:
        history_lines: list[str] = []
        for item in session.round_history:
            if item["winner_id"] is not None:
                if item["finish_reason"] == "solved" and item["solve_time"] is not None:
                    outcome = f"🏆 <@{item['winner_id']}> (`{item['solve_time']:.2f}d`, {item['attempts']}/6)"
                else:
                    outcome = f"🏆 <@{item['winner_id']}> (menyerah)"
            else:
                outcome = "🤝 Seri"
            history_lines.append(
                f"• **R{item['round']}** ({item['matkul']}) — `{item['answer']}` • {outcome}"
            )
        embed.add_field(
            name="Ringkasan Ronde",
            value="\n".join(history_lines),
            inline=False,
        )

    p1 = session.players[session.challenger_id]
    p2 = session.players[session.opponent_id]
    embed.add_field(
        name=f"Pemain 1 (+{p1_total_pts} poin)",
        value=f"<@{session.challenger_id}>\n{p1.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.add_field(
        name=f"Pemain 2 (+{p2_total_pts} poin)",
        value=f"<@{session.opponent_id}>\n{p2.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.set_footer(
        text="Klik 'Main Lagi' untuk rematch instan | Cek klasemen dengan /leaderboard"
    )
    return embed


def _build_private_board_embed(
    session: DuelSession,
    user_id: int,
    headline: Optional[str] = None,
) -> discord.Embed:
    player = session.players[user_id]
    prefix = f"{headline}\n\n" if headline else ""
    round_tag = (
        f" (Ronde {session.current_round}/{session.total_rounds})" if session.is_series else ""
    )
    embed = discord.Embed(
        title=f"🔒 Papan Rahasia Kamu{round_tag} — {session.matkul}",
        description=(
            f"{prefix}"
            f"**Clue:** {session.clue}\n"
            f"📏 Panjang kata: **{session.word_length} huruf**\n\n"
            f"{player.render_private_board(session.max_attempts, session.word_length)}"
        ),
        color=discord.Color.green() if player.solved else discord.Color.dark_teal(),
    )
    embed.set_footer(text="Hanya kamu yang bisa melihat pesan ini.")
    return embed


class GuessModal(discord.ui.Modal):
    """Modal popup so each player can submit guesses privately."""

    def __init__(self, duel_view: "DuelView", session: DuelSession) -> None:
        super().__init__(title=f"Tebak Istilah ({session.word_length} Huruf)")
        self.duel_view = duel_view
        self.session = session
        self.expected_round = session.current_round
        self.guess_input = discord.ui.TextInput(
            label=f"Masukkan jawaban ({session.word_length} huruf, A-Z)",
            placeholder=f"Contoh: {'A' * session.word_length}",
            min_length=session.word_length,
            max_length=session.word_length,
            required=True,
        )
        self.add_item(self.guess_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        awarded_points: dict[int, int] = {}
        rematch_view: Optional[RematchView] = None
        should_start_next_round = False

        async with self.session.lock:
            if self.session.current_round != self.expected_round:
                await interaction.response.send_message(
                    "Ronde sebelumnya sudah berakhir. Klik **Tebak Kata** lagi untuk ronde aktif!",
                    ephemeral=True,
                )
                return

            result = self.session.submit_guess(interaction.user.id, self.guess_input.value)
            if not result.ok:
                await interaction.response.send_message(
                    f"❌ {result.error}",
                    ephemeral=True,
                )
                return

            if result.solved:
                if result.match_finished:
                    headline = "🎉 **BENAR! Kamu memenangkan duel ini!**"
                else:
                    headline = f"🎉 **BENAR! Kamu memenangkan Ronde {self.session.current_round}!**"
            elif result.player_exhausted:
                headline = "❌ Kesempatan menebakmu habis! Menunggu hasil lawan..."
            else:
                headline = f"Tebakan `{result.guess}` tercatat!"

            private_embed = _build_private_board_embed(
                self.session,
                interaction.user.id,
                headline=headline,
            )

            if result.match_finished:
                awarded_points = self.duel_view.record_round_locked()
                rematch_view = self.duel_view.finalize_series_locked()
                public_embed = _build_finished_duel_embed(self.session, awarded_points)
            elif result.round_finished:
                awarded_points = self.duel_view.record_round_locked()
                self.duel_view.set_buttons_disabled(True)
                public_embed = _build_round_intermission_embed(self.session, awarded_points)
                should_start_next_round = True
            else:
                public_embed = _build_live_duel_embed(self.session)

        await interaction.response.send_message(embed=private_embed, ephemeral=True)

        if result.match_finished:
            await self.duel_view.update_public_message(public_embed, view=rematch_view)
            await self.duel_view.announce_result(awarded_points)
        elif should_start_next_round:
            await self.duel_view.update_public_message(public_embed)
            self.duel_view.schedule_next_round()
        else:
            await self.duel_view.update_public_message(public_embed)


class RematchView(discord.ui.View):
    """One-click mutual rematch button attached to finished duel embeds."""

    def __init__(self, cog: "DuelCog", session: DuelSession) -> None:
        super().__init__(timeout=120.0)
        self.cog = cog
        self.guild_id = session.guild_id
        self.challenger_id = session.challenger_id
        self.opponent_id = session.opponent_id
        self.selected_matkul = session.selected_matkul
        self.total_rounds = session.total_rounds
        self.time_limit = session.time_limit
        self.used_question_ids = set(session.used_question_ids)
        self.ready_users: set[int] = set()
        self.message: Optional[discord.Message] = None
        self.resolved = False

    def _disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    async def on_timeout(self) -> None:
        if self.resolved:
            return
        self.resolved = True
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Main Lagi", emoji="🔁", style=discord.ButtonStyle.success)
    async def rematch_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        participants = {self.challenger_id, self.opponent_id}
        if interaction.user.id not in participants:
            await interaction.response.send_message(
                "Hanya peserta duel tadi yang bisa klik **Main Lagi**. Mulai duel baru dengan `/duel` atau `/cari-lawan`!",
                ephemeral=True,
            )
            return

        if self.resolved:
            await interaction.response.send_message(
                "Tombol rematch ini sudah tidak aktif.",
                ephemeral=True,
            )
            return

        if interaction.user.id in self.ready_users:
            other_id = (
                self.opponent_id
                if interaction.user.id == self.challenger_id
                else self.challenger_id
            )
            await interaction.response.send_message(
                f"Kamu sudah siap rematch! Menunggu <@{other_id}> menekan **Terima Rematch (1/2)**.",
                ephemeral=True,
            )
            return

        other_id = (
            self.opponent_id
            if interaction.user.id == self.challenger_id
            else self.challenger_id
        )

        if self.cog.is_user_busy(self.guild_id, interaction.user.id):
            await interaction.response.send_message(
                "Kamu sedang berada di duel atau lobby lain!",
                ephemeral=True,
            )
            return

        if self.cog.is_user_busy(self.guild_id, other_id):
            await interaction.response.send_message(
                f"<@{other_id}> sedang berada di duel atau lobby lain saat ini.",
                ephemeral=True,
            )
            return

        self.ready_users.add(interaction.user.id)

        if len(self.ready_users) == 1:
            button.label = "Terima Rematch (1/2)"
            await interaction.response.edit_message(view=self)
            await interaction.followup.send(
                f"🔁 <@{interaction.user.id}> mengajak **Main Lagi**! "
                f"<@{other_id}>, klik tombol **Terima Rematch (1/2)** di atas!"
            )
            return

        # Both players agreed -> launch fresh rematch right below in channel
        channel = interaction.channel
        if channel is None:
            await interaction.response.send_message(
                "Tidak bisa memulai rematch di channel ini.",
                ephemeral=True,
            )
            return

        question = self.cog.pick_question(
            guild_id=self.guild_id,
            matkul=self.selected_matkul,
            extra_exclude=self.used_question_ids,
        )
        if question is None:
            self.resolved = True
            self._disable_all()
            self.stop()
            await interaction.response.edit_message(view=self)
            await interaction.followup.send(
                "❌ Tidak ada soal tersedia untuk memulai rematch.",
                ephemeral=True,
            )
            return

        self.resolved = True
        button.label = "Rematch Dimulai!"
        self._disable_all()
        self.stop()
        self.cog.reserve_players(self.guild_id, self.challenger_id, self.opponent_id)

        new_session = DuelSession(
            guild_id=self.guild_id,
            channel_id=interaction.channel_id or 0,
            challenger_id=self.challenger_id,
            opponent_id=self.opponent_id,
            question=question,
            max_attempts=MAX_ATTEMPTS,
            time_limit=self.time_limit,
            total_rounds=self.total_rounds,
            selected_matkul=self.selected_matkul,
        )
        new_view = DuelView(self.cog, new_session)

        try:
            await interaction.response.edit_message(view=self)
            msg = await channel.send(
                content=(
                    f"🔁 Rematch dimulai! <@{self.challenger_id}> vs <@{self.opponent_id}> "
                    f"({_format_rounds_label(self.total_rounds)})"
                ),
                embed=_build_live_duel_embed(new_session),
                view=new_view,
            )
        except Exception:
            new_view.stop()
            self.cog.release_players(self.guild_id, self.challenger_id, self.opponent_id)
            raise

        new_view.message = msg
        new_view.start_round_timer()


class DuelView(discord.ui.View):
    """Interactive controls attached to an active 1v1 duel message."""

    def __init__(self, cog: "DuelCog", session: DuelSession) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.session = session
        self.message: Optional[discord.Message] = None
        self.timeout_task: Optional[asyncio.Task[None]] = None
        self.next_round_task: Optional[asyncio.Task[None]] = None
        self._series_finalized = False

    def set_buttons_disabled(self, disabled: bool) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = disabled

    def start_round_timer(self) -> None:
        self._cancel_timeout_task()
        self.timeout_task = asyncio.create_task(
            self.cog.watch_duel_timeout(self.session, self, self.session.current_round)
        )

    def schedule_next_round(self) -> None:
        self.next_round_task = asyncio.create_task(
            self.cog.advance_next_round(self.session, self)
        )

    def _cancel_timeout_task(self) -> None:
        if self.timeout_task and not self.timeout_task.done():
            if self.timeout_task is not asyncio.current_task():
                self.timeout_task.cancel()

    def _cancel_next_round_task(self) -> None:
        if self.next_round_task and not self.next_round_task.done():
            if self.next_round_task is not asyncio.current_task():
                self.next_round_task.cancel()

    def record_round_locked(self) -> dict[int, int]:
        """Persist current round to SQLite and cancel round timer. Call under session.lock."""
        self._cancel_timeout_task()
        awarded = self.cog.bot.db.record_duel(self.session)
        self.session.record_round_summary(awarded)
        return awarded

    def finalize_series_locked(self) -> Optional[RematchView]:
        """Finish entire duel/series, release players, and return RematchView. Call under session.lock."""
        if self._series_finalized:
            return None
        self._series_finalized = True
        self.set_buttons_disabled(True)
        self.stop()
        self._cancel_timeout_task()
        self._cancel_next_round_task()

        self.cog.release_players(
            self.session.guild_id,
            self.session.challenger_id,
            self.session.opponent_id,
        )

        rematch_view = RematchView(self.cog, self.session)
        rematch_view.message = self.message
        return rematch_view

    async def update_public_message(
        self,
        embed: discord.Embed,
        view: Optional[discord.ui.View] = None,
    ) -> None:
        if self.message is None:
            return
        try:
            await self.message.edit(content=None, embed=embed, view=view or self)
        except discord.HTTPException as exc:
            logger.warning("Failed to edit duel message: %s", exc)

    async def announce_result(self, awarded_points: dict[int, int]) -> None:
        if self.message is None:
            return
        try:
            if self.session.is_series:
                p1_s = self.session.series_scores[self.session.challenger_id]
                p2_s = self.session.series_scores[self.session.opponent_id]
                if self.session.winner_id is not None:
                    total_pts = self.session.series_points.get(self.session.winner_id, 0)
                    summary = (
                        f"🏆 <@{self.session.winner_id}> memenangkan seri "
                        f"**Best of {self.session.total_rounds}** ({p1_s}–{p2_s})! "
                        f"Total poin seri: **+{total_pts}**"
                    )
                else:
                    summary = (
                        f"🤝 Seri **Best of {self.session.total_rounds}** antara "
                        f"<@{self.session.challenger_id}> dan <@{self.session.opponent_id}> "
                        f"berakhir imbang ({p1_s}–{p2_s})!"
                    )
            elif self.session.winner_id is not None:
                pts = awarded_points.get(self.session.winner_id, 0)
                winner_prog = self.session.players[self.session.winner_id]
                if self.session.finish_reason == "solved" and winner_prog.solve_time is not None:
                    summary = (
                        f"🏆 <@{self.session.winner_id}> menang duel **{self.session.matkul}** "
                        f"dalam `{winner_prog.solve_time:.2f} detik`! "
                        f"Jawaban: `{self.session.answer}` (**+{pts} poin**)"
                    )
                else:
                    summary = (
                        f"🏆 <@{self.session.winner_id}> menang duel **{self.session.matkul}** "
                        f"(lawan menyerah)! Jawaban: `{self.session.answer}` (**+{pts} poin**)"
                    )
            else:
                summary = (
                    f"🤝 Duel **{self.session.matkul}** antara <@{self.session.challenger_id}> "
                    f"dan <@{self.session.opponent_id}> berakhir **seri**! "
                    f"Jawaban: `{self.session.answer}`"
                )
            await self.message.channel.send(summary)
        except discord.HTTPException as exc:
            logger.warning("Failed to send duel result announcement: %s", exc)

    @discord.ui.button(label="Tebak Kata", emoji="✍️", style=discord.ButtonStyle.primary)
    async def guess_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if not self.session.is_participant(interaction.user.id):
            await interaction.response.send_message(
                "Kamu bukan peserta duel ini. Mulai duel sendiri dengan `/duel` atau `/cari-lawan`!",
                ephemeral=True,
            )
            return

        if self.session.finished or self.session.round_finished:
            await interaction.response.send_message(
                "Ronde ini sudah berakhir. Tunggu ronde berikutnya atau klik Main Lagi!",
                ephemeral=True,
            )
            return

        player = self.session.players[interaction.user.id]
        if player.is_done(self.session.max_attempts):
            await interaction.response.send_message(
                "Kesempatan menebak kamu sudah habis di ronde ini. Tunggu hasil lawan atau waktu habis.",
                ephemeral=True,
            )
            return

        await interaction.response.send_modal(GuessModal(self, self.session))

    @discord.ui.button(label="Papan Saya", emoji="👀", style=discord.ButtonStyle.secondary)
    async def board_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if not self.session.is_participant(interaction.user.id):
            await interaction.response.send_message(
                "Hanya peserta duel yang punya papan rahasia.",
                ephemeral=True,
            )
            return

        embed = _build_private_board_embed(self.session, interaction.user.id)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Hint", emoji="💡", style=discord.ButtonStyle.secondary)
    async def hint_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if not self.session.is_participant(interaction.user.id):
            await interaction.response.send_message(
                "Hanya peserta duel yang bisa meminta hint.",
                ephemeral=True,
            )
            return

        async with self.session.lock:
            hint_res = self.session.request_hint(interaction.user.id)
            if not hint_res.ok:
                await interaction.response.send_message(f"💡 {hint_res.error}", ephemeral=True)
                return

            headline = (
                f"💡 **Hint Terbuka (-{HINT_PENALTY} poin jika menang ronde ini):** "
                f"Huruf ke-**{(hint_res.position or 0) + 1}** adalah **`{hint_res.letter}`** "
                f"(`{hint_res.pattern}`)"
            )
            private_embed = _build_private_board_embed(
                self.session,
                interaction.user.id,
                headline=headline,
            )
            public_embed = _build_live_duel_embed(self.session)

        await interaction.response.send_message(embed=private_embed, ephemeral=True)
        await self.update_public_message(public_embed)

    @discord.ui.button(label="Menyerah", emoji="🏳️", style=discord.ButtonStyle.danger)
    async def forfeit_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if not self.session.is_participant(interaction.user.id):
            await interaction.response.send_message(
                "Hanya peserta duel yang bisa menyerah.",
                ephemeral=True,
            )
            return

        async with self.session.lock:
            if not self.session.forfeit(interaction.user.id):
                await interaction.response.send_message(
                    "Ronde atau duel ini sudah berakhir.",
                    ephemeral=True,
                )
                return
            awarded_points = self.record_round_locked()
            rematch_view = self.finalize_series_locked()
            public_embed = _build_finished_duel_embed(self.session, awarded_points)

        await interaction.response.send_message(
            f"🏳️ Kamu menyerah. Jawaban ronde ini adalah `{self.session.answer}`.",
            ephemeral=True,
        )
        await self.update_public_message(public_embed, view=rematch_view)
        await self.announce_result(awarded_points)


class ChallengeView(discord.ui.View):
    """Accept / Decline / Cancel buttons before a direct 1v1 duel starts."""

    def __init__(
        self,
        cog: "DuelCog",
        guild_id: int,
        challenger: discord.Member,
        opponent: discord.Member,
        matkul: Optional[str],
        total_rounds: int,
        time_limit: int,
    ) -> None:
        super().__init__(timeout=60.0)
        self.cog = cog
        self.guild_id = guild_id
        self.challenger = challenger
        self.opponent = opponent
        self.matkul = matkul
        self.total_rounds = total_rounds
        self.time_limit = time_limit
        self.message: Optional[discord.Message] = None
        self.resolved = False

    def _disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    async def on_timeout(self) -> None:
        if self.resolved:
            return
        self.resolved = True
        self._disable_all()
        self.cog.release_players(self.guild_id, self.challenger.id, self.opponent.id)

        if self.message is not None:
            embed = discord.Embed(
                title="⏳ Tantangan Duel Kedaluwarsa",
                description=(
                    f"{self.opponent.mention} tidak merespons tantangan dari "
                    f"{self.challenger.mention} dalam 60 detik."
                ),
                color=discord.Color.light_grey(),
            )
            try:
                await self.message.edit(content=None, embed=embed, view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Terima Duel", emoji="⚔️", style=discord.ButtonStyle.success)
    async def accept_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.opponent.id:
            await interaction.response.send_message(
                f"Hanya {self.opponent.mention} yang bisa menerima tantangan ini.",
                ephemeral=True,
            )
            return

        if self.resolved:
            await interaction.response.send_message(
                "Tantangan ini sudah tidak aktif.",
                ephemeral=True,
            )
            return

        question = self.cog.pick_question(guild_id=self.guild_id, matkul=self.matkul)
        if question is None:
            self.resolved = True
            self._disable_all()
            self.stop()
            self.cog.release_players(self.guild_id, self.challenger.id, self.opponent.id)
            await interaction.response.edit_message(
                content=None,
                embed=discord.Embed(
                    title="❌ Soal Tidak Tersedia",
                    description="Tidak ada soal ditemukan untuk matkul tersebut.",
                    color=discord.Color.red(),
                ),
                view=self,
            )
            return

        self.resolved = True
        self.stop()

        session = DuelSession(
            guild_id=self.guild_id,
            channel_id=interaction.channel_id or 0,
            challenger_id=self.challenger.id,
            opponent_id=self.opponent.id,
            question=question,
            max_attempts=MAX_ATTEMPTS,
            time_limit=self.time_limit,
            total_rounds=self.total_rounds,
            selected_matkul=self.matkul,
        )
        duel_view = DuelView(self.cog, session)
        duel_view.message = interaction.message

        live_embed = _build_live_duel_embed(session)
        try:
            await interaction.response.edit_message(
                content=(
                    f"🔔 Duel dimulai! {self.challenger.mention} vs {self.opponent.mention} "
                    f"({_format_rounds_label(self.total_rounds)})"
                ),
                embed=live_embed,
                view=duel_view,
            )
        except discord.HTTPException:
            duel_view.stop()
            self.cog.release_players(self.guild_id, self.challenger.id, self.opponent.id)
            raise

        duel_view.start_round_timer()

    @discord.ui.button(label="Tolak", emoji="❌", style=discord.ButtonStyle.danger)
    async def decline_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.opponent.id:
            await interaction.response.send_message(
                f"Hanya {self.opponent.mention} yang bisa menolak tantangan ini.",
                ephemeral=True,
            )
            return

        if self.resolved:
            await interaction.response.send_message("Tantangan ini sudah selesai.", ephemeral=True)
            return

        self.resolved = True
        self._disable_all()
        self.stop()
        self.cog.release_players(self.guild_id, self.challenger.id, self.opponent.id)

        embed = discord.Embed(
            title="❌ Tantangan Ditolak",
            description=f"{self.opponent.mention} menolak tantangan duel dari {self.challenger.mention}.",
            color=discord.Color.red(),
        )
        await interaction.response.edit_message(content=None, embed=embed, view=self)

    @discord.ui.button(label="Batal", style=discord.ButtonStyle.secondary)
    async def cancel_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.challenger.id:
            await interaction.response.send_message(
                f"Hanya penantang ({self.challenger.mention}) yang bisa membatalkan.",
                ephemeral=True,
            )
            return

        if self.resolved:
            await interaction.response.send_message("Tantangan ini sudah selesai.", ephemeral=True)
            return

        self.resolved = True
        self._disable_all()
        self.stop()
        self.cog.release_players(self.guild_id, self.challenger.id, self.opponent.id)

        embed = discord.Embed(
            title="🚫 Tantangan Dibatalkan",
            description=f"{self.challenger.mention} membatalkan tantangan duel.",
            color=discord.Color.light_grey(),
        )
        await interaction.response.edit_message(content=None, embed=embed, view=self)


class OpenLobbyView(discord.ui.View):
    """Open channel duel lobby that any server member can join."""

    def __init__(
        self,
        cog: "DuelCog",
        guild_id: int,
        host: discord.Member,
        matkul: Optional[str],
        total_rounds: int,
        time_limit: int,
    ) -> None:
        super().__init__(timeout=180.0)
        self.cog = cog
        self.guild_id = guild_id
        self.host = host
        self.matkul = matkul
        self.total_rounds = total_rounds
        self.time_limit = time_limit
        self.message: Optional[discord.Message] = None
        self.resolved = False

    def _disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    async def on_timeout(self) -> None:
        if self.resolved:
            return
        self.resolved = True
        self._disable_all()
        self.cog.release_players(self.guild_id, self.host.id)

        if self.message is not None:
            embed = discord.Embed(
                title="⏳ Lobby Duel Ditutup",
                description=(
                    f"Tidak ada lawan yang bergabung ke lobby {self.host.mention} dalam 3 menit."
                ),
                color=discord.Color.light_grey(),
            )
            try:
                await self.message.edit(content=None, embed=embed, view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Gabung Duel", emoji="⚔️", style=discord.ButtonStyle.success)
    async def join_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if self.resolved:
            await interaction.response.send_message(
                "Lobby ini sudah diambil pemain lain atau sudah ditutup.",
                ephemeral=True,
            )
            return

        if interaction.user.id == self.host.id:
            await interaction.response.send_message(
                "Kamu pembuat lobby ini! Tunggu member lain klik **Gabung Duel**.",
                ephemeral=True,
            )
            return

        if interaction.user.bot:
            await interaction.response.send_message("Bot tidak bisa bergabung ke duel.", ephemeral=True)
            return

        if self.cog.is_user_busy(self.guild_id, interaction.user.id):
            await interaction.response.send_message(
                "Kamu sedang berada di duel atau lobby lain!",
                ephemeral=True,
            )
            return

        question = self.cog.pick_question(guild_id=self.guild_id, matkul=self.matkul)
        if question is None:
            self.resolved = True
            self._disable_all()
            self.stop()
            self.cog.release_players(self.guild_id, self.host.id)
            await interaction.response.edit_message(
                content=None,
                embed=discord.Embed(
                    title="❌ Soal Tidak Tersedia",
                    description="Tidak ada soal ditemukan untuk matkul tersebut.",
                    color=discord.Color.red(),
                ),
                view=self,
            )
            return

        self.resolved = True
        self.stop()
        self.cog.reserve_players(self.guild_id, interaction.user.id)

        session = DuelSession(
            guild_id=self.guild_id,
            channel_id=interaction.channel_id or 0,
            challenger_id=self.host.id,
            opponent_id=interaction.user.id,
            question=question,
            max_attempts=MAX_ATTEMPTS,
            time_limit=self.time_limit,
            total_rounds=self.total_rounds,
            selected_matkul=self.matkul,
        )
        duel_view = DuelView(self.cog, session)
        duel_view.message = interaction.message

        live_embed = _build_live_duel_embed(session)
        try:
            await interaction.response.edit_message(
                content=(
                    f"🔔 Lawan ditemukan! {self.host.mention} vs {interaction.user.mention} "
                    f"({_format_rounds_label(self.total_rounds)})"
                ),
                embed=live_embed,
                view=duel_view,
            )
        except discord.HTTPException:
            duel_view.stop()
            self.cog.release_players(self.guild_id, self.host.id, interaction.user.id)
            raise

        duel_view.start_round_timer()

    @discord.ui.button(label="Tutup Lobby", emoji="🚫", style=discord.ButtonStyle.secondary)
    async def close_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.host.id:
            await interaction.response.send_message(
                f"Hanya pembuat lobby ({self.host.mention}) yang bisa menutup lobby ini.",
                ephemeral=True,
            )
            return

        if self.resolved:
            await interaction.response.send_message("Lobby sudah tidak aktif.", ephemeral=True)
            return

        self.resolved = True
        self._disable_all()
        self.stop()
        self.cog.release_players(self.guild_id, self.host.id)

        embed = discord.Embed(
            title="🚫 Lobby Ditutup",
            description=f"{self.host.mention} menutup lobby pencarian lawan.",
            color=discord.Color.light_grey(),
        )
        await interaction.response.edit_message(content=None, embed=embed, view=self)


class PracticeModal(discord.ui.Modal):
    """Modal for solo /latihan Wordle practice."""

    def __init__(self, view: "PracticeView") -> None:
        word_len = len(view.answer)
        super().__init__(title=f"Latihan Wordle ({word_len} Huruf)")
        self.practice_view = view
        self.guess_input = discord.ui.TextInput(
            label=f"Masukkan tebakan ({word_len} huruf, A-Z)",
            placeholder=f"Contoh: {'A' * word_len}",
            min_length=word_len,
            max_length=word_len,
            required=True,
        )
        self.add_item(self.guess_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        view = self.practice_view
        if view.finished:
            await interaction.response.send_message("Sesi latihan ini sudah selesai.", ephemeral=True)
            return

        guess = normalize_word(self.guess_input.value)
        if not (guess.isascii() and guess.isalpha()):
            await interaction.response.send_message(
                "❌ Tebakan hanya boleh berisi huruf A-Z tanpa spasi atau simbol.",
                ephemeral=True,
            )
            return

        if len(guess) != len(view.answer):
            await interaction.response.send_message(
                f"❌ Panjang tebakan harus **{len(view.answer)} huruf**.",
                ephemeral=True,
            )
            return

        if any(prev == guess for prev, _ in view.progress.guesses):
            await interaction.response.send_message(
                f"❌ Kamu sudah pernah menebak `{guess}`. Coba kata lain!",
                ephemeral=True,
            )
            return

        tiles = evaluate_guess(guess, view.answer)
        view.progress.guesses.append((guess, tiles))
        if is_winning_tiles(tiles):
            view.progress.solved = True
            view.progress.solve_time = max(0.01, time.monotonic() - view.started_at)
            view.finished = True
            view.disable_all()
            view.stop()
        elif view.progress.attempts_used >= MAX_ATTEMPTS:
            view.finished = True
            view.disable_all()
            view.stop()

        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class PracticeView(discord.ui.View):
    """Solo Wordle practice view (does not affect 1v1 leaderboard)."""

    def __init__(self, user_id: int, question: dict[str, Any]) -> None:
        super().__init__(timeout=180.0)
        self.user_id = user_id
        self.question = question
        self.answer = normalize_word(str(question["answer"]))
        self.progress = PlayerProgress(user_id=user_id)
        self.started_at = time.monotonic()
        self.finished = False

    def disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    def build_embed(self) -> discord.Embed:
        matkul = self.question["matkul"]
        clue = self.question["clue"]
        explanation = self.question.get("explanation") or ""

        if self.progress.solved and self.progress.solve_time is not None:
            status = (
                f"🎉 **Benar!** Terpecahkan dalam `{self.progress.solve_time:.2f} detik` "
                f"({self.progress.attempts_used}/{MAX_ATTEMPTS} percobaan).\n"
                f"✅ Jawaban: `{self.answer}`"
                + (f"\n📖 {explanation}" if explanation else "")
            )
            color = discord.Color.green()
        elif self.finished:
            status = (
                f"❌ **Sesi berakhir.** Jawaban yang benar: `{self.answer}`"
                + (f"\n📖 {explanation}" if explanation else "")
            )
            color = discord.Color.red()
        else:
            status = (
                f"📏 Panjang kata: **{len(self.answer)} huruf** (`{_blank_slots(len(self.answer))}`)\n"
                f"_Mode latihan tidak memengaruhi leaderboard 1v1. Hint terbuka setelah {HINT_MIN_GUESSES} tebakan._"
            )
            color = discord.Color.teal()

        embed = discord.Embed(
            title=f"🧠 Latihan Wordle — {matkul}",
            description=(
                f"**Clue:** {clue}\n\n"
                f"{status}\n\n"
                f"{self.progress.render_private_board(MAX_ATTEMPTS, len(self.answer))}"
            ),
            color=color,
        )
        embed.set_footer(text="Siap adu cepat? Tantang teman dengan /duel atau /cari-lawan!")
        return embed

    @discord.ui.button(label="Tebak Kata", emoji="✍️", style=discord.ButtonStyle.primary)
    async def guess_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Ini sesi latihan milik orang lain.", ephemeral=True)
            return
        await interaction.response.send_modal(PracticeModal(self))

    @discord.ui.button(label="Hint", emoji="💡", style=discord.ButtonStyle.secondary)
    async def hint_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Ini sesi latihan milik orang lain.", ephemeral=True)
            return
        hint_res = self.progress.request_hint(self.answer, MAX_ATTEMPTS)
        if not hint_res.ok:
            await interaction.response.send_message(f"💡 {hint_res.error}", ephemeral=True)
            return
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Menyerah", emoji="🏳️", style=discord.ButtonStyle.danger)
    async def give_up_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Ini sesi latihan milik orang lain.", ephemeral=True)
            return
        self.finished = True
        self.progress.forfeited = True
        self.disable_all()
        self.stop()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class DuelCog(commands.Cog):
    """1v1 Wordle Matkul speed duels, Best-of-N series, open lobbies, and solo practice."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self._busy_users: dict[int, set[int]] = {}
        self._recent_questions: dict[int, deque[int]] = {}

    def is_user_busy(self, guild_id: int, user_id: int) -> bool:
        return user_id in self._busy_users.get(guild_id, set())

    def reserve_players(self, guild_id: int, *user_ids: int) -> None:
        bucket = self._busy_users.setdefault(guild_id, set())
        bucket.update(user_ids)

    def release_players(self, guild_id: int, *user_ids: int) -> None:
        bucket = self._busy_users.get(guild_id)
        if not bucket:
            return
        for uid in user_ids:
            bucket.discard(uid)

    def pick_question(
        self,
        guild_id: Optional[int],
        matkul: Optional[str] = None,
        extra_exclude: Optional[set[int]] = None,
    ) -> Optional[dict[str, Any]]:
        """Pick a random question avoiding recently played IDs in this guild/series."""
        exclude: set[int] = set(extra_exclude) if extra_exclude else set()
        if guild_id is not None and guild_id in self._recent_questions:
            exclude.update(self._recent_questions[guild_id])

        # 1) Prefer unseen in both current series and recent guild history
        question = self.bot.question_bank.get_random_question(
            guild_id=guild_id,
            matkul=matkul,
            exclude_ids=exclude,
            allow_fallback=False,
        )
        # 2) Fall back to unseen in the current series only (never repeat mid-series if possible)
        if question is None and extra_exclude:
            question = self.bot.question_bank.get_random_question(
                guild_id=guild_id,
                matkul=matkul,
                exclude_ids=extra_exclude,
                allow_fallback=False,
            )
        # 3) Final fallback if the matkul pool is smaller than the match length
        if question is None:
            question = self.bot.question_bank.get_random_question(
                guild_id=guild_id,
                matkul=matkul,
                allow_fallback=True,
            )

        if question is not None and guild_id is not None and question.get("id") is not None:
            recent = self._recent_questions.setdefault(guild_id, deque(maxlen=15))
            q_id = int(question["id"])
            if q_id in recent:
                recent.remove(q_id)
            recent.append(q_id)

        return question

    async def watch_duel_timeout(
        self,
        session: DuelSession,
        duel_view: DuelView,
        expected_round: int,
    ) -> None:
        try:
            await asyncio.sleep(session.time_limit)
        except asyncio.CancelledError:
            return

        awarded_points: dict[int, int] = {}
        rematch_view: Optional[RematchView] = None
        should_start_next_round = False

        async with session.lock:
            if session.current_round != expected_round:
                return
            if not session.expire():
                return

            awarded_points = duel_view.record_round_locked()
            if session.finished:
                rematch_view = duel_view.finalize_series_locked()
                public_embed = _build_finished_duel_embed(session, awarded_points)
            else:
                duel_view.set_buttons_disabled(True)
                public_embed = _build_round_intermission_embed(session, awarded_points)
                should_start_next_round = True

        if session.finished:
            await duel_view.update_public_message(public_embed, view=rematch_view)
            await duel_view.announce_result(awarded_points)
        elif should_start_next_round:
            await duel_view.update_public_message(public_embed)
            duel_view.schedule_next_round()

    async def advance_next_round(
        self,
        session: DuelSession,
        duel_view: DuelView,
    ) -> None:
        try:
            await asyncio.sleep(ROUND_TRANSITION_SECONDS)
        except asyncio.CancelledError:
            return

        async with session.lock:
            if session.finished:
                return

            next_question = self.pick_question(
                guild_id=session.guild_id,
                matkul=session.selected_matkul,
                extra_exclude=session.used_question_ids,
            )
            if next_question is None:
                p1_s = session.series_scores[session.challenger_id]
                p2_s = session.series_scores[session.opponent_id]
                session.finished = True
                if p1_s > p2_s:
                    session.winner_id = session.challenger_id
                elif p2_s > p1_s:
                    session.winner_id = session.opponent_id
                else:
                    session.winner_id = None
                rematch_view = duel_view.finalize_series_locked()
                public_embed = _build_finished_duel_embed(session, {})
                await duel_view.update_public_message(public_embed, view=rematch_view)
                return

            session.start_next_round(next_question)
            duel_view.set_buttons_disabled(False)
            live_embed = _build_live_duel_embed(session)
            duel_view.start_round_timer()

        await duel_view.update_public_message(live_embed)

    async def _matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        matkul_list = self.bot.question_bank.list_matkul(guild_id=interaction.guild_id)
        query = current.strip().lower()
        choices = [
            app_commands.Choice(name=f"{name} ({count} soal)", value=name)
            for name, count in matkul_list
            if query in name.lower()
        ]
        return choices[:25]

    @app_commands.command(
        name="duel",
        description="Tantang teman duel 1v1 Wordle cepet-cepetan jawab soal matkul!",
    )
    @app_commands.describe(
        lawan="Member server yang ingin kamu tantang duel 1v1.",
        matkul="Pilih matkul tertentu (kosongkan untuk acak semua matkul).",
        ronde="Format duel: 1 Ronde, Best of 3, atau Best of 5 (default: 1 Ronde).",
        waktu="Batas waktu per ronde dalam detik (30–300, default 120 detik).",
    )
    @app_commands.choices(ronde=ROUND_CHOICES)
    @app_commands.guild_only()
    async def duel(
        self,
        interaction: discord.Interaction,
        lawan: discord.Member,
        matkul: Optional[str] = None,
        ronde: int = 1,
        waktu: app_commands.Range[int, 30, 300] = DEFAULT_TIME_LIMIT_SECONDS,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Perintah `/duel` hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild.id
        challenger = interaction.user

        if lawan.id == challenger.id:
            await interaction.response.send_message(
                "Kamu tidak bisa menantang diri sendiri! Gunakan `/latihan` atau `/harian` untuk bermain solo.",
                ephemeral=True,
            )
            return

        if lawan.bot:
            await interaction.response.send_message(
                "Kamu tidak bisa menantang bot. Pilih teman server untuk duel 1v1!",
                ephemeral=True,
            )
            return

        if self.is_user_busy(guild_id, challenger.id):
            await interaction.response.send_message(
                "Kamu masih punya tantangan, lobby, atau duel yang sedang berlangsung!",
                ephemeral=True,
            )
            return

        if self.is_user_busy(guild_id, lawan.id):
            await interaction.response.send_message(
                f"{lawan.mention} sedang berada di duel atau tantangan lain. Tunggu sebentar ya!",
                ephemeral=True,
            )
            return

        available = self.bot.question_bank.get_questions(guild_id=guild_id, matkul=matkul)
        if not available:
            if matkul:
                await interaction.response.send_message(
                    f"Belum ada soal untuk matkul **{matkul}**. Tambahkan dulu dengan `/tambahsoal`!",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Bank soal masih kosong. Tambahkan soal dulu dengan `/tambahsoal`!",
                    ephemeral=True,
                )
            return

        canonical_matkul = available[0]["matkul"] if matkul else None
        self.reserve_players(guild_id, challenger.id, lawan.id)

        challenge_view = ChallengeView(
            cog=self,
            guild_id=guild_id,
            challenger=challenger,
            opponent=lawan,
            matkul=canonical_matkul,
            total_rounds=int(ronde),
            time_limit=int(waktu),
        )

        matkul_label = canonical_matkul or "Acak (Semua Matkul)"
        embed = discord.Embed(
            title="⚔️ Tantangan Duel 1v1 Wordle Matkul!",
            description=(
                f"{challenger.mention} menantang {lawan.mention} adu cepat jawab soal matkul!\n\n"
                f"📚 **Matkul:** {matkul_label}\n"
                f"🏆 **Format:** {_format_rounds_label(int(ronde))}\n"
                f"⏱️ **Batas Waktu:** {waktu} detik / ronde\n"
                f"🎯 **Kesempatan:** {MAX_ATTEMPTS} tebakan per ronde\n\n"
                "Klik **Terima Duel** dalam 60 detik untuk mulai!"
            ),
            color=discord.Color.orange(),
        )

        try:
            await interaction.response.send_message(
                content=f"{lawan.mention}, kamu ditantang duel!",
                embed=embed,
                view=challenge_view,
            )
            challenge_view.message = await interaction.original_response()
        except Exception:
            challenge_view.stop()
            self.release_players(guild_id, challenger.id, lawan.id)
            raise

    @duel.autocomplete("matkul")
    async def duel_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)

    @app_commands.command(
        name="cari-lawan",
        description="Buka lobby duel 1v1 terbuka agar siapa saja di channel bisa klik Gabung!",
    )
    @app_commands.describe(
        matkul="Pilih matkul tertentu (kosongkan untuk acak semua matkul).",
        ronde="Format duel: 1 Ronde, Best of 3, atau Best of 5 (default: 1 Ronde).",
        waktu="Batas waktu per ronde dalam detik (30–300, default 120 detik).",
    )
    @app_commands.choices(ronde=ROUND_CHOICES)
    @app_commands.guild_only()
    async def cari_lawan(
        self,
        interaction: discord.Interaction,
        matkul: Optional[str] = None,
        ronde: int = 1,
        waktu: app_commands.Range[int, 30, 300] = DEFAULT_TIME_LIMIT_SECONDS,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Perintah `/cari-lawan` hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild.id
        host = interaction.user

        if self.is_user_busy(guild_id, host.id):
            await interaction.response.send_message(
                "Kamu masih punya tantangan, lobby, atau duel yang sedang berlangsung!",
                ephemeral=True,
            )
            return

        available = self.bot.question_bank.get_questions(guild_id=guild_id, matkul=matkul)
        if not available:
            if matkul:
                await interaction.response.send_message(
                    f"Belum ada soal untuk matkul **{matkul}**. Tambahkan dulu dengan `/tambahsoal`!",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Bank soal masih kosong. Tambahkan soal dulu dengan `/tambahsoal`!",
                    ephemeral=True,
                )
            return

        canonical_matkul = available[0]["matkul"] if matkul else None
        self.reserve_players(guild_id, host.id)

        lobby_view = OpenLobbyView(
            cog=self,
            guild_id=guild_id,
            host=host,
            matkul=canonical_matkul,
            total_rounds=int(ronde),
            time_limit=int(waktu),
        )

        expires_unix = int(time.time()) + 180
        matkul_label = canonical_matkul or "Acak (Semua Matkul)"
        embed = discord.Embed(
            title="📢 Lobby Duel Terbuka — Cari Lawan!",
            description=(
                f"{host.mention} sedang mencari lawan duel 1v1 Wordle Matkul!\n\n"
                f"📚 **Matkul:** {matkul_label}\n"
                f"🏆 **Format:** {_format_rounds_label(int(ronde))}\n"
                f"⏱️ **Batas Waktu:** {waktu} detik / ronde\n"
                f"⏳ **Lobby ditutup:** <t:{expires_unix}:R>\n\n"
                "Siapa pun yang siap, klik **⚔️ Gabung Duel** untuk langsung mulai!"
            ),
            color=discord.Color.green(),
        )

        try:
            await interaction.response.send_message(embed=embed, view=lobby_view)
            lobby_view.message = await interaction.original_response()
        except Exception:
            lobby_view.stop()
            self.release_players(guild_id, host.id)
            raise

    @cari_lawan.autocomplete("matkul")
    async def cari_lawan_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)

    @app_commands.command(
        name="latihan",
        description="Latihan solo tebak istilah matkul ala Wordle (tanpa pengaruh leaderboard).",
    )
    @app_commands.describe(matkul="Pilih matkul tertentu (kosongkan untuk acak).")
    async def latihan(
        self,
        interaction: discord.Interaction,
        matkul: Optional[str] = None,
    ) -> None:
        question = self.pick_question(guild_id=interaction.guild_id, matkul=matkul)
        if question is None:
            await interaction.response.send_message(
                "Tidak ada soal tersedia untuk pilihan tersebut. Cek dengan `/daftarsoal`.",
                ephemeral=True,
            )
            return

        view = PracticeView(user_id=interaction.user.id, question=question)
        await interaction.response.send_message(
            embed=view.build_embed(),
            view=view,
            ephemeral=True,
        )

    @latihan.autocomplete("matkul")
    async def latihan_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DuelCog(bot))
