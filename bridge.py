"""Local WebSocket server that the game page connects to."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any
from uuid import uuid4

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

log = logging.getLogger(__name__)

# The bot serves its own game pages here; WEB_PORT in .env changes the port.
DEFAULT_ORIGIN = "http://127.0.0.1:8766"
# correct: unlocked something; already: someone found it before; wrong: not an answer.
GUESS_STATUSES = ("correct", "already", "wrong")
UNKNOWN_GAME = "unknown"

LateResultHandler = Callable[[Any, dict[str, Any]], None]


class BridgeError(Exception):
    """Raised when a guess cannot be delivered to or answered by the game page."""


class GameBridge:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        timeout: float = 5.0,
        origins: Sequence[str | None] = (DEFAULT_ORIGIN,),
        on_late_result: LateResultHandler | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.origins = list(origins)
        self.on_late_result = on_late_result
        self.progress: tuple[int, int] | None = None
        # Key of the game open in the connected tab, e.g. "universities" or "festivals".
        self.game = UNKNOWN_GAME
        self._client: ServerConnection | None = None
        self._pending: dict[str, tuple[asyncio.Future[dict[str, Any]], ServerConnection]] = {}
        self._late: dict[str, tuple[Any, ServerConnection]] = {}
        self._background: set[asyncio.Task[None]] = set()
        self._server: Server | None = None

    @property
    def connected(self) -> bool:
        return self._client is not None

    async def start(self) -> None:
        # Only the game page may connect, so other websites cannot read chat or fake results.
        self._server = await serve(self._handler, self.host, self.port, origins=self.origins)
        log.info("bridge listening on ws://%s:%d", self.host, self.port)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def submit(self, text: str, owner: Any = None, author: str = "") -> dict[str, Any]:
        """Send one guess to the game page and wait for its result.

        author is shown on pages that display who answered. If the page answers
        after the timeout, on_late_result(owner, result) is called so the guess
        can still be credited.
        """
        client = self._client
        if client is None:
            raise BridgeError("game page is not connected")
        guess_id = uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[guess_id] = (future, client)
        try:
            payload = {"type": "guess", "id": guess_id, "text": text, "author": author}
            await client.send(json.dumps(payload, ensure_ascii=False))
            result = await asyncio.wait_for(future, self.timeout)
        except TimeoutError as exc:
            # The page may still submit this guess later, so remember who made it.
            self._late[guess_id] = (owner, client)
            raise BridgeError("game page did not respond in time") from exc
        except ConnectionClosed as exc:
            raise BridgeError("game page disconnected") from exc
        finally:
            self._pending.pop(guess_id, None)
        if result.get("error"):
            raise BridgeError(str(result["error"]))
        return result

    async def _handler(self, ws: ServerConnection) -> None:
        # The newest tab wins; two tabs would otherwise both submit every guess.
        previous, self._client = self._client, ws
        log.info("game page connected from %s", ws.remote_address)
        if previous is not None:
            # Close in the background so results from the new tab are read right away.
            task = asyncio.create_task(previous.close(code=4000, reason="replaced by a newer tab"))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
        try:
            async for raw in ws:
                self._on_message(raw)
        except ConnectionClosed:
            pass
        finally:
            if self._client is ws:
                self._client = None
                log.warning("game page disconnected")
            self._drop_connection(ws)

    def _drop_connection(self, ws: ServerConnection) -> None:
        """Fail guesses still waiting on a closed connection instead of waiting for the timeout."""
        for future, conn in list(self._pending.values()):
            if conn is ws and not future.done():
                future.set_exception(BridgeError("game page disconnected"))
        for guess_id, (_, conn) in list(self._late.items()):
            if conn is ws:
                del self._late[guess_id]

    def _set_game(self, game: str) -> None:
        if game != self.game:
            log.info("game page switched to %s", game)
            self.game = game
            # Progress belonged to the previous game.
            self.progress = None

    def _on_message(self, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
            if msg.get("type") == "hello":
                self._set_game(str(msg.get("game") or UNKNOWN_GAME))
                return
            if msg.get("type") != "result":
                return
            gained = max(0, int(msg.get("gained", 0)))
            status = msg.get("status")
            if status not in GUESS_STATUSES:
                status = "correct" if gained else "wrong"
            result = {
                "id": str(msg["id"]),
                "game": str(msg.get("game") or self.game),
                "gained": gained,
                "status": status,
                "found": int(msg.get("found", 0)),
                "total": int(msg.get("total", 0)),
                "message": str(msg.get("message", "")),
                "error": msg.get("error"),
            }
        except (ValueError, KeyError, TypeError, AttributeError):
            log.exception("ignoring malformed message from game page: %r", raw)
            return
        if not result["error"] and result["total"] > 0:
            self._set_game(result["game"])
            self.progress = (result["found"], result["total"])

        entry = self._pending.get(result["id"])
        if entry is not None:
            if not entry[0].done():
                entry[0].set_result(result)
            return
        late = self._late.pop(result["id"], None)
        if late is None or result["error"] or self.on_late_result is None:
            return
        try:
            self.on_late_result(late[0], result)
        except Exception:
            log.exception("late result handler failed for %r", result)
