# Changelog

## [0.2.9] - 2026-12-16

### Changed

- Docs and package metadata use neutral AI agent wording. Homepage and Documentation now point to https://nse.dev/nostrcalendar.html.
- `create_booking` docstring: `message` is required (pass `""` for none), not optional.
- `get_availability` docstring now describes the limit 1 query and the None result when nothing parses.

## [0.2.8] - 2026-12-16

### Security

Requires `nostrkey>=0.3.8`, which verifies the id and signature of every event a relay returns and accepts `wss://` relays only. Read the first three items before upgrading.

- **Free slots no longer miss existing bookings.** `get_booked_events` sent its time range to the relay as `since`/`until`, which match `created_at` (when a booking was made), not the meeting time. Bookings made on an earlier day were missed and their slots were offered again. The range is now applied client-side to each event's start tag and is no longer sent to the relay.
- **Relay events must match the query.** Events whose kind, author or d-tag differ from the filter are dropped, so a relay cannot answer a query about one key with events signed by another. `get_availability` uses the newest matching event.
- **Booking requesters are authenticated.** New `receive_booking(identity, event, handled_ids=())` verifies the event, decrypts it with the signer's key, and rejects it unless the requester named in the payload is the signer. Use it for every request that comes from a relay; `BookingRequest.from_dict` alone trusts the payload. `accept_booking` and `decline_booking` are unchanged in signature and should be given the request that `receive_booking` returns.
- Booking requests carry a request id (`id`) and an expiry (`expires_at`, 7 days by default, `create_booking(expires_in=...)`). `receive_booking` and `accept_booking` reject expired requests, and `receive_booking` rejects ids in `handled_ids`. Replies echo `request_id`. A request from 0.2.7 or earlier has neither field: its id is the event id and it does not expire.
- Relay calls time out after 15 seconds (`asyncio.TimeoutError`).
- A malformed event is skipped and no longer aborts the query. `AvailabilityRule.from_dict`, `CalendarEvent.from_tags` and `BookingRequest.from_dict` raise `ValueError` for malformed input (before: `KeyError`, `TypeError` or `AttributeError`). `get_availability` returns None when no event parses (before: `ValueError` on bad JSON).
- A publish that the relay rejects raises `ConnectionError`. Before, the result was ignored and the event id was returned as if it had been stored.
- Mutual availability is computed on UTC instants. `find_mutual_availability` used to intersect `"HH:MM"` strings from two rules that could be in different timezones.
- `CalendarEnclave` validates its relay URL with nostrkey's `validate_relay_url` (`wss://` only, no private or reserved addresses).
- Timezone keys that name a directory or a non-zone file, such as `"America"`, raise a clean `ValueError`.

### Changed

- `TimeSlot` has optional `start_ts` and `end_ts` (Unix timestamps, UTC). `compute_free_slots`, `get_free_slots`, `find_mutual_availability` and the slots inside a proposal set them, so a slot on a concrete date is unambiguous. The `"HH:MM"` strings are unchanged.
- `find_mutual_availability` reads each party's rule and bookings once, not once per date.
- `compute_free_slots` skips a slot whose start falls in a daylight saving gap (a wall-clock time that does not exist that day).
- Docs now state the wire format exactly: booking and negotiation messages are kind 4 events with a NIP-44 v2 payload. Kind 4 is the NIP-04 DM kind, but the content is not NIP-04 ciphertext, and standard NIP-04 clients cannot read it. The wire format itself is unchanged.
- Docs and examples load the identity from the encrypted identity file (`Identity.load` with `NOSTRKEY_PASSPHRASE`) as the primary path. `NOSTR_NSEC` still works as a fallback.
- The SKILL text about timezone conversion now describes what the library does.
- Runtime dependency floor raised from `nostrkey>=0.3.6` to `nostrkey>=0.3.8`.

### Added

- `receive_booking`, `BookingRequest.request_id`, `BookingRequest.expires_at`, `BookingRequest.is_expired`.
- `CalendarEnclave.mark_request_handled` and `CalendarEnclave.handled_request_ids`.

## [0.2.7] - 2026-12-16

### Changed

- Adopted the shared open source repo standard: SECURITY.md with private GitHub reporting, CONTRIBUTING.md, CODE_OF_CONDUCT.md, issue and pull request templates, and a Support section in the README. All contact goes through GitHub.
- Punctuation cleanup across docs, comments and messages. No behavior change.

## [0.2.6] - 2026-12-16

### Fixed

- Replaced the retired NostrKeep relay default with `wss://nos.lol` (alternative: `wss://relay.damus.io`) in the README, examples and SKILL docs. Calendar data (kinds 30078, 31923, 31925), booking DMs (kind 4) and deletions (kind 5) belong on a public relay for stored data. Added a test that fails if a shipped file names the retired relay.

## [0.2.5] - 2026-07-21

### Security

- **Transitive `cryptography` CVE fix.** `cryptography` reaches this package
  only via `nostrkey`, which previously capped `cryptography<45.0` and shipped
  the vulnerable 44.0.3 (four advisories: PYSEC-2026-35, PYSEC-2026-2141,
  GHSA-537c-gmf6-5ccf, and a related OpenSSL fix). The `nostrkey` floor is
  raised to `>=0.3.5`, whose lifted ceiling resolves `cryptography` 49.0.0.

### Changed

- Runtime dependency floor raised from `nostrkey>=0.3.4` to `nostrkey>=0.3.5`.
  Verified against the local nostrkey 0.3.5 build: full suite and `pip-audit`
  green on `cryptography` 49.

## [0.2.4] - 2026-07-19

Version-drift reconciliation. PyPI published 0.2.3 from another machine
*without* the 0.2.2 encrypt/decrypt argument-order fix, so 0.2.3 shipped the
old (broken) call order while also bumping the runtime to `nostrkey>=0.3.0`
(whose `encrypt`/`decrypt` take the key first). This release supersedes 0.2.3:
it keeps the corrected argument order from 0.2.2 and folds in the good parts of
0.2.3.

### Fixed

- Superseded PyPI 0.2.3, which regressed `booking.py`/`negotiate.py` to the
  pre-0.2.2 argument order (plaintext passed where the private key belongs).
  The corrected order, `encrypt(sender_nsec, recipient_npub, plaintext)` /
  `decrypt(recipient_nsec, sender_npub, ciphertext)`, is retained.

### Added

- `tests/test_security.py`: repr redaction, input validation, and dataclass
  bounds coverage (carried forward from 0.2.3).

### Changed

- Runtime dependency pinned to `nostrkey>=0.3.0` (matches the key-first
  `nostrkey.crypto` signatures the fixed call sites rely on).
- ClawHub metadata refreshed to the 0.2.3 wording (summary, `time-awareness`
  tag, `NOSTR_NSEC`/`NOSTR_RELAY` env descriptors, `identity` category).

## [0.2.2] - 2026-07-17

### Fixed

- **Critical:** `encrypt()`/`decrypt()` were called with arguments in the wrong
  order everywhere in `booking.py` and `negotiate.py`. `nostrkey.crypto` expects
  `encrypt(sender_nsec, recipient_npub, plaintext)` and
  `decrypt(recipient_nsec, sender_npub, ciphertext)`, but the plaintext/ciphertext
  was being passed as the private key. Every encrypted operation (
  `create_booking`, `accept_booking`, `decline_booking`, `decrypt_calendar_event`,
  `propose_times`, `respond_to_proposal`) crashed with `ValueError` on first use
  and never published. All seven call sites reordered to match the nostrkey
  signatures.

### Added

- Test coverage for the previously untested booking and negotiation flows:
  - A→B encrypt/decrypt round-trip with two identities.
  - End-to-end `create_booking` / `accept_booking` / `decline_booking` /
    `cancel_event` / `send_rsvp` against a stubbed relay, asserting the recipient
    can actually decrypt each published payload.
  - `propose_times` / `respond_to_proposal` (accept and decline) with stubbed
    relay and availability, with no live network anywhere in the suite.

## 0.2.1

- Previous release (no changelog kept before 0.2.2).
