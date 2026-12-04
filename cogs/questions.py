from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands


class QuestionsCog(commands.Cog):
    """Slash commands to manage the course (matkul) Wordle question bank."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot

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
        name="tambahsoal",
        description="Tambahkan soal matkul baru ke bank soal Wordle server.",
    )
    @app_commands.describe(
        matkul="Nama mata kuliah (misal: Struktur Data, Basis Data, Kalkulus).",
        jawaban="Kata jawaban (1 kata, 3–12 huruf A-Z tanpa spasi).",
        clue="Pertanyaan atau petunjuk definisi untuk menebak kata jawaban.",
        penjelasan="Opsional: penjelasan singkat yang muncul setelah duel selesai.",
    )
    @app_commands.guild_only()
    async def tambahsoal(
        self,
        interaction: discord.Interaction,
        matkul: str,
        jawaban: str,
        clue: str,
        penjelasan: Optional[str] = None,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Perintah ini hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        if self.bot.admin_only_add_questions and not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "Hanya admin/moderator (Manage Server) yang diizinkan menambah soal di server ini.",
                ephemeral=True,
            )
            return

        try:
            created = self.bot.question_bank.add_question(
                matkul=matkul,
                answer=jawaban,
                clue=clue,
                explanation=penjelasan or "",
                guild_id=interaction.guild.id,
                added_by=interaction.user.id,
            )
        except ValueError as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)
            return

        embed = discord.Embed(
            title="✅ Soal Berhasil Ditambahkan!",
            description=(
                f"🆔 **ID:** `#{created['id']}`\n"
                f"📚 **Matkul:** {created['matkul']}\n"
                f"🔑 **Jawaban:** `{created['answer']}` ({len(created['answer'])} huruf)\n"
                f"💡 **Clue:** {created['clue']}"
            ),
            color=discord.Color.green(),
        )
        if created["explanation"]:
            embed.add_field(name="Penjelasan", value=created["explanation"], inline=False)
        embed.set_footer(text="Pesan ini rahasia agar jawaban tidak bocor ke chat server.")

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tambahsoal.autocomplete("matkul")
    async def tambahsoal_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)

    @app_commands.command(
        name="daftarsoal",
        description="Lihat daftar matkul atau daftar soal yang tersedia di server.",
    )
    @app_commands.describe(
        matkul="Opsional: filter daftar soal untuk matkul tertentu.",
        tampilkan_jawaban="Khusus admin: tampilkan jawaban secara rahasia (ephemeral).",
    )
    @app_commands.guild_only()
    async def daftarsoal(
        self,
        interaction: discord.Interaction,
        matkul: Optional[str] = None,
        tampilkan_jawaban: bool = False,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Perintah ini hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        if tampilkan_jawaban and not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "Hanya admin/moderator (Manage Server) yang bisa menampilkan jawaban soal.",
                ephemeral=True,
            )
            return

        if not matkul:
            matkul_list = self.bot.question_bank.list_matkul(guild_id=interaction.guild.id)
            if not matkul_list:
                await interaction.response.send_message(
                    "Bank soal masih kosong. Tambahkan soal pertama dengan `/tambahsoal`!",
                    ephemeral=True,
                )
                return

            total = sum(count for _, count in matkul_list)
            lines = [f"• **{name}** — `{count}` soal" for name, count in matkul_list]
            embed = discord.Embed(
                title="📚 Daftar Matkul Tersedia",
                description="\n".join(lines),
                color=discord.Color.blurple(),
            )
            embed.set_footer(
                text=f"Total {total} soal | Pilih matkul di /daftarsoal atau langsung /duel!"
            )
            await interaction.response.send_message(embed=embed, ephemeral=tampilkan_jawaban)
            return

        questions = self.bot.question_bank.get_questions(
            guild_id=interaction.guild.id,
            matkul=matkul,
        )
        if not questions:
            await interaction.response.send_message(
                f"Tidak ditemukan soal untuk matkul **{matkul}**.",
                ephemeral=True,
            )
            return

        display_matkul = questions[0]["matkul"]
        shown = questions[:15]
        lines = []
        for q in shown:
            clue_short = q["clue"] if len(q["clue"]) <= 85 else q["clue"][:82] + "..."
            if tampilkan_jawaban:
                lines.append(f"`#{q['id']}` **`{q['answer']}`** — {clue_short}")
            else:
                lines.append(f"`#{q['id']}` `({len(q['answer'])} huruf)` — {clue_short}")

        if len(questions) > len(shown):
            lines.append(f"\n_...dan {len(questions) - len(shown)} soal lainnya._")

        embed = discord.Embed(
            title=f"📖 Bank Soal — {display_matkul} ({len(questions)} soal)",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        if tampilkan_jawaban:
            embed.set_footer(text="Mode admin: jawaban hanya terlihat oleh kamu.")
        else:
            embed.set_footer(text="Jawaban disembunyikan agar tidak spoiler. Gunakan /duel untuk main!")

        await interaction.response.send_message(embed=embed, ephemeral=tampilkan_jawaban)

    @daftarsoal.autocomplete("matkul")
    async def daftarsoal_matkul_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._matkul_autocomplete(interaction, current)

    @app_commands.command(
        name="hapussoal",
        description="Hapus soal dari bank soal berdasarkan ID.",
    )
    @app_commands.describe(soal_id="ID soal yang ingin dihapus (lihat di /daftarsoal).")
    @app_commands.guild_only()
    async def hapussoal(
        self,
        interaction: discord.Interaction,
        soal_id: int,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Perintah ini hanya bisa dipakai di dalam server.",
                ephemeral=True,
            )
            return

        target = self.bot.question_bank.get_by_id(soal_id, guild_id=interaction.guild.id)
        if target is None:
            await interaction.response.send_message(
                f"Soal dengan ID `#{soal_id}` tidak ditemukan di server ini.",
                ephemeral=True,
            )
            return

        is_admin = interaction.user.guild_permissions.manage_guild
        is_creator = target.get("added_by") is not None and int(target["added_by"]) == interaction.user.id
        if not (is_admin or is_creator):
            await interaction.response.send_message(
                "Kamu hanya bisa menghapus soal yang kamu tambahkan sendiri (atau minta admin server).",
                ephemeral=True,
            )
            return

        removed = self.bot.question_bank.delete_question(soal_id, guild_id=interaction.guild.id)
        if removed is None:
            await interaction.response.send_message(
                f"Gagal menghapus soal `#{soal_id}`.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"🗑️ Soal `#{removed['id']}` dari matkul **{removed['matkul']}** berhasil dihapus.",
            ephemeral=True,
        )

    @app_commands.command(
        name="reloadsoal",
        description="Muat ulang bank soal dari file data/questions.json (khusus admin).",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def reloadsoal(self, interaction: discord.Interaction) -> None:
        self.bot.question_bank.reload()
        total = len(self.bot.question_bank.get_questions(guild_id=interaction.guild_id))
        await interaction.response.send_message(
            f"🔄 Bank soal berhasil dimuat ulang! Total tersedia di server ini: **{total} soal**.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(QuestionsCog(bot))
