"""Discord bot: forwards chat guesses to the game page and keeps a leaderboard."""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import discord
from dotenv import load_dotenv

import webserver
from bridge import BridgeError, GameBridge
from scores import LEGACY_GAME, PlayerStats, Scoreboard, parse_guesses

log = logging.getLogger("dc_bridge")

OFFLINE_NOTICE_INTERVAL = 60.0
# Reaction per guess status, in the order they are added to a message.
REACTIONS = {
    "correct": "\N{WHITE HEAVY CHECK MARK}",
    "already": "\N{LOUDLY CRYING FACE}",
    "wrong": "\N{CROSS MARK}",
}

# Display names for the game keys the game pages report.
GAME_NAMES = {
    "universities": "Taiwan universities",
    "livehouses": "Taiwan live houses",
    "festivals": "Taiwan music festivals",
    LEGACY_GAME: "Mixed, before games were split",
}


def game_label(game: str) -> str:
    return GAME_NAMES.get(game, game)


def safe_name(name: str) -> str:
    # Backticks in a name would break out of the code block.
    return name.replace("`", "'")


def ranking_text(header: str, top: list[tuple[int, PlayerStats]]) -> str:
    """A header followed by a code block with one line per player."""
    if not top:
        return f"{header}\nNo correct answers yet."
    lines = [
        f"{rank:>2}. {safe_name(stats.name)}  {stats.points} pts  ({stats.correct} correct / {stats.attempts} tries)"
        for rank, (_, stats) in enumerate(top, start=1)
    ]
    return f"{header}\n```\n" + "\n".join(lines) + "\n```"


class GuessBot(discord.Client):
    def __init__(
        self, channel_id: int, bridge: GameBridge, board: Scoreboard, react: bool, web_port: int = 0
    ) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        # Player names end up in bot messages; never let them ping anyone.
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.channel_id = channel_id
        self.bridge = bridge
        self.bridge.on_late_result = self.credit_late_result
        self.board = board
        self.react = react
        self._last_offline_notice = 0.0
        self._finish_announced: set[str] = set()
        self._last_found: dict[str, int] = {}
        self.web_port = web_port
        self._web: webserver.web.AppRunner | None = None

    async def setup_hook(self) -> None:
        await self.bridge.start()
        if self.web_port:
            self._web = await webserver.start("127.0.0.1", self.web_port)

    async def close(self) -> None:
        await self.bridge.close()
        if self._web is not None:
            await self._web.cleanup()
        await super().close()

    async def on_ready(self) -> None:
        log.info("logged in as %s", self.user)

    async def on_message(self, message: discord.Message) -> None:
        # Ignore bots and DMs, so only server members in the channel can answer.
        if message.author.bot or message.guild is None:
            return
        if self.channel_id and message.channel.id != self.channel_id:
            return
        content = message.content.strip()
        if content.startswith("!"):
            await self.handle_command(message, content)
            return
        guesses = parse_guesses(content)
        if not guesses:
            return

        statuses: set[str] = set()
        owner = (message.author.id, message.author.display_name)
        for guess in guesses:
            try:
                result = await self.bridge.submit(guess, owner=owner, author=message.author.display_name)
            except BridgeError as exc:
                log.warning("guess %r from %s failed: %s", guess, message.author, exc)
                await self.notify_offline(message.channel, str(exc))
                return
            gained = result["gained"]
            self.board.record(
                result["game"], message.author.id, message.author.display_name, gained,
                already=result["status"] == "already",
            )
            statuses.add(result["status"])
            log.info("[%s] %s guessed %r: +%d (%s)", result["game"], message.author, guess, gained, result["message"])

        if self.react:
            for status, emoji in REACTIONS.items():
                if status not in statuses:
                    continue
                try:
                    await message.add_reaction(emoji)
                except discord.HTTPException:
                    log.exception("could not add reaction (missing Add Reactions permission?)")

        progress = self.bridge.progress
        if not progress:
            return
        game = self.bridge.game
        if progress[0] < self._last_found.get(game, 0):
            # The found count went down, so the host reloaded the page for a new round.
            self._finish_announced.discard(game)
        self._last_found[game] = progress[0]
        if progress[0] >= progress[1] and game not in self._finish_announced:
            self._finish_announced.add(game)
            await message.channel.send("Everything unlocked! Final standings:\n" + self.leaderboard_text(game))

    def credit_late_result(self, owner: tuple[int, str], result: dict[str, Any]) -> None:
        user_id, name = owner
        self.board.record(result["game"], user_id, name, result["gained"], already=result["status"] == "already")
        log.info("[%s] late result for %s: +%d (%s)", result["game"], name, result["gained"], result["message"])

    def games_text(self) -> str:
        names = sorted(set(GAME_NAMES) - {LEGACY_GAME} | set(self.board.games))
        return "Games: " + ", ".join(f"`{g}` ({game_label(g)})" for g in names)

    async def handle_command(self, message: discord.Message, content: str) -> None:
        args = content.split()
        command = args[0].lower()
        target = args[1] if len(args) > 1 else self.bridge.game
        if command == "!rank":
            if target == "all":
                await message.channel.send(self.leaderboard_all_text())
                return
            if target not in GAME_NAMES and target not in self.board.games:
                problem = f"No game named `{target}`." if len(args) > 1 else "No game page is open; name a game, e.g. `!rank festivals`."
                await message.channel.send(problem + "\n" + self.games_text())
                return
            await message.channel.send(self.leaderboard_text(target))
        elif command == "!reset":
            perms = getattr(message.author, "guild_permissions", None)
            if perms is None or not perms.manage_guild:
                await message.channel.send("Only members with Manage Server permission can reset scores.")
                return
            if target == "all":
                self.board.reset()
                self._finish_announced.clear()
                await message.channel.send("Scores for every game have been reset.")
                return
            if target not in self.board.games:
                await message.channel.send(f"No scores for `{target}`.\n" + self.games_text())
                return
            self.board.reset(target)
            self._finish_announced.discard(target)
            await message.channel.send(f"Scores for {game_label(target)} have been reset.")
        elif command == "!help":
            await message.channel.send(
                "Type answers in chat, Chinese or English (e.g. `台大` or `師大 清大 Megaport`; "
                "separate English answers with commas: `Megaport, Legacy MAX`).\n"
                "For chain stores, type the brand and the branch together, e.g. `LegacyTera`.\n"
                "`!rank` shows the leaderboard for the game that is open, `!rank festivals` for a specific game, "
                "`!rank all` for everyone's total across games (not counting `mixed`).\n"
                "`!reset` clears the open game's scores, `!reset festivals` a specific game, `!reset all` everything "
                "(Manage Server only).\n" + self.games_text()
            )

    def leaderboard_text(self, game: str, n: int = 10) -> str:
        progress = self.bridge.progress if game == self.bridge.game else None
        header = f"{game_label(game)} leaderboard"
        if progress:
            header += f" (unlocked {progress[0]}/{progress[1]})"
        text = ranking_text(header, self.board.top(game, n))

        repeats = self.board.top_repeats(game, n)
        if repeats:
            lines = [
                f"{rank:>2}. {safe_name(stats.name)}  {stats.repeats} {'time' if stats.repeats == 1 else 'times'}"
                for rank, (_, stats) in enumerate(repeats, start=1)
            ]
            text += f"\n{REACTIONS['already']} Already unlocked by someone else\n```\n" + "\n".join(lines) + "\n```"
        return text

    def leaderboard_all_text(self, n: int = 10) -> str:
        """Everyone's total across games; the scores from before the games were split are left out."""
        return ranking_text("All games leaderboard", self.board.top_all(n))

    async def notify_offline(self, channel: discord.abc.Messageable, reason: str) -> None:
        # Tell the chat why nothing happens, but at most once per interval.
        now = time.monotonic()
        if now - self._last_offline_notice < OFFLINE_NOTICE_INTERVAL:
            return
        self._last_offline_notice = now
        await channel.send(
            f"Could not submit to the game ({reason}). Is a game page open "
            f"(http://127.0.0.1:{self.web_port or 8766}/)?"
        )


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        sys.exit("DISCORD_TOKEN is not set; copy .env.example to .env and fill it in.")
    web_port = int(os.environ.get("WEB_PORT", "8766"))
    # Only the game pages this bot serves on web_port may connect.
    origins = (f"http://127.0.0.1:{web_port}", f"http://localhost:{web_port}")
    bridge = GameBridge(port=int(os.environ.get("WS_PORT", "8765")), origins=origins)
    board = Scoreboard(Path(os.environ.get("SCORES_FILE", "scores.json")))
    bot = GuessBot(
        channel_id=int(os.environ.get("DISCORD_CHANNEL_ID", "0") or 0),
        bridge=bridge,
        board=board,
        react=os.environ.get("REACT", "1") != "0",
        web_port=web_port,
    )
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
