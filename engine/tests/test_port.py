"""The engine's port must not fall in the range browser engines refuse."""

from __future__ import annotations

import socket

import pytest

from img2agent.__main__ import PORTS, listen_socket

#: https://fetch.spec.whatwg.org/#port-blocking (above 1023)
BLOCKED = {1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566, *range(6665, 6670), 6679, 6697, 10080}


def test_random_port_is_never_blocked() -> None:
    assert not BLOCKED & set(PORTS)
    with listen_socket() as sock:
        assert sock.getsockname()[1] in PORTS


def test_busy_port_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        with listen_socket() as probe:
            free = probe.getsockname()[1]
        choices = iter([taken, free])
        monkeypatch.setattr("img2agent.__main__.secrets.choice", lambda _ports: next(choices))
        with listen_socket() as sock:
            assert sock.getsockname()[1] == free


def test_wanted_port_must_be_free() -> None:
    with listen_socket() as busy:
        busy.listen()
        with pytest.raises(OSError):
            listen_socket(busy.getsockname()[1])
