"""Relay-facing behaviour: untrusted events, timeouts and rejected publishes."""

import asyncio
import json
import time
from datetime import datetime, timezone

import pytest

from nostrkey.events import UnsignedEvent, sign_event

from nostrcalendar import _relay
from nostrcalendar.availability import (
    AVAILABILITY_D_TAG,
    get_availability,
    get_booked_events,
    get_free_slots,
    publish_availability,
)
from nostrcalendar.booking import (
    accept_booking,
    cancel_event,
    create_booking,
    decline_booking,
    send_rsvp,
)
from nostrcalendar.negotiate import (
    find_mutual_availability,
    propose_times,
    respond_to_proposal,
)
from nostrcalendar.types import (
    AvailabilityRule,
    BookingRequest,
    CalendarEvent,
    DayOfWeek,
    KIND_APP_DATA,
    KIND_TIME_CALENDAR_EVENT,
    TimeSlot,
)

RELAY_URL = "wss://relay.test"
MONDAY = datetime(2026, 3, 16)  # a Monday


def _ts(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 3, 16, hour, minute, tzinfo=timezone.utc).timestamp())


def _rule(tz: str = "UTC", start: str = "09:00", end: str = "11:00") -> AvailabilityRule:
    return AvailabilityRule(
        slots={day: [TimeSlot(start, end)] for day in DayOfWeek},
        slot_duration_minutes=60,
        buffer_minutes=0,
        timezone=tz,
    )


def _rule_event(identity, rule: AvailabilityRule, created_at: int | None = None):
    unsigned = UnsignedEvent(
        kind=KIND_APP_DATA,
        content=json.dumps(rule.to_dict()),
        tags=[["d", AVAILABILITY_D_TAG]],
        created_at=created_at or int(time.time()),
    )
    return sign_event(identity.private_key_hex, unsigned)


def _booking_event(identity, start: int, end: int, d_tag: str = "b1"):
    event = CalendarEvent(d_tag=d_tag, title="", start=start, end=end)
    return identity.sign_event(kind=KIND_TIME_CALENDAR_EVENT, content="", tags=event.to_tags())


# --- Finding 1: bookings are matched on their start time, not created_at ---


async def test_booked_events_filter_has_no_since_or_until(bob, fake_relay):
    await get_booked_events(bob.public_key_hex, RELAY_URL, _ts(0), _ts(23))
    assert fake_relay.filters
    for filters in fake_relay.filters:
        assert "since" not in filters
        assert "until" not in filters


async def test_booked_events_are_filtered_on_start_time(bob, fake_relay):
    fake_relay.events = [
        _booking_event(bob, _ts(9), _ts(10), "in"),
        _booking_event(bob, _ts(9) + 7 * 86400, _ts(10) + 7 * 86400, "next-week"),
    ]
    booked = await get_booked_events(bob.public_key_hex, RELAY_URL, _ts(0), _ts(23))
    assert [b.d_tag for b in booked] == ["in"]


async def test_free_slots_exclude_a_booking_made_earlier(bob, fake_relay):
    """The booking event was created today, long after or before the meeting day."""
    fake_relay.events = [_rule_event(bob, _rule()), _booking_event(bob, _ts(9), _ts(10))]
    slots = await get_free_slots(bob.public_key_hex, RELAY_URL, MONDAY)
    assert [s.start for s in slots] == ["10:00"]


# --- Finding 2: kind and author are enforced on what the relay returns ---


async def test_forged_availability_from_another_author_is_ignored(bob, fake_relay):
    mallory = type(bob).generate()
    fake_relay.events = [_rule_event(mallory, _rule(start="00:00", end="23:00"))]
    assert await get_availability(bob.public_key_hex, RELAY_URL) is None


async def test_forged_booking_from_another_author_is_ignored(bob, fake_relay):
    mallory = type(bob).generate()
    fake_relay.events = [_booking_event(mallory, _ts(9), _ts(10))]
    assert await get_booked_events(bob.public_key_hex, RELAY_URL) == []


async def test_event_of_the_wrong_kind_is_ignored(bob, fake_relay):
    wrong_kind = bob.sign_event(
        kind=1, content=json.dumps(_rule().to_dict()), tags=[["d", AVAILABILITY_D_TAG]]
    )
    wrong_d_tag = bob.sign_event(
        kind=KIND_APP_DATA, content=json.dumps(_rule().to_dict()), tags=[["d", "other-app"]]
    )
    fake_relay.events = [wrong_kind, wrong_d_tag]
    assert await get_availability(bob.public_key_hex, RELAY_URL) is None


async def test_newest_availability_event_wins(bob, fake_relay):
    now = int(time.time())
    fake_relay.events = [
        _rule_event(bob, _rule(tz="UTC"), created_at=now - 100),
        _rule_event(bob, _rule(tz="Asia/Tokyo"), created_at=now),
        _rule_event(bob, _rule(tz="Europe/Paris"), created_at=now - 50),
    ]
    rule = await get_availability(bob.public_key_hex, RELAY_URL)
    assert rule.timezone == "Asia/Tokyo"


# --- Finding 4: timeouts and malformed events ---


async def test_query_times_out(bob, fake_relay, monkeypatch):
    async def hang(self, filters):
        await asyncio.sleep(60)
        yield None

    monkeypatch.setattr(fake_relay, "subscribe", hang)
    monkeypatch.setattr(_relay, "RELAY_TIMEOUT", 0.01)
    with pytest.raises(asyncio.TimeoutError):
        await get_booked_events(bob.public_key_hex, RELAY_URL)


async def test_publish_times_out(bob, fake_relay, monkeypatch):
    async def hang(self, event):
        await asyncio.sleep(60)

    monkeypatch.setattr(fake_relay, "publish", hang)
    monkeypatch.setattr(_relay, "RELAY_TIMEOUT", 0.01)
    with pytest.raises(asyncio.TimeoutError):
        await publish_availability(bob, _rule(), RELAY_URL)


async def test_malformed_booking_is_skipped(bob, fake_relay):
    def raw(tags):
        return bob.sign_event(kind=KIND_TIME_CALENDAR_EVENT, content="", tags=tags)

    fake_relay.events = [
        raw([["d", "bad-int"], ["start", "soon"], ["end", str(_ts(10))]]),
        raw([["d", "no-times"]]),
        raw([["start", str(_ts(9))], ["end", str(_ts(10))]]),
        raw([["d", "backwards"], ["start", str(_ts(10))], ["end", str(_ts(9))]]),
        _booking_event(bob, _ts(9), _ts(10), "good"),
    ]
    booked = await get_booked_events(bob.public_key_hex, RELAY_URL)
    assert [b.d_tag for b in booked] == ["good"]


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"slots": {"funday": []}}),
        json.dumps({"slots": {"monday": [{"start": "09:00"}]}}),
        json.dumps({"slots": {"monday": "09:00"}}),
        json.dumps({"timezone": "America"}),
    ],
)
async def test_malformed_availability_is_skipped(bob, fake_relay, content):
    bad = bob.sign_event(kind=KIND_APP_DATA, content=content, tags=[["d", AVAILABILITY_D_TAG]])
    fake_relay.events = [bad]
    assert await get_availability(bob.public_key_hex, RELAY_URL) is None


def test_availability_rule_from_dict_raises_value_error():
    with pytest.raises(ValueError):
        AvailabilityRule.from_dict({"slots": {"funday": []}})
    with pytest.raises(ValueError):
        AvailabilityRule.from_dict([])


def test_calendar_event_from_tags_raises_value_error():
    with pytest.raises(ValueError):
        CalendarEvent.from_tags([["d", "x"]])
    with pytest.raises(ValueError):
        CalendarEvent.from_tags([["d", "x"], ["start", "soon"], ["end", "later"]])


# --- Finding 5: mutual availability across timezones ---


async def test_mutual_availability_compares_utc_instants(alice, bob, fake_relay):
    """Alice is free 09:00 to 11:00 in Vancouver, Bob 17:00 to 19:00 in London.

    On 2026-03-16 Vancouver is UTC-7 and London is UTC+0, so the overlap is
    exactly 17:00 to 18:00 UTC. The wall-clock strings never match.
    """
    fake_relay.events = [
        _rule_event(alice, _rule("America/Vancouver", "09:00", "11:00")),
        _rule_event(bob, _rule("Europe/London", "17:00", "19:00")),
    ]
    mutual = await find_mutual_availability(alice, bob.public_key_hex, RELAY_URL, [MONDAY])
    assert list(mutual) == ["2026-03-16"]
    (slot,) = mutual["2026-03-16"]
    assert (slot.start_ts, slot.end_ts) == (_ts(17), _ts(18))
    assert (slot.start, slot.end) == ("10:00", "11:00")  # Alice's wall clock


async def test_mutual_availability_same_strings_different_zones_do_not_match(
    alice, bob, fake_relay
):
    fake_relay.events = [
        _rule_event(alice, _rule("America/Vancouver", "09:00", "10:00")),
        _rule_event(bob, _rule("Asia/Tokyo", "09:00", "10:00")),
    ]
    assert await find_mutual_availability(alice, bob.public_key_hex, RELAY_URL, [MONDAY]) == {}


async def test_mutual_availability_crosses_the_date_line(alice, bob, fake_relay):
    """Alice's Monday 16:00 in Vancouver is Bob's Tuesday 08:00 in Tokyo."""
    fake_relay.events = [
        _rule_event(alice, _rule("America/Vancouver", "16:00", "17:00")),
        _rule_event(bob, _rule("Asia/Tokyo", "08:00", "09:00")),
    ]
    mutual = await find_mutual_availability(alice, bob.public_key_hex, RELAY_URL, [MONDAY])
    (slot,) = mutual["2026-03-16"]
    assert slot.start_ts == _ts(23)


async def test_free_slots_and_proposals_carry_utc_timestamps(alice, bob, fake_relay):
    from nostrkey.crypto import decrypt

    fake_relay.events = [_rule_event(bob, _rule("America/Vancouver", "09:00", "10:00"))]
    (slot,) = await get_free_slots(bob.public_key_hex, RELAY_URL, MONDAY)
    assert (slot.start_ts, slot.end_ts) == (_ts(16), _ts(17))

    await propose_times(alice, bob.public_key_hex, RELAY_URL, [MONDAY])
    body = json.loads(
        decrypt(bob.private_key_hex, alice.public_key_hex, fake_relay.published[0].content)
    )
    assert body["available_slots"]["2026-03-16"] == [
        {"start": "09:00", "end": "10:00", "start_ts": _ts(16), "end_ts": _ts(17)}
    ]
    assert TimeSlot.from_dict(body["available_slots"]["2026-03-16"][0]) == slot


# --- Finding 6: a relay that rejects the event is an error ---


def _request(alice) -> BookingRequest:
    return BookingRequest(
        requester_pubkey=alice.public_key_hex,
        requested_start=_ts(9),
        requested_end=_ts(10),
    )


@pytest.mark.parametrize(
    "call",
    [
        lambda a, b: publish_availability(b, _rule(), RELAY_URL),
        lambda a, b: create_booking(a, b.public_key_hex, _ts(9), _ts(10), "t", "m", RELAY_URL),
        lambda a, b: accept_booking(b, _request(a), RELAY_URL),
        lambda a, b: decline_booking(b, _request(a), "no", RELAY_URL),
        lambda a, b: cancel_event(b, "abc", RELAY_URL),
        lambda a, b: send_rsvp(a, "abc", b.public_key_hex, "accepted", RELAY_URL),
        lambda a, b: respond_to_proposal(
            b, a.public_key_hex, "2026-03-16", TimeSlot("09:00", "10:00"), "t", RELAY_URL
        ),
    ],
)
async def test_rejected_publish_raises(alice, bob, fake_relay, call):
    fake_relay.accept = False
    with pytest.raises(ConnectionError, match="rejected"):
        await call(alice, bob)
    assert len(fake_relay.published) == 1  # nothing is sent after a rejection
