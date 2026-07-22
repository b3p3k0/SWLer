"""FastAPI application: health endpoint and health page."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from swler.api import router as api_router
from swler.audio.service import AudioService
from swler.catalog.db import initialize_database
from swler.config import Settings
from swler.radio.service import RadioService

_HEALTH_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{app_name}</title>
</head>
<body>
<h1>{app_name}</h1>
<p>Status: ok</p>
<p>Version: {version}</p>
</body>
</html>
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings if settings is not None else Settings()
    app_name = resolved.app_name
    app_version = version("swler")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        app.state.db = initialize_database(resolved)
        radio = RadioService(resolved)
        app.state.radio = radio
        audio = AudioService(resolved, events=radio.events)
        app.state.audio = audio
        radio.start()
        try:
            yield
        finally:
            await audio.stop()  # before radio: radio closes the broadcaster
            await radio.stop()

    app = FastAPI(title=app_name, lifespan=lifespan)
    app.include_router(api_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": app_version}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _HEALTH_PAGE.format(app_name=app_name, version=app_version)

    return app


# Module-level ASGI app with default settings, for `swler.main:app` importers.
app = create_app()
