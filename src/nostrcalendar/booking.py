"""Booking management: create, accept, decline, and cancel bookings over Nostr.

Privacy model: calendar event details (title, description, location) are
NIP-44 encrypted in the event content field. Only participants with the
right keys can decrypt. The public envelope (start/end times, participant
pubkeys) remains visible for relay filtering and discoverability.

Wire format of the direct messages: booking requests, confirmations and
declines are kind 4 events whose content is a NIP-44 v2 payload. Kind 4 is
the NIP-04 direct message kind, but the content is NOT NIP-04 ciphertext,
so a standard NIP-04 client cannot read these messages. Only this library
(or another NIP-44 reader that looks at kind 4) can.
"""

import json
import hashlib
import time
from collections.abc import Collection

from nostrkey import Identity
from nostrkey.crypto import encrypt, decrypt
from nostrkey.events import NostrEvent, verify_event

from ._relay import publish_events

from .types import (
    BookingRequest,
    CalendarEvent,
    RSVP,
    KIND_TIME_CALENDAR_EVENT,
    KIND_RSVP,
    validate_pubkey_hex,
)

#: Kind of the direct messages. See the module docstring for the wire format.
KIND_DM = 4

#: Seconds a booking request stays valid when the caller sets no expiry.
BOOKING_REQUEST_TTL = 7 * 24 * 3600


async def create_booking(
    identity: Identity,
    calendar_owner_pubkey: str,
    start: int,
    end: int,
    title: str,
    message: str,
    relay_url: str,
    expires_in: int = BOOKING_REQUEST_TTL,
) -> str:
    """Send a booking request as an encrypted DM to the calendar owner.

    Args:
        identity: The requester's NostrKey identity.
        calendar_owner_pubkey: Hex pubkey of the person being booked.
        start: Unix timestamp for meeting start.
        end: Unix timestamp for meeting end.
        title: Title for the booking.
        message: Message to include. Required; pass "" for none.
        relay_url: Relay to send the request through.
        expires_in: Seconds until the request expires (default 7 days).

    Returns:
        The event ID of the sent booking request.
    """
    validate_pubkey_hex(calendar_owner_pubkey, "calendar_owner_pubkey")
    request = BookingRequest(
        requester_pubkey=identity.public_key_hex,
        requested_start=start,
        requested_end=end,
        title=title,
        message=message,
        expires_at=int(time.time()) + expires_in,
    )

    payload = json.dumps(request.to_dict())
    encrypted = encrypt(identity.private_key_hex, calendar_owner_pubkey, payload)

    signed = identity.sign_event(
        kind=KIND_DM,
        content=encrypted,
        tags=[["p", calendar_owner_pubkey]],
    )

    await publish_events(relay_url, signed)

    return signed.id


def receive_booking(
    identity: Identity,
    event: NostrEvent,
    *,
    handled_ids: Collection[str] = (),
) -> BookingRequest:
    """Turn a received booking request DM into an authenticated BookingRequest.

    This is the only safe way to build a BookingRequest from the network.
    The requester named inside the encrypted payload is attacker-controlled
    text; this function ties it to the key that signed the event.

    Checks, in order: the event id and signature verify, the event is a
    booking DM addressed to `identity`, the content decrypts with the
    signer's key, the payload is a booking request, the payload requester
    equals the signer, the request has not expired, and its id is not in
    `handled_ids`.

    A request from 0.2.7 or earlier has no id and no expiry. Its request id
    is the event id, and it never expires.

    Args:
        identity: The calendar owner's identity.
        event: The received kind 4 event.
        handled_ids: Request ids already accepted or declined, for example
            CalendarEnclave.handled_request_ids. The library keeps no state
            of its own, so replay protection is only as good as this set.

    Returns:
        The BookingRequest, with requester_pubkey equal to event.pubkey.

    Raises:
        ValueError: If any check fails.
    """
    if not verify_event(event):
        raise ValueError("Booking request has an invalid id or signature")
    if event.kind != KIND_DM or ["p", identity.public_key_hex] not in event.tags:
        raise ValueError("Event is not a direct message addressed to this identity")
    try:
        data = json.loads(decrypt(identity.private_key_hex, event.pubkey, event.content))
    except ValueError as exc:
        raise ValueError(f"Booking request could not be decrypted: {exc}") from exc
    if not isinstance(data, dict) or data.get("type") != "nostrcalendar:booking_request":
        raise ValueError("Message is not a booking request")
    data.setdefault("id", event.id)
    request = BookingRequest.from_dict(data)
    if request.requester_pubkey != event.pubkey:
        raise ValueError("Booking request requester does not match the event signer")
    if request.is_expired():
        raise ValueError(f"Booking request {request.request_id} has expired")
    if request.request_id in handled_ids:
        raise ValueError(f"Booking request {request.request_id} was already handled")
    return request


async def accept_booking(
    identity: Identity,
    request: BookingRequest,
    relay_url: str,
) -> tuple[str, str]:
    """Accept a booking request: publish an encrypted calendar event and notify the requester.

    The calendar event's public tags contain only the time range and participant
    pubkeys. The private details (title, description, location) are NIP-44
    encrypted in the content field, readable only by participants.

    Args:
        identity: The calendar owner's identity.
        request: The booking request to accept. Take it from
            receive_booking(), which authenticates the requester; a request
            built from unverified data can name anyone as the requester.
        relay_url: Relay to publish on.

    Returns:
        Tuple of (calendar_event_id, confirmation_dm_id).

    Raises:
        ValueError: If the request has expired.
    """
    if request.is_expired():
        raise ValueError(f"Booking request {request.request_id} has expired")

    # Generate a deterministic d-tag from the booking details
    d_tag = hashlib.sha256(
        f"{request.requester_pubkey}:{request.requested_start}:{request.requested_end}".encode()
    ).hexdigest()[:32]

    cal_event = CalendarEvent(
        d_tag=d_tag,
        title=request.title,
        start=request.requested_start,
        end=request.requested_end,
        description=request.message,
        participants=[request.requester_pubkey],
    )

    # Encrypt private details (title, description, location) for the participant
    private_content = json.dumps(cal_event.to_private_content())
    encrypted_content = encrypt(
        identity.private_key_hex,
        request.requester_pubkey,
        private_content,
    )

    # Publish the calendar event with encrypted content + public time tags
    signed_event = identity.sign_event(
        kind=KIND_TIME_CALENDAR_EVENT,
        content=encrypted_content,
        tags=cal_event.to_tags(),
    )

    # Send confirmation DM
    confirmation = {
        "type": "nostrcalendar:booking_confirmation",
        "status": "accepted",
        "request_id": request.request_id,
        "event_d_tag": d_tag,
        "start": request.requested_start,
        "end": request.requested_end,
        "title": request.title,
    }
    encrypted = encrypt(
        identity.private_key_hex,
        request.requester_pubkey,
        json.dumps(confirmation),
    )

    signed_dm = identity.sign_event(
        kind=KIND_DM,
        content=encrypted,
        tags=[["p", request.requester_pubkey]],
    )

    # Publish both events over a single relay connection
    await publish_events(relay_url, signed_event, signed_dm)

    return signed_event.id, signed_dm.id


def decrypt_calendar_event(
    identity: Identity,
    event_pubkey: str,
    encrypted_content: str,
    tags: list[list[str]],
) -> CalendarEvent:
    """Decrypt a calendar event's private content using your identity.

    Use this when you receive a calendar event from a relay and want to
    read the private details (title, description, location).

    Args:
        identity: Your NostrKey identity (must be a participant).
        event_pubkey: The hex pubkey of the event author.
        encrypted_content: The encrypted content field from the event.
        tags: The public tags from the event.

    Returns:
        A CalendarEvent with both public and private fields populated.
    """
    validate_pubkey_hex(event_pubkey, "event_pubkey")
    decrypted = decrypt(identity.private_key_hex, event_pubkey, encrypted_content)
    try:
        private_content = json.loads(decrypted)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Failed to parse decrypted calendar event content as JSON: {exc}"
        ) from exc
    return CalendarEvent.from_tags_and_content(tags, private_content)


async def decline_booking(
    identity: Identity,
    request: BookingRequest,
    reason: str,
    relay_url: str,
) -> str:
    """Decline a booking request: notify the requester via encrypted DM.

    Args:
        identity: The calendar owner's identity.
        request: The booking request to decline, from receive_booking().
        reason: Reason for declining.
        relay_url: Relay to send through.

    Returns:
        The event ID of the decline notification.
    """
    decline = {
        "type": "nostrcalendar:booking_confirmation",
        "status": "declined",
        "request_id": request.request_id,
        "start": request.requested_start,
        "end": request.requested_end,
        "title": request.title,
        "reason": reason,
    }
    encrypted = encrypt(
        identity.private_key_hex,
        request.requester_pubkey,
        json.dumps(decline),
    )

    signed = identity.sign_event(
        kind=KIND_DM,
        content=encrypted,
        tags=[["p", request.requester_pubkey]],
    )

    await publish_events(relay_url, signed)

    return signed.id


async def cancel_event(
    identity: Identity,
    event_d_tag: str,
    relay_url: str,
) -> str:
    """Cancel a calendar event by publishing a deletion event (NIP-09).

    Args:
        identity: The calendar owner's identity.
        event_d_tag: The d-tag of the event to cancel.
        relay_url: Relay to publish on.

    Returns:
        The event ID of the deletion event.
    """
    signed = identity.sign_event(
        kind=5,
        content="Cancelled",
        tags=[["a", f"{KIND_TIME_CALENDAR_EVENT}:{identity.public_key_hex}:{event_d_tag}"]],
    )

    await publish_events(relay_url, signed)

    return signed.id


async def send_rsvp(
    identity: Identity,
    event_d_tag: str,
    event_pubkey: str,
    status: str,
    relay_url: str,
) -> str:
    """Send an RSVP response to a calendar event (NIP-52).

    Args:
        identity: The responder's identity.
        event_d_tag: The d-tag of the calendar event.
        event_pubkey: The pubkey of the calendar event author.
        status: "accepted", "declined", or "tentative".
        relay_url: Relay to publish on.

    Returns:
        The event ID of the RSVP.
    """
    rsvp = RSVP(
        event_d_tag=event_d_tag,
        event_pubkey=event_pubkey,
        status=status,
    )

    signed = identity.sign_event(
        kind=KIND_RSVP,
        content="",
        tags=rsvp.to_tags(),
    )

    await publish_events(relay_url, signed)

    return signed.id
