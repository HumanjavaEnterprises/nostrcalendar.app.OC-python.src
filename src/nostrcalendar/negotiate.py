"""Agent-to-agent scheduling negotiation over Nostr DMs.

Two AI agents, each with their own npub, negotiate a meeting time
for their humans by exchanging encrypted messages.

The messages use the same wire format as booking DMs (see booking.py):
kind 4 events carrying a NIP-44 v2 payload.
"""

import json
from datetime import datetime, timedelta

from nostrkey import Identity
from nostrkey.crypto import encrypt

from ._relay import publish_events
from .availability import (
    compute_free_slots,
    get_availability,
    get_booked_events,
    get_free_slots,
)
from .booking import KIND_DM
from .types import TimeSlot, validate_pubkey_hex


async def propose_times(
    agent_identity: Identity,
    target_pubkey: str,
    relay_url: str,
    dates: list[datetime],
    title: str = "Meeting",
    message: str = "",
) -> str:
    """Propose meeting times by checking the target's availability.

    The agent reads the target's published availability, finds free slots
    across the requested dates, and sends a proposal via encrypted DM.
    Each proposed slot carries start_ts and end_ts (Unix timestamps, UTC)
    next to the wall-clock strings, which are in the target's timezone.

    Args:
        agent_identity: The proposing agent's identity.
        target_pubkey: Hex pubkey of the person/agent to meet with.
        relay_url: Relay to communicate through.
        dates: List of dates to check for availability.
        title: Title for the proposed meeting.
        message: Optional context message.

    Returns:
        The event ID of the proposal DM.
    """
    validate_pubkey_hex(target_pubkey, "target_pubkey")
    # Gather free slots across all requested dates
    available: dict[str, list[dict]] = {}
    for date in dates:
        slots = await get_free_slots(target_pubkey, relay_url, date)
        if slots:
            date_key = date.strftime("%Y-%m-%d")
            available[date_key] = [s.to_dict() for s in slots]

    proposal = {
        "type": "nostrcalendar:proposal",
        "title": title,
        "message": message,
        "available_slots": available,
        "proposer": agent_identity.public_key_hex,
    }

    encrypted = encrypt(
        agent_identity.private_key_hex,
        target_pubkey,
        json.dumps(proposal),
    )

    signed = agent_identity.sign_event(
        kind=KIND_DM,
        content=encrypted,
        tags=[["p", target_pubkey]],
    )

    await publish_events(relay_url, signed)

    return signed.id


async def respond_to_proposal(
    agent_identity: Identity,
    proposer_pubkey: str,
    selected_date: str,
    selected_slot: TimeSlot,
    title: str,
    relay_url: str,
    accept: bool = True,
) -> str:
    """Respond to a meeting proposal by selecting a slot or declining.

    Args:
        agent_identity: The responding agent's identity.
        proposer_pubkey: Hex pubkey of the agent that proposed.
        selected_date: The date string (YYYY-MM-DD) of the selected slot.
        selected_slot: The TimeSlot that was selected.
        title: Meeting title.
        relay_url: Relay to communicate through.
        accept: Whether to accept or decline.

    Returns:
        The event ID of the response DM.
    """
    validate_pubkey_hex(proposer_pubkey, "proposer_pubkey")
    response = {
        "type": "nostrcalendar:proposal_response",
        "accepted": accept,
        "selected_date": selected_date if accept else None,
        "selected_slot": selected_slot.to_dict() if accept else None,
        "title": title,
        "responder": agent_identity.public_key_hex,
    }

    encrypted = encrypt(
        agent_identity.private_key_hex,
        proposer_pubkey,
        json.dumps(response),
    )

    signed = agent_identity.sign_event(
        kind=KIND_DM,
        content=encrypted,
        tags=[["p", proposer_pubkey]],
    )

    await publish_events(relay_url, signed)

    return signed.id


async def find_mutual_availability(
    agent_identity: Identity,
    other_pubkey: str,
    relay_url: str,
    dates: list[datetime],
) -> dict[str, list[TimeSlot]]:
    """Find mutually available time slots between two users.

    Both users must have published their availability rules. Slots are
    compared as UTC instants (start_ts, end_ts), never as wall-clock
    strings, so the two rules may be in different timezones. A slot is
    mutual when both sides offer exactly the same interval.

    Args:
        agent_identity: The agent's identity (used to check its human's availability).
        other_pubkey: Hex pubkey of the other party.
        relay_url: Relay to query.
        dates: Dates to check, as calendar days in the agent's own timezone.

    Returns:
        Dict mapping date strings to lists of mutually free TimeSlots. The
        date and the start/end strings are in the agent's own timezone;
        start_ts and end_ts give the same instants in UTC.
    """
    validate_pubkey_hex(other_pubkey, "other_pubkey")
    own_pubkey = agent_identity.public_key_hex
    own_rule = await get_availability(own_pubkey, relay_url)
    other_rule = await get_availability(other_pubkey, relay_url)
    if own_rule is None or other_rule is None:
        return {}
    own_booked = await get_booked_events(own_pubkey, relay_url)
    other_booked = await get_booked_events(other_pubkey, relay_url)

    one_day = timedelta(days=1)
    mutual: dict[str, list[TimeSlot]] = {}
    for date in dates:
        # The same instant can fall on the previous or next calendar day in
        # the other party's timezone, so look at their neighbouring days too.
        other_instants = {
            (slot.start_ts, slot.end_ts)
            for day in (date - one_day, date, date + one_day)
            for slot in compute_free_slots(other_rule, other_booked, day)
        }
        common = [
            slot
            for slot in compute_free_slots(own_rule, own_booked, date)
            if (slot.start_ts, slot.end_ts) in other_instants
        ]
        if common:
            mutual[date.strftime("%Y-%m-%d")] = common

    return mutual
