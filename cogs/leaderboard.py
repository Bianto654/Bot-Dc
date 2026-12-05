from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.daily import get_today_date_str

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _format_seconds(value: Optional[float]) -> str:
    if value is None:
        return "-"
    return f"{value:.2f}d"


class LeaderboardCog(commands.Cog):
    """Server leaderboard and personal duel statistics."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot

    async def _matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        names: dict[str, str] = {}
        for name, _ in self.bot.question_bank.list_matkul(guild_id=interaction.guild_id):
            names[name.lower()] = name
        if interaction.guild_id is not None:
            for name in self.bot.db.get_recorded_matkul(interaction.guild_id):
                names.setdefault(name.lower(), name)

        query = current.strip().lower()
        matches = sorted(
            (name for name in names.values() if query in name.lower()),
            key=str.lower,
        )
        return [app_commands.Choice(name=name, value=name) for name in matches[:25]]

    @app_commands.command(
        name="leaderboard",
        description="Lihat peringkat pemain Wordle Matkul tercepat & tertinggi di server.",
    )
    @app_commands.describe(
        matkul="Opsional: filter leaderboard khusus untuk satu matkul.",
        jumlah="Jumlah peringkat yang ditampilkan (5–25, default 10).",
    )
    @app_commands.guild_only()
    async def leaderboard(
        self,
        interaction: discord.Interaction,
        matkul: Optional[str] = None,
        jumlah: app_commands.Range[int, 5, 25] = 10,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Leaderboard hanya tersedia di dalam server.",
                ephemeral=True,
            )
            return

        entries = self.bot.db.get_leaderboard(
            guild_id=interaction.guild.id,
            matkul=matkul,
            limit=int(jumlah),
        )

        scope_title = f"Matkul: {matkul}" if matkul else "Semua Matkul"
        if not entries:
            await interaction.response.send_message(
                f"Belum ada riwayat duel untuk **{scope_title}**. Mulai duel pertama dengan `/duel`!",
                ephemeral=False,
            )
            return

        lines: list[str] = []
        for idx, row in enumerate(entries, start=1):
            badge = MEDALS.get(idx, f"`#{idx}`")
            games = int(row["games"])
            wins = int(row["wins"])
            losses = int(row["losses"])
            draws = int(row["draws"])
            win_rate = round((wins / games) * 100) if games > 0 else 0
            best_time = _format_seconds(row["best_time"])

            lines.append(
                f"{badge} <@{row['user_id']}> — **{row['total_points']} poin**\n"
                f"　　`{wins}M / {losses}K / {draws}S` ({win_rate}% WR) • ⚡ Tercepat: `{best_time}`"
            )

        embed = discord.Embed(
            title=f"🏆 Leaderboard Wordle Matkul — {interaction.guild.name}",
            description=f"**Kategori:** {scope_title}\n\n" + "\n".join(lines),
            color=discord.Color.gold(),
        )
        embed.set_footer(
            text="Poin Menang: 100 + bonus percobaan + bonus kecepatan | Seri: +25 | Cek /statistik"
        )
        await interaction.response.send_message(embed=embed)

    @leaderboard.autocomplete("matkul")
    async def leaderboard_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)

    @app_commands.command(
        name="statistik",
        description="Lihat statistik duel 1v1 Wordle milikmu atau member lain.",
    )
    @app_commands.describe(
        user="Opsional: member yang ingin dilihat statistiknya (default: kamu sendiri).",
        matkul="Opsional: filter statistik untuk matkul tertentu.",
    )
    @app_commands.guild_only()
    async def statistik(
        self,
        interaction: discord.Interaction,
        user: Optional[discord.Member] = None,
        matkul: Optional[str] = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Statistik hanya tersedia di dalam server.",
                ephemeral=True,
            )
            return

        target = user or interaction.user
        stats = self.bot.db.get_player_stats(
            guild_id=interaction.guild.id,
            user_id=target.id,
            matkul=matkul,
        )

        scope_title = f"Matkul: {matkul}" if matkul else "Semua Matkul"
        if stats is None:
            await interaction.response.send_message(
                f"{target.mention} belum punya catatan duel 1v1 di kategori **{scope_title}**.",
                ephemeral=True,
            )
            return

        games = int(stats["games"])
        wins = int(stats["wins"])
        losses = int(stats["losses"])
        draws = int(stats["draws"])
        win_rate = (wins / games) * 100 if games > 0 else 0.0
        avg_attempts = (
            f"{stats['avg_win_attempts']:.1f}/6"
            if stats.get("avg_win_attempts") is not None
            else "-"
        )
        rank_display = (
            f"#{stats['rank']} dari {stats['total_players']}"
            if stats.get("rank") is not None
            else "-"
        )

        embed = discord.Embed(
            title=f"📊 Statistik Duel — {target.display_name}",
            description=f"**Kategori:** {scope_title}",
            color=discord.Color.blurple(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Peringkat", value=f"**{rank_display}**", inline=True)
        embed.add_field(name="Total Poin", value=f"**{stats['total_points']}**", inline=True)
        embed.add_field(name="Win Rate", value=f"**{win_rate:.1f}%**", inline=True)
        embed.add_field(
            name="Rekor (M/K/S)",
            value=f"`{wins}` Menang • `{losses}` Kalah • `{draws}` Seri",
            inline=False,
        )
        embed.add_field(
            name="⚡ Waktu Tercepat",
            value=f"`{_format_seconds(stats['best_time'])}`",
            inline=True,
        )
        embed.add_field(
            name="⏱️ Rata-rata Menang",
            value=f"`{_format_seconds(stats['avg_time'])}`",
            inline=True,
        )
        embed.add_field(
            name="🎯 Rata-rata Tebakan",
            value=f"`{avg_attempts}`",
            inline=True,
        )
        if stats.get("top_matkul"):
            embed.add_field(
                name="📚 Matkul Andalan",
                value=f"**{stats['top_matkul']}**",
                inline=False,
            )

        if not matkul:
            today_str = get_today_date_str(self.bot.tz_offset_hours)
            streak = self.bot.db.get_daily_streak(interaction.guild.id, target.id, today_str)
            if streak["total_played"] > 0:
                embed.add_field(
                    name="📅 Streak Wordle Harian",
                    value=(
                        f"🔥 Aktif: **{streak['current_streak']} hari** • "
                        f"🏅 Terbaik: **{streak['best_streak']} hari** "
                        f"(`{streak['total_solved']}/{streak['total_played']}` selesai)"
                    ),
                    inline=False,
                )

        await interaction.response.send_message(embed=embed)

    @statistik.autocomplete("matkul")
    async def statistik_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LeaderboardCog(bot))
