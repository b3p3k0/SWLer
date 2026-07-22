"""GET /api/stations — narrow read-only projection for the Listen view.

One request-consistent UTC instant evaluates every schedule. Only visible
stations/channels/schedules appear. ``on_air`` is tri-state: true (an active
schedule), false (schedules exist, none active), null (no schedules — unknown,
never implied on-air). Station management mutations arrive in Card 5.
"""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from swler.catalog.models import Channel, Schedule
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)
from swler.catalog.schedule import is_active

router = APIRouter()


@router.get("/api/stations")
def list_stations(request: Request) -> JSONResponse:
    now = datetime.now(UTC)  # one consistent instant for the whole response
    stations: list[dict[str, object]] = []
    with closing(request.app.state.db.connect()) as conn:
        station_repo = StationRepository(conn)
        channel_repo = ChannelRepository(conn)
        schedule_repo = ScheduleRepository(conn)
        tag_repo = TagRepository(conn)
        for station in station_repo.list_all():
            channels = [
                _channel_dict(channel, schedule_repo.list_for_channel(channel.id), now)
                for channel in channel_repo.list_for_station(station.id)
            ]
            stations.append(
                {
                    "id": station.id,
                    "name": station.name,
                    "country": station.country,
                    "tags": [tag.name for tag in tag_repo.tags_for_station(station.id)],
                    "channels": channels,
                }
            )
    # on_air is time-dependent: responses must never be cached.
    return JSONResponse(
        {"stations": stations}, headers={"Cache-Control": "no-store"}
    )


def _channel_dict(
    channel: Channel, schedules: list[Schedule], now: datetime
) -> dict[str, object]:
    on_air: bool | None
    if schedules:
        on_air = any(is_active(schedule, now) for schedule in schedules)
    else:
        on_air = None
    return {
        "id": channel.id,
        "frequency_hz": channel.frequency_hz,
        "mode": channel.mode,
        "label": channel.label,
        "on_air": on_air,
        "schedules": [
            {
                "days_mask": schedule.days_mask,
                "start_min": schedule.start_min,
                "end_min": schedule.end_min,
                "valid_from": schedule.valid_from,
                "valid_to": schedule.valid_to,
            }
            for schedule in schedules
        ],
    }
