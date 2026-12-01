import asyncio
import types
from typing import Any

from bot import GuessBot
from bridge import GameBridge
from scores import LEGACY_GAME, Scoreboard


class FakeChannel:
    """Records what the bot sends instead of talking to Discord."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str) -> None:
        self.sent.append(text)


def make_bot(board: Scoreboard) -> GuessBot:
    return GuessBot(channel_id=0, bridge=GameBridge(), board=board, react=True)


def run_command(bot: GuessBot, content: str) -> str:
    channel = FakeChannel()
    message: Any = types.SimpleNamespace(channel=channel, author=types.SimpleNamespace(id=1))
    asyncio.run(bot.handle_command(message, content))
    assert len(channel.sent) == 1
    return channel.sent[0]


def test_rank_all_lists_totals() -> None:
    board = Scoreboard()
    board.record("universities", 1, "alice", 3)
    board.record("world", 1, "alice", 2)
    board.record(LEGACY_GAME, 2, "bob", 50)
    reply = run_command(make_bot(board), "!rank all")
    assert "All games leaderboard" in reply
    assert "alice" in reply
    assert "5 pts" in reply
    assert "bob" not in reply
    assert "50 pts" not in reply


def test_rank_all_empty() -> None:
    reply = run_command(make_bot(Scoreboard()), "!rank all")
    assert "No correct answers yet." in reply


def test_help_lists_new_games() -> None:
    reply = run_command(make_bot(Scoreboard()), "!help")
    assert "livehouses" in reply
    assert "!rank all" in reply
    assert "LegacyTera" in reply
