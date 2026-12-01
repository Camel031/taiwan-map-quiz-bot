"""Serves the self-hosted games in games/ (e.g. http://127.0.0.1:8766/universities/)."""

from __future__ import annotations

import logging
from pathlib import Path

from aiohttp import web

log = logging.getLogger(__name__)

GAMES_DIR = Path(__file__).resolve().parent / "games"
SHELL_DIR = "shell"
SHARED_DIR = "shared"
RESERVED_DIRS = {SHELL_DIR, SHARED_DIR}


# Only pages of this same origin may embed our pages (the shell embeds the games in iframes).
# Without this, another website could embed a page in a hidden iframe whose origin passes the
# bridge allowlist and use the host's Discord connection.
FRAMING_HEADERS = {
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy": "frame-ancestors 'self'",
}


@web.middleware
async def no_stale_cache(request: web.Request, handler) -> web.StreamResponse:  # type: ignore[no-untyped-def]
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        # Error pages (404 and so on) must not be embeddable either.
        exc.headers.update(FRAMING_HEADERS)
        raise
    # Make browsers recheck on every load, so an updated game shows up after a refresh.
    response.headers["Cache-Control"] = "no-cache"
    response.headers.update(FRAMING_HEADERS)
    # aiohttp's own extension table has no WebP entry, so the wristband images would go out as binary.
    if request.path.endswith(".webp"):
        response.content_type = "image/webp"
    return response


def make_app(games_dir: Path = GAMES_DIR) -> web.Application:
    app = web.Application(middlewares=[no_stale_cache])

    shell_index = games_dir / SHELL_DIR / "index.html"
    if shell_index.is_file():

        async def home(_request: web.Request) -> web.StreamResponse:
            return web.FileResponse(shell_index)

        app.router.add_get("/", home)
    else:
        log.warning("shell page %s not found, / will return 404", shell_index)

    # Files used by the shell page and by every game; no index page of their own.
    for name in (SHELL_DIR, SHARED_DIR):
        if (games_dir / name).is_dir():
            app.router.add_static(f"/{name}/", games_dir / name)

    games = (p for p in games_dir.iterdir() if p.name not in RESERVED_DIRS and (p / "index.html").is_file())
    for game in sorted(games):
        index = game / "index.html"

        async def serve_index(_request: web.Request, index: Path = index) -> web.StreamResponse:
            return web.FileResponse(index)

        app.router.add_get(f"/{game.name}/", serve_index)
        app.router.add_static(f"/{game.name}/", game)
    return app


async def start(host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(make_app())
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info("games served on http://%s:%d/", host, port)
    return runner
