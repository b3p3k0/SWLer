"""FastAPI application: health endpoint, API, and the Listen interface."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI
from starlette.staticfiles import StaticFiles

import threading

from swler.api import router as api_router
from swler.audio.service import AudioService
from swler.catalog.db import initialize_database
from swler.catalog.seed import apply_seed
from swler.config import Settings
from swler.radio.service import RadioService
from swler.scan.service import ScanService

# Resolved from the installed package, never the working directory.
_STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings if settings is not None else Settings()
    app_name = resolved.app_name
    app_version = version("swler")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        database = initialize_database(resolved)
        app.state.db = database
        if resolved.seed_catalog:
            with closing(database.connect()) as conn:  # bundled only; no network
                apply_seed(conn)
        app.state.refresh_lock = threading.Lock()
        radio = RadioService(resolved)
        app.state.radio = radio
        scan = ScanService(radio, radio.events)
        app.state.scan = scan
        radio.set_state_observer(scan.radio_state_changed)
        audio = AudioService(
            resolved,
            events=radio.events,
            listener_observer=scan.listener_count_changed,
        )
        app.state.audio = audio
        radio.start()
        try:
            yield
        finally:
            await scan.close()
            radio.set_state_observer(None)
            await audio.stop()  # before radio: radio closes the broadcaster
            await radio.stop()

    app = FastAPI(title=app_name, lifespan=lifespan)
    app.include_router(api_router)
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": app_version}

    return app


# Module-level ASGI app with default settings, for `swler.main:app` importers.
app = create_app()
