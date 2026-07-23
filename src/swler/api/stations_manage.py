"""Station-management endpoints: create, edit, delete/hide, restore.

Pydantic handles types (strict, no extra fields); everything semantic lives in
``StationManager``. All four endpoints are JSON mutations behind the same-origin
guard, including DELETE, which the client sends with a ``{}`` body.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from swler.api.guards import require_same_origin_json
from swler.catalog.manage import (
    ChannelSpec,
    ManageError,
    ScheduleSpec,
    StationCreate,
    StationManager,
    StationUpdate,
)

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ScheduleBody(_Strict):
    id: int | None = None
    days_mask: int | None = None
    start_min: int | None = None
    end_min: int | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    hidden: bool = False

    def to_spec(self) -> ScheduleSpec:
        return ScheduleSpec(
            id=self.id,
            days_mask=self.days_mask,
            start_min=self.start_min,
            end_min=self.end_min,
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            hidden=self.hidden,
            fields_set=frozenset(self.model_fields_set),
        )


class ChannelBody(_Strict):
    id: int | None = None
    frequency_hz: int
    mode: Literal["AM", "USB", "LSB", "CW"]
    label: str | None = None
    hidden: bool = False
    schedules: list[ScheduleBody] = []

    def to_spec(self) -> ChannelSpec:
        return ChannelSpec(
            id=self.id,
            frequency_hz=self.frequency_hz,
            mode=self.mode,
            label=self.label,
            hidden=self.hidden,
            schedules=tuple(schedule.to_spec() for schedule in self.schedules),
        )


class StationCreateBody(_Strict):
    name: str
    country: str | None = None
    notes: str = ""
    tags: list[str] = []
    channels: list[ChannelBody] = []

    def to_spec(self) -> StationCreate:
        return StationCreate(
            name=self.name,
            country=self.country,
            notes=self.notes,
            tags=tuple(self.tags),
            channels=tuple(channel.to_spec() for channel in self.channels),
        )


class StationPatchBody(_Strict):
    name: str | None = None
    country: str | None = None
    notes: str | None = None
    tags: list[str] | None = None
    hidden: bool | None = None
    channels: list[ChannelBody] | None = None

    def to_spec(self) -> StationUpdate:
        return StationUpdate(
            fields_set=frozenset(self.model_fields_set),
            name=self.name,
            country=self.country,
            notes=self.notes,
            tags=None if self.tags is None else tuple(self.tags),
            hidden=self.hidden,
            channels=(
                None
                if self.channels is None
                else tuple(channel.to_spec() for channel in self.channels)
            ),
        )


class EmptyBody(_Strict):
    pass


class StationMergeBody(_Strict):
    duplicate_id: int


def _run(
    request: Request, action: Callable[[StationManager], dict[str, object]]
) -> dict[str, object]:
    with closing(request.app.state.db.connect()) as conn:
        try:
            return action(StationManager(conn))
        except ManageError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/api/stations",
    status_code=201,
    dependencies=[Depends(require_same_origin_json)],
)
def create_station(body: StationCreateBody, request: Request) -> JSONResponse:
    data = _run(request, lambda manager: manager.create(body.to_spec()))
    return JSONResponse(data, status_code=201, headers=_NO_STORE)


@router.patch(
    "/api/stations/{station_id}",
    dependencies=[Depends(require_same_origin_json)],
)
def update_station(
    station_id: int, body: StationPatchBody, request: Request
) -> JSONResponse:
    data = _run(request, lambda manager: manager.update(station_id, body.to_spec()))
    return JSONResponse(data, headers=_NO_STORE)


@router.delete(
    "/api/stations/{station_id}",
    dependencies=[Depends(require_same_origin_json)],
)
def delete_station(
    station_id: int, body: EmptyBody, request: Request
) -> JSONResponse:
    data = _run(request, lambda manager: manager.delete(station_id))
    return JSONResponse(data, headers=_NO_STORE)


@router.post(
    "/api/stations/{station_id}/restore",
    dependencies=[Depends(require_same_origin_json)],
)
def restore_station(
    station_id: int, body: EmptyBody, request: Request
) -> JSONResponse:
    data = _run(request, lambda manager: manager.restore(station_id))
    return JSONResponse(data, headers=_NO_STORE)


@router.post(
    "/api/stations/{station_id}/merge",
    dependencies=[Depends(require_same_origin_json)],
)
def merge_station(
    station_id: int, body: StationMergeBody, request: Request
) -> JSONResponse:
    data = _run(request, lambda manager: manager.merge(station_id, body.duplicate_id))
    return JSONResponse(data, headers=_NO_STORE)
