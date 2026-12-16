# NostrCalendar for OpenClaw

**Give your AI agent a calendar.**

Nostr-native scheduling that lets AI agents manage availability, book meetings, and negotiate times, all over relays, no centralized server. Think Calendly, but sovereign.

## Why?

Scheduling is one of the most common things humans delegate. But every scheduling tool today is a walled garden: your availability lives on someone else's server, behind someone else's login.

NostrCalendar stores availability as Nostr events on your relay. Your AI agent reads and writes these events with its own keypair. Two agents can negotiate a meeting for their humans without either human lifting a finger.

**What your agent can do:**
- Publish and update availability schedules
- Check anyone's free slots on any relay
- Send encrypted booking requests via DM
- Accept, decline, or cancel meetings
- Negotiate times with other agents (agent-to-agent)
- Find mutual availability across multiple days

## Install

```bash
pip install nostrcalendar
```

> **v0.2.4: part of the coordinated 2026-07 correctness release** (staged, pending PyPI publish). The whole Nostr library family was audited together and every package is now verified against a shared spine of known-answer test vectors (NIP-44 v2, NIP-49, NIP-19 TLV, BIP-340) so encode/decode bugs can't hide inside self-round-trip tests. This release fixes the encrypt/decrypt argument order so every booking and negotiation flow actually publishes. See [`CHANGELOG.md`](./CHANGELOG.md).

## Quick Start

```python
import asyncio
from nostrkey import Identity
from nostrcalendar import (
    AvailabilityRule, DayOfWeek, TimeSlot,
    publish_availability, get_free_slots, create_booking,
)
from datetime import datetime

async def main():
    identity = Identity.generate()
    relay = "wss://nos.lol"

    # Publish availability
    rule = AvailabilityRule(
        slots={
            DayOfWeek.MONDAY: [TimeSlot("09:00", "12:00"), TimeSlot("14:00", "17:00")],
            DayOfWeek.WEDNESDAY: [TimeSlot("10:00", "16:00")],
        },
        slot_duration_minutes=30,
        buffer_minutes=15,
        timezone="America/Vancouver",
    )
    await publish_availability(identity, rule, relay)

    # Check someone's availability
    slots = await get_free_slots("their_pubkey_hex", relay, datetime(2026, 3, 15))
    for slot in slots:
        print(f"{slot.start} - {slot.end}")

asyncio.run(main())
```

For a long-lived agent, load the identity from the encrypted file that nostrkey writes: `Identity.load("my-identity.nostrkey", passphrase=os.environ["NOSTRKEY_PASSPHRASE"])`. A raw `NOSTR_NSEC` environment variable with `Identity.from_nsec` still works as a fallback.

`slot.start` and `slot.end` are wall-clock times in the calendar owner's timezone. `slot.start_ts` and `slot.end_ts` are the same instants as Unix timestamps (UTC); book with those.

## Receiving a Booking Request

```python
from nostrcalendar import receive_booking, accept_booking

# event is the kind 4 event you received from the relay
request = receive_booking(identity, event)   # raises ValueError if not authentic
await accept_booking(identity, request, relay)
```

`receive_booking` verifies the event signature, decrypts the payload, and rejects it unless the requester named in the payload is the key that signed the event. It also rejects expired requests and request ids you pass in `handled_ids`.

## Agent-to-Agent Negotiation

```python
from nostrcalendar import find_mutual_availability
from datetime import datetime, timedelta

dates = [datetime(2026, 3, d) for d in range(15, 20)]
mutual = await find_mutual_availability(my_agent, other_pubkey, relay, dates)

for date, slots in mutual.items():
    print(f"{date}: {', '.join(f'{s.start}-{s.end}' for s in slots)}")
```

Slots are compared as UTC instants, so the two calendars can be in different timezones. The returned slots are labelled in your own timezone and carry `start_ts` / `end_ts`.

## Security

- Events from relays are verified (id and signature, by nostrkey 0.3.8) and must match the kind and author that were asked for. Malformed events are skipped.
- Relay calls time out after 15 seconds. A publish the relay rejects raises `ConnectionError`.
- Relay URLs must be `wss://`.
- Booking and negotiation messages are kind 4 events with a NIP-44 v2 payload. Only this library, or another NIP-44 reader that looks at kind 4, can read them.

## NIPs Implemented

| NIP | Purpose |
|-----|---------|
| NIP-01 | Basic event structure |
| NIP-04 | Kind 4 only: the DM kind used for booking and negotiation messages. The content is NIP-44, so standard NIP-04 clients cannot read it |
| NIP-44 | Encryption of DM payloads and calendar event content |
| NIP-09 | Event deletion (cancellations) |
| NIP-52 | Calendar events & RSVPs |
| NIP-78 | App-specific data (availability rules) |

## OpenClaw Skill

NostrCalendar is published on [ClawHub](https://loginwithnostr.com/python-agents) as the `nostrcalendar` skill. Install it in your OpenClaw agent to give it scheduling capabilities.

## License

MIT. Humanjava Enterprises Inc.

---

## Support

☕ If this project saved you time or taught you something, you can [buy me a coffee](https://buymeacoffee.com/vveerrgg). Built and shared freely by [@vveerrgg](https://github.com/vveerrgg).
