import argparse
import asyncio
import json
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from websockets.asyncio.client import connect

import webserver
from tools import dev_server
from tools.dev_server import FAKE_GAME_ENTRY, DevBridge, Replayer, games_dir_with_fake, parse_answer, parse_args

PORT = 18765
ORIGIN = "http://127.0.0.1:18766"


def test_parse_answer_splits_at_last_colon() -> None:
    assert parse_answer("甲:Alice") == ("甲", "Alice")
    assert parse_answer("a:b:Carol") == ("a:b", "Carol")


@pytest.mark.parametrize("value", ["甲", ":Alice", "甲:"])
def test_parse_answer_needs_text_and_author(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_answer(value)


def test_args_default_to_test_ports() -> None:
    args = parse_args(["--with-fake-game", "--replay", "甲:A", "乙:B"])
    assert (args.ws_port, args.web_port) == (18765, 18766)
    assert args.with_fake_game
    assert args.replay == [("甲", "A"), ("乙", "B")]


def test_fake_game_is_served_and_listed_last(tmp_path: Path) -> None:
    games_dir = games_dir_with_fake(tmp_path)

    async def scenario() -> tuple[int, int, list[dict[str, object]]]:
        async with TestClient(TestServer(webserver.make_app(games_dir))) as client:
            fake = await client.get("/fake/")
            universities = await client.get("/universities/")
            registry = await client.get("/shell/games.json")
            return fake.status, universities.status, json.loads(await registry.text())

    fake_status, universities_status, games = asyncio.run(scenario())
    assert fake_status == 200
    assert universities_status == 200
    assert games[-1] == FAKE_GAME_ENTRY
    assert [g["key"] for g in games[:-1]] == [g["key"] for g in json.loads(
        (webserver.GAMES_DIR / "shell" / "games.json").read_text(encoding="utf-8")
    )]
    # The real registry is left alone.
    assert "fake" not in (webserver.GAMES_DIR / "shell" / "games.json").read_text(encoding="utf-8")


def test_replay_sends_answers_after_connect_and_prints_results(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dev_server, "FIRST_ANSWER_DELAY", 0)

    async def scenario() -> list[str]:
        bridge = DevBridge(port=PORT, origins=[ORIGIN])
        replayer = Replayer(bridge, [("甲", "Alice"), ("乙", "Bob")], interval=0)
        bridge.on_connect = replayer.restart
        await bridge.start()
        try:
            async with connect(f"ws://127.0.0.1:{PORT}", origin=ORIGIN) as ws:
                await ws.send(json.dumps({"type": "hello", "game": "fake"}))
                first = json.loads(await asyncio.wait_for(ws.recv(), 2))
                result = {"game": "fake", "status": "correct", "gained": 1, "found": 1, "total": 2, "message": "ok"}
                await ws.send(json.dumps({"type": "result", "id": first["id"], **result}))
                second = json.loads(await asyncio.wait_for(ws.recv(), 2))
                await ws.send(json.dumps({"type": "result", "id": second["id"], "error": "game is loading"}))
                await asyncio.sleep(0.1)
            return [first["text"], first["author"], second["text"], second["author"]]
        finally:
            replayer.cancel()
            await bridge.close()

    sent = asyncio.run(scenario())
    assert sent == ["甲", "Alice", "乙", "Bob"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("page connected from 127.0.0.1:")
    assert lines[1:] == [
        "game -> fake",
        "result 甲 (Alice): game=fake status=correct gained=1 found=1/2 message=ok",
        "result 乙 (Bob): game=fake error=game is loading",
    ]
