import asyncio
import json
from typing import Any

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from bridge import DEFAULT_ORIGIN, BridgeError, GameBridge

PORT = 18765


async def fake_page(replies: dict[str, dict[str, Any]], ready: asyncio.Event) -> None:
    """Act like a game page: answer each guess with a canned result."""
    async with connect(f"ws://127.0.0.1:{PORT}", origin=DEFAULT_ORIGIN) as ws:
        ready.set()
        async for raw in ws:
            msg = json.loads(raw)
            await ws.send(json.dumps({"type": "result", "id": msg["id"], **replies[msg["text"]]}))


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_submit_round_trip() -> None:
    async def scenario() -> list[dict[str, Any]]:
        bridge = GameBridge(port=PORT)
        await bridge.start()
        ready = asyncio.Event()
        replies = {
            "北區": {"gained": 3, "found": 3, "total": 368, "message": "ok"},
            "亂打": {"gained": 0, "found": 3, "total": 368, "message": "none"},
        }
        page = asyncio.create_task(fake_page(replies, ready))
        await ready.wait()
        await asyncio.sleep(0.05)
        results = [await bridge.submit("北區"), await bridge.submit("亂打")]
        assert bridge.progress == (3, 368)
        page.cancel()
        await bridge.close()
        return results

    first, second = run(scenario())
    assert (first["gained"], first["status"]) == (3, "correct")
    # Without a status from the page, a zero-point guess counts as wrong.
    assert (second["gained"], second["status"]) == (0, "wrong")


def test_status_from_page_is_kept() -> None:
    async def scenario() -> dict[str, Any]:
        bridge = GameBridge(port=PORT)
        await bridge.start()
        ready = asyncio.Event()
        replies = {"板橋": {"gained": 0, "status": "already", "found": 1, "total": 368}}
        page = asyncio.create_task(fake_page(replies, ready))
        await ready.wait()
        await asyncio.sleep(0.05)
        try:
            return await bridge.submit("板橋")
        finally:
            page.cancel()
            await bridge.close()

    assert run(scenario())["status"] == "already"


def test_hello_sets_game_and_results_carry_it() -> None:
    async def scenario() -> tuple[str, str, Any]:
        bridge = GameBridge(port=PORT)
        await bridge.start()
        try:
            async with connect(f"ws://127.0.0.1:{PORT}", origin=DEFAULT_ORIGIN) as ws:
                await ws.send(json.dumps({"type": "hello", "game": "festivals"}))
                await asyncio.sleep(0.05)
                game_after_hello = bridge.game
                submit = asyncio.create_task(bridge.submit("台北"))
                msg = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "result", "id": msg["id"], "game": "festivals", "gained": 1, "found": 1, "total": 128}))
                result = await submit
                # Switching to another game drops the old game's progress.
                await ws.send(json.dumps({"type": "hello", "game": "metro"}))
                await asyncio.sleep(0.05)
                return game_after_hello, result["game"], bridge.progress
        finally:
            await bridge.close()

    assert run(scenario()) == ("festivals", "festivals", None)


def test_submit_without_page_raises() -> None:
    async def scenario() -> None:
        bridge = GameBridge(port=PORT)
        await bridge.start()
        try:
            with pytest.raises(BridgeError, match="not connected"):
                await bridge.submit("板橋")
        finally:
            await bridge.close()

    run(scenario())


def test_page_error_is_raised() -> None:
    async def scenario() -> None:
        bridge = GameBridge(port=PORT)
        await bridge.start()
        ready = asyncio.Event()
        page = asyncio.create_task(fake_page({"板橋": {"error": "game not started"}}, ready))
        await ready.wait()
        await asyncio.sleep(0.05)
        try:
            with pytest.raises(BridgeError, match="game not started"):
                await bridge.submit("板橋")
        finally:
            page.cancel()
            await bridge.close()

    run(scenario())


def test_late_result_is_still_credited() -> None:
    async def scenario() -> list[tuple[Any, int]]:
        credited: list[tuple[Any, int]] = []
        bridge = GameBridge(port=PORT, timeout=0.2, on_late_result=lambda owner, r: credited.append((owner, r["gained"])))
        await bridge.start()
        async with connect(f"ws://127.0.0.1:{PORT}", origin=DEFAULT_ORIGIN) as ws:
            await asyncio.sleep(0.05)
            submit = asyncio.create_task(bridge.submit("北區", owner="alice"))
            msg = json.loads(await ws.recv())
            await asyncio.sleep(0.4)
            with pytest.raises(BridgeError, match="in time"):
                await submit
            await ws.send(json.dumps({"type": "result", "id": msg["id"], "gained": 3, "found": 3, "total": 368}))
            await asyncio.sleep(0.1)
        await bridge.close()
        return credited

    assert run(scenario()) == [("alice", 3)]


def test_disconnect_fails_pending_guess_quickly() -> None:
    async def scenario() -> float:
        bridge = GameBridge(port=PORT, timeout=5.0)
        await bridge.start()
        loop = asyncio.get_running_loop()
        try:
            async with connect(f"ws://127.0.0.1:{PORT}", origin=DEFAULT_ORIGIN) as ws:
                await asyncio.sleep(0.05)
                start = loop.time()
                submit = asyncio.create_task(bridge.submit("板橋"))
                await ws.recv()
            with pytest.raises(BridgeError, match="disconnected"):
                await submit
            return loop.time() - start
        finally:
            await bridge.close()

    assert run(scenario()) < 1.0


def test_new_tab_is_served_while_old_tab_hangs() -> None:
    async def scenario() -> dict[str, Any]:
        bridge = GameBridge(port=PORT, timeout=2.0)
        await bridge.start()
        # The old tab never reads again, so it will not answer the close handshake.
        old = await connect(f"ws://127.0.0.1:{PORT}", origin=DEFAULT_ORIGIN, close_timeout=0.1)
        old.transport.pause_reading()
        await asyncio.sleep(0.05)
        ready = asyncio.Event()
        page = asyncio.create_task(fake_page({"板橋": {"gained": 1, "found": 1, "total": 368}}, ready))
        await ready.wait()
        await asyncio.sleep(0.05)
        try:
            return await bridge.submit("板橋")
        finally:
            page.cancel()
            old.transport.abort()
            await bridge.close()

    assert run(scenario())["gained"] == 1


def test_other_origins_are_rejected() -> None:
    async def scenario() -> None:
        bridge = GameBridge(port=PORT)
        await bridge.start()
        try:
            with pytest.raises(InvalidStatus):
                async with connect(f"ws://127.0.0.1:{PORT}", origin="https://evil.example"):
                    pass
        finally:
            await bridge.close()

    run(scenario())
