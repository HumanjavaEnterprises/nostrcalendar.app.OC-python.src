"""Data types for NostrCalendar: availability rules, calendar events, bookings."""

import re
import secrets
import time
from dataclasses import dataclass, field
from enum import Enum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Nostr event kind constants (shared across modules)
KIND_APP_DATA = 30078  # NIP-78 replaceable event for app-specific data
KIND_TIME_CALENDAR_EVENT = 31923  # NIP-52 time-based calendar event
KIND_RSVP = 31925  # NIP-52 calendar event RSVP

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_PUBKEY_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

# Timestamp boundaries: 2020-01-01 00:00:00 UTC and 2100-01-01 00:00:00 UTC
_MIN_TIMESTAMP = 1_577_836_800
_MAX_TIMESTAMP = 4_102_444_800


def validate_timestamp(value: int, name: str = "timestamp") -> None:
    """Validate that a Unix timestamp is a positive integer within a reasonable range.

    Args:
        value: The timestamp to validate.
        name: Human-readable name for error messages.

    Raises:
        ValueError: If the timestamp is out of range.
    """
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if value < _MIN_TIMESTAMP or value > _MAX_TIMESTAMP:
        raise ValueError(
            f"{name} ({value}) is out of range. "
            f"Must be between {_MIN_TIMESTAMP} (2020-01-01) and {_MAX_TIMESTAMP} (2100-01-01)."
        )


def _validate_timezone(tz_str: str) -> None:
    """Validate a timezone string against the IANA tz database.

    Rejects strings with null bytes or path separators that could be used for
    injection attacks against file-system-backed timezone lookups.

    Args:
        tz_str: The timezone string to validate.

    Raises:
        ValueError: If the timezone is invalid or contains dangerous characters.
    """
    if not isinstance(tz_str, str) or not tz_str:
        raise ValueError("timezone must be a non-empty string")
    # Block null bytes and backslashes (path separator injection)
    if "\x00" in tz_str or "\\" in tz_str:
        raise ValueError(f"timezone contains invalid characters: {tz_str!r}")
    # Block strings that look like path traversal
    if ".." in tz_str:
        raise ValueError(f"timezone contains path traversal: {tz_str!r}")
    # Validate against the IANA tz database. A key that names a directory or
    # a non-zone file ("America", "posix") fails with OSError or ValueError
    # depending on the platform, not ZoneInfoNotFoundError.
    try:
        ZoneInfo(tz_str)
    except (ZoneInfoNotFoundError, KeyError, OSError, ValueError) as exc:
        raise ValueError(f"Unknown timezone: {tz_str!r}") from exc


class DayOfWeek(Enum):
    """Days of the week for availability rules."""
    MONDAY = 0
    TUESDAY = 1
    WEDNESDAY = 2
    THURSDAY = 3
    FRIDAY = 4
    SATURDAY = 5
    SUNDAY = 6


def _validate_time(value: str, name: str = "time") -> None:
    """Validate a time string is in HH:MM 24-hour format."""
    if not isinstance(value, str) or not _TIME_RE.match(value):
        raise ValueError(f"{name} must be in HH:MM 24-hour format (e.g. '09:00'), got {value!r}")


def validate_pubkey_hex(value: str, name: str = "pubkey") -> None:
    """Validate that a value is a 64-character lowercase hex string (Nostr pubkey).

    Args:
        value: The hex string to validate.
        name: Human-readable name for error messages.

    Raises:
        ValueError: If the value is not a valid hex pubkey.
    """
    if not isinstance(value, str) or not _PUBKEY_HEX_RE.match(value):
        raise ValueError(
            f"{name} must be a 64-character lowercase hex string, got {value!r}"
        )


@dataclass
class TimeSlot:
    """A window of availability within a day.

    Times are in 24-hour format, e.g. "09:00", "17:30". On their own they
    are wall-clock times in the timezone of the rule they belong to.

    A slot on a concrete date (a free slot, a proposed slot) also carries
    start_ts and end_ts: the same instants as Unix timestamps (UTC). Use
    those whenever two parties, or two timezones, are involved.
    """
    start: str
    end: str
    start_ts: int | None = None
    end_ts: int | None = None

    def __post_init__(self) -> None:
        _validate_time(self.start, "start")
        _validate_time(self.end, "end")
        if self.start >= self.end:
            raise ValueError(
                f"TimeSlot start ({self.start}) must be before end ({self.end})"
            )
        if self.start_ts is None and self.end_ts is None:
            return
        validate_timestamp(self.start_ts, "start_ts")
        validate_timestamp(self.end_ts, "end_ts")
        if self.start_ts >= self.end_ts:
            raise ValueError(
                f"TimeSlot start_ts ({self.start_ts}) must be before end_ts ({self.end_ts})"
            )

    def to_dict(self) -> dict:
        data: dict = {"start": self.start, "end": self.end}
        if self.start_ts is not None:
            data["start_ts"] = self.start_ts
            data["end_ts"] = self.end_ts
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "TimeSlot":
        return cls(
            start=data["start"],
            end=data["end"],
            start_ts=data.get("start_ts"),
            end_ts=data.get("end_ts"),
        )


@dataclass
class AvailabilityRule:
    """Defines when someone is available for bookings.

    Stored as a replaceable event (kind 30078) with d-tag "nostrcalendar/availability".
    """
    slots: dict[DayOfWeek, list[TimeSlot]] = field(default_factory=dict)
    slot_duration_minutes: int = 30
    buffer_minutes: int = 15
    max_per_day: int = 8
    timezone: str = "UTC"
    title: str = "Available for booking"

    # Upper bounds for integer fields to prevent memory/overflow issues
    _MAX_SLOT_DURATION = 1440  # 24 hours in minutes
    _MAX_BUFFER = 1440
    _MAX_PER_DAY = 1000
    _MAX_WINDOWS_PER_DAY = 48  # Max availability windows per day

    def __post_init__(self) -> None:
        _validate_timezone(self.timezone)
        for day, windows in self.slots.items():
            if len(windows) > self._MAX_WINDOWS_PER_DAY:
                raise ValueError(
                    f"Too many availability windows for {day.name} ({len(windows)}). "
                    f"Maximum is {self._MAX_WINDOWS_PER_DAY} per day."
                )
        if not isinstance(self.slot_duration_minutes, int) or self.slot_duration_minutes < 1:
            raise ValueError(
                f"slot_duration_minutes must be a positive integer, got {self.slot_duration_minutes}"
            )
        if self.slot_duration_minutes > self._MAX_SLOT_DURATION:
            raise ValueError(
                f"slot_duration_minutes ({self.slot_duration_minutes}) exceeds maximum "
                f"of {self._MAX_SLOT_DURATION}"
            )
        if not isinstance(self.buffer_minutes, int) or self.buffer_minutes < 0:
            raise ValueError(
                f"buffer_minutes must be a non-negative integer, got {self.buffer_minutes}"
            )
        if self.buffer_minutes > self._MAX_BUFFER:
            raise ValueError(
                f"buffer_minutes ({self.buffer_minutes}) exceeds maximum of {self._MAX_BUFFER}"
            )
        if not isinstance(self.max_per_day, int) or self.max_per_day < 1:
            raise ValueError(
                f"max_per_day must be a positive integer, got {self.max_per_day}"
            )
        if self.max_per_day > self._MAX_PER_DAY:
            raise ValueError(
                f"max_per_day ({self.max_per_day}) exceeds maximum of {self._MAX_PER_DAY}"
            )

    def to_dict(self) -> dict:
        return {
            "slots": {
                day.name.lower(): [s.to_dict() for s in day_slots]
                for day, day_slots in self.slots.items()
            },
            "slot_duration_minutes": self.slot_duration_minutes,
            "buffer_minutes": self.buffer_minutes,
            "max_per_day": self.max_per_day,
            "timezone": self.timezone,
            "title": self.title,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AvailabilityRule":
        """Parse a rule from untrusted data. Raises ValueError if malformed."""
        try:
            slots = {}
            for day_name, day_slots in data.get("slots", {}).items():
                day = DayOfWeek[day_name.upper()]
                slots[day] = [TimeSlot.from_dict(s) for s in day_slots]
            return cls(
                slots=slots,
                slot_duration_minutes=data.get("slot_duration_minutes", 30),
                buffer_minutes=data.get("buffer_minutes", 15),
                max_per_day=data.get("max_per_day", 8),
                timezone=data.get("timezone", "UTC"),
                title=data.get("title", "Available for booking"),
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"Malformed availability rule: {exc!r}") from exc


class BookingStatus(Enum):
    """Status of a booking request."""
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CANCELLED = "cancelled"


@dataclass
class CalendarEvent:
    """A time-based calendar event (NIP-52 kind 31923).

    Privacy model: start/end times and participant pubkeys are in public tags
    (so relays can filter and participants can discover events). The private
    details (title, description, location) go into the event content field,
    encrypted per-participant using NIP-44.

    What observers see: "pubkey A has something at time X with pubkey B"
    What participants see: "Product roadmap review, Q2 planning, Zoom link"

    Attributes:
        d_tag: Unique identifier for the event (replaceable).
        title: Human-readable title (encrypted in content).
        start: Unix timestamp of event start (public tag).
        end: Unix timestamp of event end (public tag).
        location: Optional location string (encrypted in content).
        description: Optional description (encrypted in content).
        participants: List of pubkeys (hex) invited to the event (public tags).
    """
    d_tag: str
    title: str
    start: int
    end: int
    location: str = ""
    description: str = ""
    participants: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        validate_timestamp(self.start, "start")
        validate_timestamp(self.end, "end")
        if self.start >= self.end:
            raise ValueError(
                f"CalendarEvent start ({self.start}) must be before end ({self.end})"
            )
        for pubkey in self.participants:
            validate_pubkey_hex(pubkey, "participant pubkey")

    def to_tags(self) -> list[list[str]]:
        """Convert to NIP-52 event tags (public envelope only).

        Title, description, and location are NOT included; they go into
        encrypted content via CalendarEvent.to_private_content().
        """
        tags = [
            ["d", self.d_tag],
            ["start", str(self.start)],
            ["end", str(self.end)],
        ]
        for pubkey in self.participants:
            tags.append(["p", pubkey])
        return tags

    def to_private_content(self) -> dict:
        """The private details that get encrypted into the event content."""
        return {
            "title": self.title,
            "description": self.description,
            "location": self.location,
        }

    @classmethod
    def from_tags_and_content(
        cls, tags: list[list[str]], private_content: dict | None = None,
    ) -> "CalendarEvent":
        """Parse from NIP-52 tags + decrypted private content.

        Args:
            tags: The public event tags.
            private_content: The decrypted content dict, or None if
                the viewer doesn't have the key to decrypt.

        Raises:
            ValueError: If the tags or content are malformed.
        """
        try:
            fields: dict = {}
            participants: list[str] = []
            for tag in tags:
                if len(tag) < 2:
                    continue
                if tag[0] == "d":
                    fields["d_tag"] = tag[1]
                elif tag[0] == "start":
                    fields["start"] = int(tag[1])
                elif tag[0] == "end":
                    fields["end"] = int(tag[1])
                elif tag[0] == "p":
                    participants.append(tag[1])
            fields["participants"] = participants

            # Fill in private details if decrypted
            private = private_content or {}
            fields["title"] = private.get("title", "")
            fields["description"] = private.get("description", "")
            fields["location"] = private.get("location", "")

            return cls(**fields)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"Malformed calendar event: {exc!r}") from exc

    @classmethod
    def from_tags(cls, tags: list[list[str]]) -> "CalendarEvent":
        """Parse from NIP-52 event tags (public data only, no decryption)."""
        return cls.from_tags_and_content(tags, None)


_VALID_RSVP_STATUSES = {"accepted", "declined", "tentative"}


@dataclass
class RSVP:
    """An RSVP response to a calendar event (NIP-52 kind 31925).

    Attributes:
        event_d_tag: The d-tag of the calendar event being responded to.
        event_pubkey: The pubkey of the calendar event author.
        status: accepted, declined, or tentative.
    """
    event_d_tag: str
    event_pubkey: str
    status: str = "accepted"

    def __post_init__(self) -> None:
        validate_pubkey_hex(self.event_pubkey, "event_pubkey")
        if self.status not in _VALID_RSVP_STATUSES:
            raise ValueError(
                f"RSVP status must be one of {sorted(_VALID_RSVP_STATUSES)}, "
                f"got {self.status!r}"
            )

    def to_tags(self) -> list[list[str]]:
        return [
            ["d", self.event_d_tag],
            ["a", f"31923:{self.event_pubkey}:{self.event_d_tag}"],
            ["status", self.status],
            ["p", self.event_pubkey],
        ]


@dataclass
class BookingRequest:
    """A request to book a time slot, sent as an encrypted DM.

    The DM is a kind 4 event with a NIP-44 v2 payload (see booking.py).

    requester_pubkey is only trustworthy on a request returned by
    booking.receive_booking(), which checks it against the event signer.
    from_dict() alone parses whatever the payload claims.

    Attributes:
        request_id: Unique id of the request, echoed in the reply. Lets the
            owner refuse a request that was already handled.
        expires_at: Unix timestamp after which the request must not be
            accepted, or None for no expiry.
    """
    requester_pubkey: str
    requested_start: int
    requested_end: int
    title: str = "Meeting"
    message: str = ""
    status: BookingStatus = BookingStatus.PENDING
    request_id: str = field(default_factory=lambda: secrets.token_hex(16))
    expires_at: int | None = None

    def __post_init__(self) -> None:
        validate_pubkey_hex(self.requester_pubkey, "requester_pubkey")
        if not isinstance(self.request_id, str) or not 1 <= len(self.request_id) <= 64:
            raise ValueError("request_id must be a string of 1 to 64 characters")
        if self.expires_at is not None:
            validate_timestamp(self.expires_at, "expires_at")
        validate_timestamp(self.requested_start, "requested_start")
        validate_timestamp(self.requested_end, "requested_end")
        if self.requested_start >= self.requested_end:
            raise ValueError(
                f"BookingRequest start ({self.requested_start}) must be before "
                f"end ({self.requested_end})"
            )

    def is_expired(self, now: float | None = None) -> bool:
        """True if the request has an expiry and it has passed."""
        if self.expires_at is None:
            return False
        return (time.time() if now is None else now) >= self.expires_at

    def to_dict(self) -> dict:
        return {
            "type": "nostrcalendar:booking_request",
            "id": self.request_id,
            "expires_at": self.expires_at,
            "requester": self.requester_pubkey,
            "start": self.requested_start,
            "end": self.requested_end,
            "title": self.title,
            "message": self.message,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BookingRequest":
        """Parse a request from untrusted data. Raises ValueError if malformed.

        This does not authenticate the requester. For a request received
        from a relay, use booking.receive_booking().
        """
        try:
            optional = {"request_id": data["id"]} if "id" in data else {}
            return cls(
                requester_pubkey=data["requester"],
                requested_start=data["start"],
                requested_end=data["end"],
                title=data.get("title", "Meeting"),
                message=data.get("message", ""),
                status=BookingStatus(data.get("status", "pending")),
                expires_at=data.get("expires_at"),
                **optional,
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"Malformed booking request: {exc!r}") from exc
