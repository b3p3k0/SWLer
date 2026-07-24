"""HTTP API routers."""

from fastapi import APIRouter

from swler.api.audio import router as audio_router
from swler.api.radio import router as radio_router
from swler.api.scan import router as scan_router
from swler.api.sources import router as sources_router
from swler.api.stations import router as stations_router
from swler.api.stations_manage import router as stations_manage_router
from swler.api.status import router as status_router
from swler.api.ui import router as ui_router

router = APIRouter()
router.include_router(status_router)
router.include_router(radio_router)
router.include_router(audio_router)
router.include_router(scan_router)
router.include_router(stations_router)
router.include_router(stations_manage_router)
router.include_router(sources_router)
router.include_router(ui_router)
