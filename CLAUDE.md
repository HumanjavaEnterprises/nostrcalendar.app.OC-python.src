# nostrcalendar

Nostr-native scheduling for OpenClaw AI agents. The Time pillar of the NSE platform.

## Build & Test

```bash
pip install -e ".[dev]"
pytest -v
```

## Structure

- `src/nostrcalendar/`: package source
  - `types.py`: AvailabilityRule, CalendarEvent, BookingRequest, RSVP, TimeSlot, DayOfWeek, BookingStatus, KIND constants, validators
  - `availability.py`: publish/query availability, compute free slots (timezone-aware)
  - `booking.py`: create/accept/decline bookings, cancel events, receive (authenticate) booking requests, send RSVPs (kind 4 DMs with NIP-44 payload)
  - `negotiate.py`: agent-to-agent scheduling negotiation (propose times, respond, find mutual availability)
  - `_relay.py`: the only place that talks to a relay (timeout, filter match check, publish result check)
  - `enclave.py`: CalendarEnclave (NSE orchestrator integration, the Time pillar organ)
- `tests/`: pytest suite
- `clawhub/`: OpenClaw skill metadata
- `examples/`: runnable examples (publish, book, negotiate)

## Conventions

- Python 3.10+, hatchling build, ruff linter (100 char line length)
- Dependency: `nostrkey>=0.3.8` only
- Import matches package name: `pip install nostrcalendar` → `import nostrcalendar`
- All pubkeys validated as 64-char lowercase hex at every entry point
- All timestamps validated to 2020-2100 range, bools rejected
- TimeSlot, CalendarEvent, BookingRequest all enforce start < end
- RSVP status is whitelisted: accepted, declined, tentative
- AvailabilityRule: max 48 windows/day, slot_duration 1-1440, buffer 0-1440, max_per_day 1-1000
- Timezone: IANA validated, null bytes/backslash/path traversal blocked
- Relay queries capped at 1000 events and 15 seconds (`_relay.py`); a rejected publish raises ConnectionError
- `compute_free_slots` respects the rule's timezone (not hardcoded UTC)
- Privacy model: public envelope (times + participant pubkeys in tags) + NIP-44 encrypted content (title, description, location)
- Booking and negotiation DMs are kind 4 events with a NIP-44 v2 payload. Standard NIP-04 clients cannot read them. The wire format is described once, in the booking.py module docstring
- Events from relays are signature-verified by nostrkey's RelayClient.subscribe, and `_relay.query_events` drops events whose kind, author or d-tag does not match the filter
- Booking requests from the network go through `receive_booking` (requester must equal the event signer; request id and expiry checked)
- Calendar time ranges are filtered client-side on the start tag, never with relay since/until (those match created_at)
- Free and proposed slots carry `start_ts`/`end_ts` (UTC); mutual availability intersects those, not the HH:MM strings
- CalendarEnclave.create() takes no required args, which matches NSE orchestrator's pillar detection pattern
- Message type tags use `nostrcalendar:` namespace (booking_request, booking_confirmation, proposal, proposal_response)
- d-tag for availability: `nostrcalendar/availability`
