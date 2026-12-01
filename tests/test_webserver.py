import asyncio
import json
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from webserver import make_app


def test_serves_university_game_and_data() -> None:
    async def scenario() -> tuple[int, str, int, int, int]:
        async with TestClient(TestServer(make_app())) as client:
            home = await client.get("/", allow_redirects=False)
            index = await client.get("/universities/")
            data = await client.get("/universities/schools.json")
            missing = await client.get("/universities/nope.json")
            return home.status, await home.text(), index.status, data.status, missing.status

    home_status, home_body, index_status, data_status, missing_status = asyncio.run(scenario())
    assert home_status == 200
    assert 'id="tabs"' in home_body
    assert index_status == 200
    assert data_status == 200
    assert missing_status == 404


def test_serves_festival_game_and_data() -> None:
    async def scenario() -> tuple[int, int]:
        async with TestClient(TestServer(make_app())) as client:
            index = await client.get("/festivals/")
            data = await client.get("/festivals/festivals.json")
            return index.status, data.status

    index_status, data_status = asyncio.run(scenario())
    assert index_status == 200
    assert data_status == 200


def test_serves_livehouse_game_and_data() -> None:
    async def scenario() -> tuple[int, int, int]:
        async with TestClient(TestServer(make_app())) as client:
            index = await client.get("/livehouses/")
            script = await client.get("/livehouses/game.js")
            data = await client.get("/livehouses/livehouses.json")
            return index.status, script.status, data.status

    assert asyncio.run(scenario()) == (200, 200, 200)


def test_serves_webp_images_as_images(tmp_path: Path) -> None:
    game = tmp_path / "game"
    game.mkdir()
    (game / "index.html").write_text("<!doctype html>", encoding="utf-8")
    (game / "band.webp").write_bytes(b"RIFF")

    async def scenario() -> str:
        async with TestClient(TestServer(make_app(tmp_path))) as client:
            res = await client.get("/game/band.webp")
            return res.headers["Content-Type"]

    assert asyncio.run(scenario()) == "image/webp"


def test_serves_shared_and_registry() -> None:
    async def scenario() -> tuple[int, int, list[dict[str, object]]]:
        async with TestClient(TestServer(make_app())) as client:
            shared = await client.get("/shared/norm_cases.json")
            registry = await client.get("/shell/games.json")
            return shared.status, registry.status, json.loads(await registry.text())

    shared_status, registry_status, games = asyncio.run(scenario())
    assert shared_status == 200
    assert registry_status == 200
    assert games[0]["key"] == "universities"


def test_registry_lists_all_games_in_order() -> None:
    async def scenario() -> list[dict[str, object]]:
        async with TestClient(TestServer(make_app())) as client:
            res = await client.get("/shell/games.json")
            return json.loads(await res.text())

    games = asyncio.run(scenario())
    assert [g["key"] for g in games] == [
        "universities",
        "livehouses",
        "festivals",
    ]
    assert [g["title"] for g in games] == [
        "全台大專校院",
        "全台 live house",
        "全台音樂祭",
    ]
    assert [g["path"] for g in games] == [f"/{g['key']}/" for g in games]
    assert [g["ready"] for g in games] == [True, True, True]
    assert all(set(g) == {"key", "title", "path", "ready"} for g in games)


def test_responses_ask_browsers_to_revalidate() -> None:
    async def scenario() -> list[str]:
        async with TestClient(TestServer(make_app())) as client:
            paths = ["/", "/universities/game.js", "/shared/norm_cases.json", "/shell/games.json"]
            return [(await client.get(p)).headers.get("Cache-Control", "") for p in paths]

    assert asyncio.run(scenario()) == ["no-cache"] * 4


def test_responses_cannot_be_framed_by_other_sites() -> None:
    async def scenario() -> list[tuple[int, str, str]]:
        async with TestClient(TestServer(make_app())) as client:
            # The shell page, a game page, a shared file, a game file, and a 404 page.
            paths = [
                "/",
                "/universities/",
                "/shared/norm_cases.json",
                "/universities/game.js",
                "/universities/nope.json",
            ]
            responses = [await client.get(p) for p in paths]
            return [
                (r.status, r.headers.get("X-Frame-Options", ""), r.headers.get("Content-Security-Policy", ""))
                for r in responses
            ]

    results = asyncio.run(scenario())
    assert [status for status, _, _ in results] == [200, 200, 200, 200, 404]
    assert all(xfo == "SAMEORIGIN" for _, xfo, _ in results)
    assert all(csp == "frame-ancestors 'self'" for _, _, csp in results)


def test_does_not_serve_files_outside_games() -> None:
    async def scenario() -> list[int]:
        async with TestClient(TestServer(make_app())) as client:
            paths = ["/universities/../../.env", "/shared/../../.env", "/shell/../../.env"]
            return [(await client.get(p)).status for p in paths]

    assert all(status in (403, 404) for status in asyncio.run(scenario()))
