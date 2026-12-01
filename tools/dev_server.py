"""Serve the game pages with a Discord bridge but no Discord, for trying pages locally.

Usage (from the project root):
    .venv/bin/python tools/dev_server.py --with-fake-game --replay 甲:Alice
    then open http://127.0.0.1:18766/?ws=18765

Prints a line whenever the page switches games and for every result it sends back.
Each time a page connects, the --replay answers are sent to it one by one; send
SIGUSR1 (kill -USR1 <pid>) to send them again without reconnecting. --with-fake-game
copies games/ to a temporary directory and adds tests/fixtures/fake_game as /fake/,
so edits to games/ need a restart in that mode.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import signal
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web
from websockets.asyncio.server import ServerConnection

ROOT = Path(__file__).resolve().parent.parent
# Running "python tools/dev_server.py" puts tools/ on the path, not the project root.
sys.path.insert(0, str(ROOT))

import webserver  # noqa: E402
from bridge import BridgeError, GameBridge  # noqa: E402

HOST = "127.0.0.1"
FAKE_GAME_DIR = ROOT / "tests" / "fixtures" / "fake_game"
FAKE_GAME_ENTRY = {"key": "fake", "title": "測試遊戲", "path": "/fake/", "ready": True}
# Lets the page's hello arrive before the first replayed answer.
FIRST_ANSWER_DELAY = 0.5


def say(line: str) -> None:
    print(line, flush=True)


def parse_answer(value: str) -> tuple[str, str]:
    """Split a --replay item "TEXT:AUTHOR" at its last colon."""
    text, sep, author = value.rpartition(":")
    if not sep or not text or not author:
        raise argparse.ArgumentTypeError(f"expected TEXT:AUTHOR, got {value!r}")
    return text, author


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ws-port", type=int, default=18765, help="bridge port (default 18765)")
    parser.add_argument("--web-port", type=int, default=18766, help="web page port (default 18766)")
    parser.add_argument("--with-fake-game", action="store_true", help="add the fake test game as /fake/")
    parser.add_argument(
        "--replay",
        nargs="+",
        type=parse_answer,
        default=[],
        metavar="TEXT:AUTHOR",
        help="answers to send after each page connection",
    )
    parser.add_argument(
        "--replay-interval",
        type=float,
        default=2.0,
        metavar="SECONDS",
        help="pause between replayed answers (default 2)",
    )
    return parser.parse_args(argv)


def games_dir_with_fake(target: Path, source: Path = webserver.GAMES_DIR) -> Path:
    """Copy source to target/games, add the fake game and list it in games.json."""
    games = target / "games"
    shutil.copytree(source, games)
    shutil.copytree(FAKE_GAME_DIR, games / FAKE_GAME_ENTRY["key"])
    registry = games / webserver.SHELL_DIR / "games.json"
    entries = json.loads(registry.read_text(encoding="utf-8"))
    entries.append(FAKE_GAME_ENTRY)
    registry.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return games


class DevBridge(GameBridge):
    """GameBridge that reports page connections and game switches.

    bridge.py has no hooks for either, so this extends two of its internals.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.on_connect: Callable[[], None] | None = None

    async def _handler(self, ws: ServerConnection) -> None:
        host, port = ws.remote_address[:2]
        say(f"page connected from {host}:{port}")
        if self.on_connect is not None:
            # Runs once the base handler has made ws the current client.
            self.on_connect()
        await super()._handler(ws)

    def _set_game(self, game: str) -> None:
        previous = self.game
        super()._set_game(game)
        if self.game != previous:
            say(f"game -> {self.game}")


class Replayer:
    """Sends the --replay answers in order; starting again cancels a run in progress."""

    def __init__(self, bridge: GameBridge, answers: list[tuple[str, str]], interval: float) -> None:
        self.bridge = bridge
        self.answers = answers
        self.interval = interval
        self._task: asyncio.Task[None] | None = None

    def restart(self) -> None:
        if not self.answers:
            return
        self.cancel()
        self._task = asyncio.get_running_loop().create_task(self._run())

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        for index, (text, author) in enumerate(self.answers):
            await asyncio.sleep(FIRST_ANSWER_DELAY if index == 0 else self.interval)
            await self._send(text, author)

    async def _send(self, text: str, author: str) -> None:
        try:
            result = await self.bridge.submit(text, author=author)
        except BridgeError as exc:
            # Error results carry no game; show the game the page last announced.
            say(f"result {text} ({author}): game={self.bridge.game} error={exc}")
            return
        say(
            f"result {text} ({author}): game={result['game']} status={result['status']} "
            f"gained={result['gained']} found={result['found']}/{result['total']} message={result['message']}"
        )


async def serve(args: argparse.Namespace, games_dir: Path) -> None:
    runner = web.AppRunner(webserver.make_app(games_dir))
    await runner.setup()
    try:
        await web.TCPSite(runner, HOST, args.web_port).start()
        origins = (f"http://{HOST}:{args.web_port}", f"http://localhost:{args.web_port}")
        bridge = DevBridge(host=HOST, port=args.ws_port, origins=origins)
        replayer = Replayer(bridge, args.replay, args.replay_interval)
        bridge.on_connect = replayer.restart
        await bridge.start()
        try:
            loop = asyncio.get_running_loop()
            stop = asyncio.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, stop.set)
            loop.add_signal_handler(signal.SIGUSR1, replayer.restart)
            say(f"dev server pid {os.getpid()}: open http://{HOST}:{args.web_port}/?ws={args.ws_port}")
            await stop.wait()
            say("stopping")
        finally:
            replayer.cancel()
            await bridge.close()
    finally:
        await runner.cleanup()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    with tempfile.TemporaryDirectory(prefix="game-dev-") as tmp:
        games_dir = games_dir_with_fake(Path(tmp)) if args.with_fake_game else webserver.GAMES_DIR
        try:
            asyncio.run(serve(args, games_dir))
        except OSError as exc:
            sys.exit(f"dev server could not start: {exc}")


if __name__ == "__main__":
    main()
