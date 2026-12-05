from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands


class General(commands.Cog):
    """Utility and help slash commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="bantuan",
        description="Lihat cara main Wordle Matkul 1v1, Daily Wordle, dan semua perintah bot.",
    )
    async def bantuan(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="🎮 Panduan Bot Wordle Matkul 1v1",
            description=(
                "Adu cepat menebak istilah mata kuliah 1v1 ala **Wordle**!\n"
                "Clue soal muncul di channel, kedua pemain menebak lewat tombol **Tebak Kata** "
                "secara rahasia — siapa yang paling cepat menjawab benar langsung menang!\n"
                "Selesai duel? Langsung klik **🔁 Main Lagi** untuk rematch instan!"
            ),
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="⚔️ Duel 1v1, Lobby, & Latihan",
            value=(
                "`/duel lawan [matkul] [ronde] [waktu]` — Duel 1v1 (1 Ronde, Best of 3, atau Best of 5)\n"
                "`/cari-lawan [matkul] [ronde] [waktu]` — Buka lobby terbuka agar siapa saja bisa klik **Gabung**\n"
                "`/latihan [matkul]` — Latihan solo tanpa memengaruhi leaderboard"
            ),
            inline=False,
        )
        embed.add_field(
            name="📅 Wordle Matkul Harian",
            value=(
                "`/harian` — 1 soal bersama per server setiap hari + share grid `🟩🟨⬛` bebas spoiler & streak\n"
                "`/harian-klasemen` — Lihat hasil harian hari ini & top streak server"
            ),
            inline=False,
        )
        embed.add_field(
            name="🏆 Leaderboard & Statistik",
            value=(
                "`/leaderboard [matkul] [jumlah]` — Klasemen poin, W/L, & waktu tercepat\n"
                "`/statistik [user] [matkul]` — Profil pribadi, rekor duel, & streak harian"
            ),
            inline=False,
        )
        embed.add_field(
            name="📚 Bank Soal Matkul",
            value=(
                "`/tambahsoal` — Tambah soal matkul baru langsung dari Discord\n"
                "`/daftarsoal [matkul]` — Lihat daftar matkul & soal yang tersedia\n"
                "`/hapussoal` — Hapus soal berdasarkan ID\n"
                "`/reloadsoal` — Muat ulang file `data/questions.json` (Admin)"
            ),
            inline=False,
        )
        embed.add_field(
            name="🟩 Arti Warna, Hint, & Sistem Poin",
            value=(
                "🟩 Huruf benar & posisi tepat • 🟨 Huruf ada, posisi salah • ⬛ Tidak ada\n"
                "💡 **Hint:** Terbuka setelah **3 tebakan** (buka 1 huruf belum tertebak, penalti `-25 poin` di duel).\n"
                "**Skor Menang Ronde:** `100` + bonus sisa percobaan (`sisa × 15`) + bonus kecepatan (hingga `+50`).\n"
                "**Bonus Juara Seri:** `+50` (Best of 3) • `+100` (Best of 5) • **Seri:** `+25` poin."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="ping",
        description="Cek apakah bot aktif dan lihat latensinya.",
    )
    async def ping(self, interaction: discord.Interaction) -> None:
        latency_ms = round(self.bot.latency * 1000)
        embed = discord.Embed(
            title="Pong!",
            description=f"Latensi: **{latency_ms} ms**",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="hello",
        description="Sapa dirimu atau orang lain.",
    )
    @app_commands.describe(user="Opsional: orang yang ingin disapa.")
    async def hello(
        self,
        interaction: discord.Interaction,
        user: Optional[discord.User] = None,
    ) -> None:
        target = user or interaction.user
        await interaction.response.send_message(f"Halo, {target.mention}! Siap duel `/duel`?")

    @app_commands.command(
        name="serverinfo",
        description="Tampilkan informasi tentang server saat ini.",
    )
    @app_commands.guild_only()
    async def serverinfo(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Perintah ini hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        created_ts = int(guild.created_at.timestamp())
        owner_display = f"<@{guild.owner_id}>" if guild.owner_id else "Unknown"
        member_count = guild.member_count if guild.member_count is not None else "Unknown"

        embed = discord.Embed(
            title=guild.name,
            color=discord.Color.blurple(),
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        embed.add_field(name="Owner", value=owner_display, inline=True)
        embed.add_field(name="Members", value=str(member_count), inline=True)
        embed.add_field(
            name="Created",
            value=f"<t:{created_ts}:D> (<t:{created_ts}:R>)",
            inline=False,
        )
        embed.add_field(
            name="Channels",
            value=(
                f"Text: **{len(guild.text_channels)}** | "
                f"Voice: **{len(guild.voice_channels)}**"
            ),
            inline=True,
        )
        embed.add_field(name="Roles", value=str(len(guild.roles)), inline=True)
        embed.add_field(
            name="Boosts",
            value=f"Level {guild.premium_tier} ({guild.premium_subscription_count} boosts)",
            inline=True,
        )
        embed.set_footer(text=f"Server ID: {guild.id}")

        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(General(bot))
