"""Strict same-origin APIs for shared scan sets and the active scan run."""

from __future__ import annotations

from contextlib import closing
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from swler.api.guards import require_same_origin_json
from swler.catalog.models import CATEGORY_TAGS, ScanSet
from swler.catalog.repositories import (
    InvalidScanSetError,
    ScanSetConflictError,
    ScanSetNotFoundError,
    ScanSetRepository,
)
from swler.scan.queue import (
    build_category_queue,
    build_quick_queue,
    build_saved_queue,
)
from swler.scan.service import ScanActiveError, ScanService, ScanStateError

router = APIRouter()


class ScanSetBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    dwell_seconds: int = 15
    loop: bool = True
    channel_ids: list[int] = Field(default_factory=list)
    kind: Literal["channels", "category"] = "channels"
    tags: list[str] = Field(default_factory=list)
    include_watch: bool = True


class QuickSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["quick"]
    q: str = ""
    tag: str | None = None
    include_watch: bool = False

    @field_validator("q")
    @classmethod
    def query_length(cls, value: str) -> str:
        if len(value) > 200:
            raise ValueError("q may contain at most 200 characters")
        return value

    @field_validator("tag")
    @classmethod
    def known_tag(cls, value: str | None) -> str | None:
        if value is not None and value not in CATEGORY_TAGS:
            raise ValueError(f"unknown tag: {value}")
        return value


class CategorySource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["category"]
    tags: list[str]
    include_watch: bool = True

    @field_validator("tags")
    @classmethod
    def known_tags(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("tags must name at least one category")
        if len(set(value)) != len(value):
            raise ValueError("tags must not repeat")
        for tag in value:
            if tag not in CATEGORY_TAGS:
                raise ValueError(f"unknown tag: {tag}")
        return value


class SetSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["set"]
    scan_set_id: int

    @field_validator("scan_set_id")
    @classmethod
    def positive_id(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("scan_set_id must be positive")
        return value


ScanSource = Annotated[
    QuickSource | CategorySource | SetSource, Field(discriminator="kind")
]


class ScanStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source: ScanSource
    dwell_seconds: int
    loop: bool
    replace_active: bool = False
    passbands: dict[str, int] = Field(default_factory=dict)


class ScanControlBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["pause", "resume", "next", "previous", "stop"]


class EmptyBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


@router.get("/api/scan-sets")
def list_scan_sets(request: Request) -> dict[str, object]:
    with closing(request.app.state.db.connect()) as conn:
        repo = ScanSetRepository(conn)
        return {"scan_sets": [_scan_set_dict(repo, item) for item in repo.list_all()]}


@router.get("/api/scan-sets/{scan_set_id}")
def get_scan_set(scan_set_id: int, request: Request) -> dict[str, object]:
    with closing(request.app.state.db.connect()) as conn:
        repo = ScanSetRepository(conn)
        item = repo.get(scan_set_id)
        if item is None:
            raise HTTPException(status_code=404, detail="scan set not found")
        return _scan_set_dict(repo, item)


@router.post(
    "/api/scan-sets",
    dependencies=[Depends(require_same_origin_json)],
    status_code=201,
)
def create_scan_set(body: ScanSetBody, request: Request) -> dict[str, object]:
    with closing(request.app.state.db.connect()) as conn:
        repo = ScanSetRepository(conn)
        try:
            item = repo.create(
                body.name,
                body.dwell_seconds,
                body.loop,
                body.channel_ids,
                kind=body.kind,
                tags=body.tags,
                include_watch=body.include_watch,
            )
        except ScanSetConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except InvalidScanSetError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _scan_set_dict(repo, item)


@router.patch(
    "/api/scan-sets/{scan_set_id}",
    dependencies=[Depends(require_same_origin_json)],
)
def replace_scan_set(
    scan_set_id: int, body: ScanSetBody, request: Request
) -> dict[str, object]:
    with closing(request.app.state.db.connect()) as conn:
        repo = ScanSetRepository(conn)
        try:
            item = repo.replace(
                scan_set_id,
                name=body.name,
                dwell_seconds=body.dwell_seconds,
                loop=body.loop,
                channel_ids=body.channel_ids,
                kind=body.kind,
                tags=body.tags,
                include_watch=body.include_watch,
            )
        except ScanSetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ScanSetConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except InvalidScanSetError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _scan_set_dict(repo, item)


@router.delete(
    "/api/scan-sets/{scan_set_id}",
    dependencies=[Depends(require_same_origin_json)],
    status_code=204,
)
def delete_scan_set(
    scan_set_id: int, body: EmptyBody, request: Request
) -> Response:
    with closing(request.app.state.db.connect()) as conn:
        if not ScanSetRepository(conn).delete(scan_set_id):
            raise HTTPException(status_code=404, detail="scan set not found")
    return Response(status_code=204)


@router.post(
    "/api/scan/start", dependencies=[Depends(require_same_origin_json)]
)
async def start_scan(body: ScanStartBody, request: Request) -> dict[str, object]:
    service: ScanService = request.app.state.scan
    if not request.app.state.radio.state.connected:
        raise HTTPException(status_code=503, detail="radio disconnected")
    with closing(request.app.state.db.connect()) as conn:
        if isinstance(body.source, QuickSource):
            queue = build_quick_queue(
                conn,
                q=body.source.q,
                tag=body.source.tag,
                include_watch=body.source.include_watch,
            )
        elif isinstance(body.source, CategorySource):
            queue = build_category_queue(
                conn,
                tags=body.source.tags,
                include_watch=body.source.include_watch,
            )
        else:
            if ScanSetRepository(conn).get(body.source.scan_set_id) is None:
                raise HTTPException(status_code=404, detail="scan set not found")
            queue = build_saved_queue(conn, body.source.scan_set_id)
    capabilities = request.app.state.radio.state.capabilities
    if capabilities is not None and capabilities.discovered:
        supported_modes = set(capabilities.modes)
        queue = [item for item in queue if item.mode in supported_modes]
    try:
        state = await service.start(
            queue,
            source=body.source.model_dump(),
            dwell_seconds=body.dwell_seconds,
            loop=body.loop,
            passbands=body.passbands,
            replace_active=body.replace_active,
            listener_count=request.app.state.audio.state.listeners,
        )
    except ScanActiveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScanStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return state.as_dict()


@router.post(
    "/api/scan/control", dependencies=[Depends(require_same_origin_json)]
)
async def control_scan(
    body: ScanControlBody, request: Request
) -> dict[str, object]:
    service: ScanService = request.app.state.scan
    try:
        if body.action == "pause":
            state = await service.pause()
        elif body.action == "resume":
            state = await service.resume()
        elif body.action == "next":
            state = await service.next()
        elif body.action == "previous":
            state = await service.previous()
        else:
            state = await service.stop()
    except ScanStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return state.as_dict()


def _scan_set_dict(repo: ScanSetRepository, item: ScanSet) -> dict[str, object]:
    channel_ids = repo.channel_ids(item.id)
    return {
        "id": item.id,
        "name": item.name,
        "dwell_seconds": item.dwell_seconds,
        "loop": item.loop,
        "kind": item.kind,
        "tags": list(item.tags),
        "include_watch": item.include_watch,
        "channel_ids": channel_ids,
        "channel_count": len(channel_ids),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }
