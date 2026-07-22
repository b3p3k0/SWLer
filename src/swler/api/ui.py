"""GET / — the server-rendered Listen interface."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

# Resolved from the installed package, never the working directory.
_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

# Approved category vocabulary (fixed until Card 5 adds management).
CATEGORY_TAGS = (
    "International",
    "Music",
    "Religious",
    "Time signals",
    "Numbers",
    "Utilities",
    "Pirates",
    "Aviation",
)

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return _templates.TemplateResponse(
        request,
        "listen.html",
        {
            "app_name": request.app.title,
            "version": version("swler"),
            "category_tags": CATEGORY_TAGS,
        },
    )
