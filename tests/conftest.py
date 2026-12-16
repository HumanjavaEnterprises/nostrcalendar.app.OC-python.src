"""Shared fixtures for the test suite.

No live network: RelayClient is replaced by a stub that records
published events in memory and serves canned events to queries.
"""

import socket

import pytest

from nostrkey import Identity


class FakeRelay:
    """In-memory stand-in for nostrkey.relay.RelayClient.

    Records every published event and every subscription filter so tests
    can inspect exactly what would have gone out over the wire. `events`
    are yielded to every subscribe() call, whatever the filter, the way a
    hostile relay could.
    """

    published: list = []
    filters: list = []
    events: list = []
    accept: bool = True

    def __init__(self, relay_url: str):
        self.relay_url = relay_url

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def publish(self, event):
        FakeRelay.published.append(event)
        return FakeRelay.accept

    async def subscribe(self, filters):
        FakeRelay.filters.extend(filters)
        for event in list(FakeRelay.events):
            yield event


@pytest.fixture
def fake_relay(monkeypatch):
    """Patch the one RelayClient the package uses, and return the stub."""
    FakeRelay.published = []
    FakeRelay.filters = []
    FakeRelay.events = []
    FakeRelay.accept = True
    monkeypatch.setattr("nostrcalendar._relay.RelayClient", FakeRelay)
    return FakeRelay


@pytest.fixture
def public_dns(monkeypatch):
    """Resolve every hostname to a public address, so URL checks need no network."""

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture
def alice():
    """The requester / proposing agent."""
    return Identity.generate()


@pytest.fixture
def bob():
    """The calendar owner / responding agent."""
    return Identity.generate()
