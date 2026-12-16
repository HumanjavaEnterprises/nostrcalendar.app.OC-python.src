"""Relay access for every module: one place for timeouts and trust checks.

Relays are untrusted. The core RelayClient verifies each event's id and
signature; this module adds an overall timeout, checks that every event
matches the filter that was asked for, and treats a rejected publish as an
error.
"""

import asyncio

from nostrkey.relay import RelayClient

#: Seconds allowed for one relay connection (connect, send, receive).
RELAY_TIMEOUT = 15

#: Cap on events collected per query, against relays that never stop sending.
MAX_EVENTS = 1000


def _matches(event, filters: dict) -> bool:
    """True if the event has a kind, author and d-tag the filter asked for."""
    if "kinds" in filters and event.kind not in filters["kinds"]:
        return False
    if "authors" in filters and event.pubkey not in filters["authors"]:
        return False
    if "#d" in filters:
        d_tags = [tag[1] for tag in event.tags if len(tag) >= 2 and tag[0] == "d"]
        if not any(d in filters["#d"] for d in d_tags):
            return False
    return True


async def query_events(relay_url: str, filters: dict, max_events: int = MAX_EVENTS) -> list:
    """Collect the events matching `filters` until EOSE.

    Events are signature-verified by RelayClient.subscribe. Events whose
    kind, author or d-tag does not match the filter are dropped, so a relay
    cannot answer a query about one key with events signed by another.

    Raises:
        asyncio.TimeoutError: If the relay takes longer than RELAY_TIMEOUT.
    """

    async def _fetch() -> list:
        events = []
        async with RelayClient(relay_url) as relay:
            async for event in relay.subscribe([filters]):
                if not _matches(event, filters):
                    continue
                events.append(event)
                if len(events) >= max_events:
                    break
        return events

    return await asyncio.wait_for(_fetch(), timeout=RELAY_TIMEOUT)


async def publish_events(relay_url: str, *events) -> None:
    """Publish signed events over one connection, in order.

    Raises:
        ConnectionError: If the relay rejects an event. Later events are not sent.
        asyncio.TimeoutError: If the relay takes longer than RELAY_TIMEOUT.
    """

    async def _publish() -> None:
        async with RelayClient(relay_url) as relay:
            for event in events:
                if not await relay.publish(event):
                    raise ConnectionError(f"Relay rejected event {event.id}")

    await asyncio.wait_for(_publish(), timeout=RELAY_TIMEOUT)
