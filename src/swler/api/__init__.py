"""HTTP API routers."""

from fastapi import APIRouter

from swler.api.audio import router as audio_router
from swler.api.radio import router as radio_router
from swler.api.status import router as status_router

router = APIRouter()
router.include_router(status_router)
router.include_router(radio_router)
router.include_router(audio_router)
