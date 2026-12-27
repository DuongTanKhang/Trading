"""Canonical evidence and half-open UTC intervals."""
from dataclasses import dataclass, asdict
import hashlib
import json


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True, order=True)
class Window:
    start: int
    end: int

    def __post_init__(self):
        if type(self.start) is not int or type(self.end) is not int or self.start >= self.end:
            raise ValueError("INVALID_WINDOW")


@dataclass(frozen=True)
class WeeklyTemplate:
    symbol: str
    request_id: str
    sample_utc_ms: int
    trade: tuple
    quote: tuple


@dataclass(frozen=True)
class SourceDocument:
    url: str
    sha256: str
    retrieved_at_msc: int
    etag: str | None
    last_modified: str | None
    role: str | None = None
    origin: str = "DIRECT_HTTPS"
    expires_at_msc: int | None = None
    captured_at_msc: int | None = None
    imported_at_msc: int | None = None
    verified_scope: str | None = None
    effective_start: str | None = None
    effective_end: str | None = None
    review_state: str | None = None
    original_published_at: str | None = None


@dataclass(frozen=True)
class HolidayOverride:
    day: str
    action: str
    wall_seconds: int | None = None


@dataclass(frozen=True)
class ClockEvidence:
    sample_utc_ms: int
    observed_server_offset_ms: int
    rule: str


@dataclass(frozen=True)
class DatedCalendarProposal:
    payload: dict

    @property
    def id(self):
        return digest(self.payload)


@dataclass(frozen=True)
class CalendarRevision:
    proposal_id: str
    approved_at_msc: int
    generation: int
