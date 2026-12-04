import asyncio
import logging
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from game.duel import DuelSession, PlayerProgress
from game.wordle import (
    DEFAULT_TIME_LIMIT_SECONDS,
    MAX_ATTEMPTS,
    evaluate_guess,
    is_winning_tiles,
    normalize_word,
)

logger = logging.getLogger("discord.bot.duel")


def _blank_slots(length: int) -> str:
    return " ".join("_" for _ in range(length))


def _build_live_duel_embed(session: DuelSession) -> discord.Embed:
    embed = discord.Embed(
        title=f"⚔️ Duel Wordle Matkul — {session.matkul}",
        description=(
            f"**Clue Soal:**\n> {session.clue}\n\n"
            f"📏 Panjang jawaban: **{session.word_length} huruf** (`{_blank_slots(session.word_length)}`)\n"
            f"⏱️ Batas waktu berakhir: <t:{session.ends_at_unix}:R>\n"
            "⚡ **Siapa paling cepat menebak benar langsung menang!**"
        ),
        color=discord.Color.blurple(),
    )

    p1 = session.players[session.challenger_id]
    p2 = session.players[session.opponent_id]

    embed.add_field(
        name="Pemain 1",
        value=f"<@{session.challenger_id}>\n{p1.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.add_field(
        name="Pemain 2",
        value=f"<@{session.opponent_id}>\n{p2.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.set_footer(
        text="Klik 'Tebak Kata' untuk menebak secara rahasia | 🟩 Benar • 🟨 Salah posisi • ⬛ Tidak ada"
    )
    return embed


def _build_finished_duel_embed(
    session: DuelSession,
    awarded_points: dict[int, int],
) -> discord.Embed:
    if session.winner_id is not None:
        winner = session.players[session.winner_id]
        pts = awarded_points.get(session.winner_id, 0)
        color = discord.Color.gold()

        if session.finish_reason == "solved" and winner.solve_time is not None:
            breakdown_txt = ""
            if session.points_breakdown:
                b = session.points_breakdown
                breakdown_txt = (
                    f" (`{b['base']} menang` + `{b['attempt_bonus']} percobaan` "
                    f"+ `{b['speed_bonus']} kecepatan`)"
                )
            headline = (
                f"🏆 **Pemenang: <@{session.winner_id}>**\n"
                f"Menjawab benar dalam **`{winner.solve_time:.2f} detik`** "
                f"({winner.attempts_used}/{session.max_attempts} percobaan)!\n"
                f"🎯 Poin: **+{pts}**{breakdown_txt}"
            )
        else:
            headline = (
                f"🏆 **Pemenang: <@{session.winner_id}>** (lawan menyerah)\n"
                f"🎯 Poin: **+{pts}**"
            )
    else:
        color = discord.Color.light_grey()
        reason_text = (
            "Waktu habis sebelum ada yang menjawab benar."
            if session.finish_reason == "timeout"
            else "Kedua pemain kehabisan kesempatan menebak."
        )
        headline = f"🤝 **Hasil: Seri!**\n{reason_text}"

    explanation_block = (
        f"\n📖 **Penjelasan:** {session.explanation}" if session.explanation else ""
    )

    embed = discord.Embed(
        title=f"🏁 Duel Selesai — {session.matkul}",
        description=(
            f"{headline}\n\n"
            f"**Clue:** {session.clue}\n"
            f"✅ **Jawaban Benar:** `{session.answer}`"
            f"{explanation_block}"
        ),
        color=color,
    )

    p1 = session.players[session.challenger_id]
    p2 = session.players[session.opponent_id]
    p1_pts = awarded_points.get(session.challenger_id, 0)
    p2_pts = awarded_points.get(session.opponent_id, 0)

    embed.add_field(
        name=f"Pemain 1 (+{p1_pts} poin)",
        value=f"<@{session.challenger_id}>\n{p1.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.add_field(
        name=f"Pemain 2 (+{p2_pts} poin)",
        value=f"<@{session.opponent_id}>\n{p2.render_public_grid(session.max_attempts)}",
        inline=True,
    )
    embed.set_footer(text="Gunakan /leaderboard untuk melihat klasemen server!")
    return embed


def _build_private_board_embed(
    session: DuelSession,
    user_id: int,
    headline: Optional[str] = None,
) -> discord.Embed:
    player = session.players[user_id]
    prefix = f"{headline}\n\n" if headline else ""
    embed = discord.Embed(
        title=f"🔒 Papan Rahasia Kamu — {session.matkul}",
        description=(
            f"{prefix}"
            f"**Clue:** {session.clue}\n"
            f"📏 Panjang kata: **{session.word_length} huruf**\n\n"
            f"{player.render_private_board(session.max_attempts)}"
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

        async with self.session.lock:
            result = self.session.submit_guess(interaction.user.id, self.guess_input.value)
            if not result.ok:
                await interaction.response.send_message(
                    f"❌ {result.error}",
                    ephemeral=True,
                )
                return

            if result.solved:
                headline = "🎉 **BENAR! Kamu memenangkan duel ini!**"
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
                awarded_points = self.duel_view.finalize_locked()
                public_embed = _build_finished_duel_embed(self.session, awarded_points)
            else:
                public_embed = _build_live_duel_embed(self.session)

        await interaction.response.send_message(embed=private_embed, ephemeral=True)
        await self.duel_view.update_public_message(public_embed)

        if result.match_finished:
            await self.duel_view.announce_result(awarded_points)


class DuelView(discord.ui.View):
    """Interactive controls attached to an active 1v1 duel message."""

    def __init__(self, cog: "DuelCog", session: DuelSession) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.session = session
        self.message: Optional[discord.Message] = None
        self.timeout_task: Optional[asyncio.Task[None]] = None
        self._finalized = False

    def disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    def finalize_locked(self) -> dict[int, int]:
        """Record match results, disable UI, cancel timer, and release players. Call under session.lock."""
        if self._finalized:
            return {}
        self._finalized = True
        self.disable_all()
        self.stop()

        if self.timeout_task and not self.timeout_task.done():
            current = asyncio.current_task()
            if self.timeout_task is not current:
                self.timeout_task.cancel()

        self.cog.release_players(
            self.session.guild_id,
            self.session.challenger_id,
            self.session.opponent_id,
        )
        return self.cog.bot.db.record_duel(self.session)

    async def update_public_message(self, embed: discord.Embed) -> None:
        if self.message is None:
            return
        try:
            await self.message.edit(content=None, embed=embed, view=self)
        except discord.HTTPException as exc:
            logger.warning("Failed to edit duel message: %s", exc)

    async def announce_result(self, awarded_points: dict[int, int]) -> None:
        if self.message is None:
            return
        try:
            if self.session.winner_id is not None:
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
                "Kamu bukan peserta duel ini. Mulai duel sendiri dengan `/duel`!",
                ephemeral=True,
            )
            return

        if self.session.finished:
            await interaction.response.send_message(
                "Duel ini sudah berakhir.",
                ephemeral=True,
            )
            return

        player = self.session.players[interaction.user.id]
        if player.is_done(self.session.max_attempts):
            await interaction.response.send_message(
                "Kesempatan menebak kamu sudah habis. Tunggu hasil lawan atau waktu habis.",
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
                    "Duel ini sudah berakhir.",
                    ephemeral=True,
                )
                return
            awarded_points = self.finalize_locked()
            public_embed = _build_finished_duel_embed(self.session, awarded_points)

        await interaction.response.send_message(
            f"🏳️ Kamu menyerah. Jawaban yang benar adalah `{self.session.answer}`.",
            ephemeral=True,
        )
        await self.update_public_message(public_embed)
        await self.announce_result(awarded_points)


class ChallengeView(discord.ui.View):
    """Accept / Decline / Cancel buttons before a 1v1 duel starts."""

    def __init__(
        self,
        cog: "DuelCog",
        guild_id: int,
        challenger: discord.Member,
        opponent: discord.Member,
        matkul: Optional[str],
        time_limit: int,
    ) -> None:
        super().__init__(timeout=60.0)
        self.cog = cog
        self.guild_id = guild_id
        self.challenger = challenger
        self.opponent = opponent
        self.matkul = matkul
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

        question = self.cog.bot.question_bank.get_random_question(
            guild_id=self.guild_id,
            matkul=self.matkul,
        )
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
        )
        duel_view = DuelView(self.cog, session)
        duel_view.message = interaction.message

        live_embed = _build_live_duel_embed(session)
        try:
            await interaction.response.edit_message(
                content=f"🔔 Duel dimulai! {self.challenger.mention} vs {self.opponent.mention}",
                embed=live_embed,
                view=duel_view,
            )
        except discord.HTTPException:
            duel_view.stop()
            self.cog.release_players(self.guild_id, self.challenger.id, self.opponent.id)
            raise

        duel_view.timeout_task = asyncio.create_task(
            self.cog.watch_duel_timeout(session, duel_view)
        )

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
                "_Mode latihan tidak memengaruhi leaderboard 1v1._"
            )
            color = discord.Color.teal()

        embed = discord.Embed(
            title=f"🧠 Latihan Wordle — {matkul}",
            description=(
                f"**Clue:** {clue}\n\n"
                f"{status}\n\n"
                f"{self.progress.render_private_board(MAX_ATTEMPTS)}"
            ),
            color=color,
        )
        embed.set_footer(text="Siap adu cepat? Tantang teman dengan /duel!")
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
    """1v1 Wordle Matkul speed duel and solo practice commands."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self._busy_users: dict[int, set[int]] = {}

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

    async def watch_duel_timeout(self, session: DuelSession, duel_view: DuelView) -> None:
        try:
            await asyncio.sleep(session.time_limit)
        except asyncio.CancelledError:
            return

        async with session.lock:
            if not session.expire():
                return
            awarded_points = duel_view.finalize_locked()
            public_embed = _build_finished_duel_embed(session, awarded_points)

        await duel_view.update_public_message(public_embed)
        await duel_view.announce_result(awarded_points)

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
        waktu="Batas waktu duel dalam detik (30–300, default 120 detik).",
    )
    @app_commands.guild_only()
    async def duel(
        self,
        interaction: discord.Interaction,
        lawan: discord.Member,
        matkul: Optional[str] = None,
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
                "Kamu tidak bisa menantang diri sendiri! Gunakan `/latihan` untuk bermain solo.",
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
                "Kamu masih punya tantangan atau duel yang sedang berlangsung!",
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
            time_limit=int(waktu),
        )

        matkul_label = canonical_matkul or "Acak (Semua Matkul)"
        embed = discord.Embed(
            title="⚔️ Tantangan Duel 1v1 Wordle Matkul!",
            description=(
                f"{challenger.mention} menantang {lawan.mention} adu cepat jawab soal matkul!\n\n"
                f"📚 **Matkul:** {matkul_label}\n"
                f"⏱️ **Batas Waktu:** {waktu} detik\n"
                f"🎯 **Kesempatan:** {MAX_ATTEMPTS} tebakan per pemain\n\n"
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
        name="latihan",
        description="Latihan solo tebak istilah matkul ala Wordle (tanpa pengaruh leaderboard).",
    )
    @app_commands.describe(matkul="Pilih matkul tertentu (kosongkan untuk acak).")
    async def latihan(
        self,
        interaction: discord.Interaction,
        matkul: Optional[str] = None,
    ) -> None:
        question = self.bot.question_bank.get_random_question(
            guild_id=interaction.guild_id,
            matkul=matkul,
        )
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
