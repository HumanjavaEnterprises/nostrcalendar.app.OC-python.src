"""receive_booking: the requester of a booking request is authenticated."""

import json
import time

import pytest

from nostrkey import Identity
from nostrkey.crypto import decrypt, encrypt

from nostrcalendar import receive_booking
from nostrcalendar.booking import accept_booking, create_booking, decline_booking
from nostrcalendar.enclave import CalendarEnclave
from nostrcalendar.types import BookingRequest

RELAY_URL = "wss://relay.test"
START = 1_780_000_000
END = START + 3600


async def _sent_request(alice, bob, fake_relay, **kwargs):
    await create_booking(alice, bob.public_key_hex, START, END, "Coffee", "hi", RELAY_URL, **kwargs)
    return fake_relay.published[-1]


def _dm(sender, recipient, payload: dict):
    content = encrypt(sender.private_key_hex, recipient.public_key_hex, json.dumps(payload))
    return sender.sign_event(kind=4, content=content, tags=[["p", recipient.public_key_hex]])


async def test_receive_booking_returns_the_authenticated_request(alice, bob, fake_relay):
    event = await _sent_request(alice, bob, fake_relay)
    request = receive_booking(bob, event)
    assert request.requester_pubkey == alice.public_key_hex == event.pubkey
    assert (request.requested_start, request.requested_end) == (START, END)
    assert request.title == "Coffee"
    assert request.request_id
    assert request.expires_at > time.time()


async def test_receive_booking_rejects_a_forged_requester(alice, bob, fake_relay):
    """Mallory signs the DM but names Alice as the requester in the payload."""
    mallory = Identity.generate()
    payload = BookingRequest(
        requester_pubkey=alice.public_key_hex, requested_start=START, requested_end=END
    ).to_dict()
    with pytest.raises(ValueError, match="requester"):
        receive_booking(bob, _dm(mallory, bob, payload))


async def test_receive_booking_rejects_a_tampered_event(alice, bob, fake_relay):
    event = await _sent_request(alice, bob, fake_relay)
    event.sig = "0" * 128
    with pytest.raises(ValueError, match="signature"):
        receive_booking(bob, event)


async def test_receive_booking_rejects_other_messages(alice, bob, fake_relay):
    with pytest.raises(ValueError):
        receive_booking(bob, _dm(alice, bob, {"type": "nostrcalendar:proposal"}))
    with pytest.raises(ValueError):
        receive_booking(bob, _dm(alice, bob, {"type": "nostrcalendar:booking_request"}))
    with pytest.raises(ValueError):
        receive_booking(bob, alice.sign_event(kind=4, content="garbage", tags=[]))
    carol = Identity.generate()
    event = await _sent_request(alice, bob, fake_relay)
    with pytest.raises(ValueError):
        receive_booking(carol, event)  # not addressed to Carol


async def test_receive_booking_rejects_an_expired_request(alice, bob, fake_relay):
    payload = BookingRequest(
        requester_pubkey=alice.public_key_hex,
        requested_start=START,
        requested_end=END,
        expires_at=int(time.time()) - 60,
    ).to_dict()
    with pytest.raises(ValueError, match="expired"):
        receive_booking(bob, _dm(alice, bob, payload))


async def test_receive_booking_rejects_a_handled_request_id(alice, bob, fake_relay):
    event = await _sent_request(alice, bob, fake_relay)
    enclave = CalendarEnclave.create()
    request = receive_booking(bob, event, handled_ids=enclave.handled_request_ids)
    enclave.mark_request_handled(request.request_id)
    with pytest.raises(ValueError, match="already handled"):
        receive_booking(bob, event, handled_ids=enclave.handled_request_ids)


async def test_request_without_an_id_uses_the_event_id(alice, bob, fake_relay):
    """Requests from 0.2.7 and earlier carry no id and no expiry."""
    payload = {
        "type": "nostrcalendar:booking_request",
        "requester": alice.public_key_hex,
        "start": START,
        "end": END,
    }
    event = _dm(alice, bob, payload)
    request = receive_booking(bob, event)
    assert request.request_id == event.id
    assert request.expires_at is None
    with pytest.raises(ValueError, match="already handled"):
        receive_booking(bob, event, handled_ids={event.id})


async def test_accept_refuses_an_expired_request(alice, bob, fake_relay):
    request = BookingRequest(
        requester_pubkey=alice.public_key_hex,
        requested_start=START,
        requested_end=END,
        expires_at=int(time.time()) - 60,
    )
    with pytest.raises(ValueError, match="expired"):
        await accept_booking(bob, request, RELAY_URL)
    assert fake_relay.published == []


async def test_replies_go_to_the_authenticated_requester_with_the_request_id(
    alice, bob, fake_relay
):
    request = receive_booking(bob, await _sent_request(alice, bob, fake_relay))
    await accept_booking(bob, request, RELAY_URL)
    await decline_booking(bob, request, "changed my mind", RELAY_URL)
    for dm in (fake_relay.published[2], fake_relay.published[3]):
        assert ["p", alice.public_key_hex] in dm.tags
        body = json.loads(decrypt(alice.private_key_hex, bob.public_key_hex, dm.content))
        assert body["request_id"] == request.request_id


def test_booking_request_ids_are_unique_and_roundtrip(alice):
    a = BookingRequest(alice.public_key_hex, START, END, expires_at=START)
    b = BookingRequest(alice.public_key_hex, START, END)
    assert a.request_id != b.request_id
    restored = BookingRequest.from_dict(a.to_dict())
    assert (restored.request_id, restored.expires_at) == (a.request_id, START)
    with pytest.raises(ValueError):
        BookingRequest.from_dict({"requester": alice.public_key_hex})
    with pytest.raises(ValueError):
        BookingRequest(alice.public_key_hex, START, END, request_id="")
