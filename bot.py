import logging
import os
from pathlib import Path
import sys
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from storage.database import LeaderboardDB
from storage.questions import QuestionBank

logger = logging.getLogger("discord.bot")

BASE_DIR = Path(__file__).resolve().parent

INITIAL_EXTENSIONS = [
    "cogs.general",
    "cogs.duel",
    "cogs.daily",
    "cogs.questions",
    "cogs.leaderboard",
]


class WordleMatkulBot(commands.Bot):
    """Discord bot for 1v1 course-themed Wordle speed duels, dailies, and leaderboards."""

    def __init__(
        self,
        guild_id: Optional[int] = None,
        admin_only_add_questions: bool = False,
        tz_offset_hours: int = 7,
    ) -> None:
        intents = discord.Intents.default()
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            activity=discord.Activity(
                type=discord.ActivityType.playing,
                name="/duel • /harian • Wordle Matkul",
            ),
        )
        self.guild_id = guild_id
        self.admin_only_add_questions = admin_only_add_questions
        self.tz_offset_hours = tz_offset_hours
        self.question_bank = QuestionBank(BASE_DIR / "data" / "questions.json")
        self.db = LeaderboardDB(BASE_DIR / "data" / "leaderboard.db")

    async def setup_hook(self) -> None:
        for extension in INITIAL_EXTENSIONS:
            await self.load_extension(extension)
            logger.info("Loaded extension: %s", extension)

        if self.guild_id is not None:
            guild = discord.Object(id=self.guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info(
                "Synced %d slash command(s) to guild %d.",
                len(synced),
                self.guild_id,
            )
        else:
            synced = await self.tree.sync()
            logger.info("Synced %d global slash command(s).", len(synced))

    async def on_ready(self) -> None:
        if self.user is None:
            return
        logger.info(
            "Logged in as %s (ID: %s) | Connected to %d server(s)",
            self.user,
            self.user.id,
            len(self.guilds),
        )


def parse_guild_id(raw_value: Optional[str]) -> Optional[int]:
    if not raw_value or not raw_value.strip():
        return None
    try:
        return int(raw_value.strip())
    except ValueError:
        print(
            f"Warning: Ignoring invalid GUILD_ID={raw_value!r} "
            "(must be a numeric Discord server ID).",
            file=sys.stderr,
        )
        return None


def parse_int_env(name: str, default: int, min_val: int = -12, max_val: int = 14) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw.strip())
        if min_val <= val <= max_val:
            return val
    except ValueError:
        pass
    print(
        f"Warning: Ignoring invalid {name}={raw!r} (expected integer {min_val}..{max_val}).",
        file=sys.stderr,
    )
    return default


def parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def main() -> None:
    load_dotenv(dotenv_path=BASE_DIR / ".env")

    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == "your_bot_token_here":
        print(
            "Error: DISCORD_TOKEN is not set.\n"
            "Copy .env.example to .env and paste your bot token from the Discord Developer Portal.",
            file=sys.stderr,
        )
        sys.exit(1)

    guild_id = parse_guild_id(os.getenv("GUILD_ID"))
    admin_only_add = parse_bool_env("ADMIN_ONLY_ADD_QUESTIONS", default=False)
    tz_offset_hours = parse_int_env("BOT_TIMEZONE_OFFSET", default=7)
    bot = WordleMatkulBot(
        guild_id=guild_id,
        admin_only_add_questions=admin_only_add,
        tz_offset_hours=tz_offset_hours,
    )

    @bot.tree.error
    async def on_app_command_error(
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            message = "Kamu tidak punya izin untuk menjalankan perintah ini."
        elif isinstance(error, app_commands.CheckFailure):
            message = str(error) or "Perintah ini tidak bisa digunakan di sini."
        else:
            logger.exception("Unhandled error in slash command:", exc_info=error)
            message = "Terjadi kesalahan saat menjalankan perintah tersebut."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass

    bot.run(token, log_level=logging.INFO)


if __name__ == "__main__":
    main()
