"""Which address the demo cap counts, and that forged headers can't change it (AC23, R31, R32)."""

import re
from pathlib import Path

import pytest
from fastapi import Request
from pydantic import SecretStr

from supportops.config import Settings
from supportops.demo.client_ip import client_ip, hash_ip, hashed_client_ip

REPO_ROOT = Path(__file__).resolve().parents[3]
SOCKET = "192.0.2.10"


def request(*forwarded: str, socket: str | None = SOCKET) -> Request:
    """A request with any number of X-Forwarded-For header lines."""
    return Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", value.encode("latin-1")) for value in forwarded],
            "client": (socket, 1234) if socket is not None else None,
        }
    )


# AC23 (0 proxies: the header is never read)
def test_without_proxies_the_header_is_ignored() -> None:
    assert client_ip(request("198.51.100.1"), 0) == SOCKET


# AC23 (a proxy appends on the right; anything further left was sent by the client)
@pytest.mark.parametrize(
    ("header", "proxies", "expected"),
    [
        ("198.51.100.1", 1, "198.51.100.1"),
        ("1.1.1.1, 2.2.2.2, 198.51.100.1", 1, "198.51.100.1"),
        ("1.1.1.1, 198.51.100.1, 10.0.0.1", 2, "198.51.100.1"),
        ("  198.51.100.1  ", 1, "198.51.100.1"),
    ],
)
def test_the_nth_entry_from_the_right_is_used(header: str, proxies: int, expected: str) -> None:
    assert client_ip(request(header), proxies) == expected


# Some proxies add a second header line instead of extending the first; order is the same.
def test_repeated_headers_count_as_one_list() -> None:
    assert client_ip(request("1.1.1.1", "198.51.100.1"), 1) == "198.51.100.1"


# AC23 (bad input falls back to one fixed address, so it can't create a new bucket)
@pytest.mark.parametrize(
    ("headers", "proxies"),
    [
        ((), 1),
        (("",), 1),
        (("198.51.100.1",), 2),
        (("not-an-ip",), 1),
        (("198.51.100.1:443",), 1),
        (("198.51.100.1,",), 1),
        (("999.1.1.1",), 1),
        (("\xe9",), 1),
    ],
)
def test_too_few_or_bad_entries_fall_back_to_the_socket(
    headers: tuple[str, ...], proxies: int
) -> None:
    assert client_ip(request(*headers), proxies) == SOCKET


# R31 (one home connection has a whole /64, so each address can't be its own bucket)
def test_ipv6_is_cut_to_its_64_prefix() -> None:
    first = client_ip(request(socket="2001:db8:1:2:3:4:5:6"), 0)

    assert first == "2001:db8:1:2::/64"
    assert client_ip(request(socket="2001:db8:1:2:ffff::1"), 0) == first
    assert client_ip(request(socket="2001:db8:1:3::1"), 0) != first
    assert client_ip(request("2001:DB8:1:2::9"), 1) == first


# R31 (the same IPv4 client, seen through a dual-stack socket)
def test_ipv4_mapped_ipv6_is_the_ipv4_address() -> None:
    assert client_ip(request(socket="::ffff:192.0.2.10"), 0) == SOCKET


@pytest.mark.parametrize("socket", [None, "", "testclient"])
def test_no_usable_address_is_unknown(socket: str | None) -> None:
    assert client_ip(request(socket=socket), 0) == "unknown"


# R31
def test_hash_is_keyed_and_hides_the_address() -> None:
    hashed = hash_ip(SOCKET, "secret-one")

    assert re.fullmatch(r"[0-9a-f]{64}", hashed)
    assert hashed == hash_ip(SOCKET, "secret-one")
    assert hashed != hash_ip(SOCKET, "secret-two")
    assert hashed != hash_ip("192.0.2.11", "secret-one")


# R31, R40, R43 (the demo, login and chat routes share one hash, taken from the trusted entry)
def test_hashed_client_ip_hashes_the_trusted_address() -> None:
    settings = Settings.model_construct(
        ip_hash_secret=SecretStr("secret-one"), trusted_proxy_count=1
    )

    hashed = hashed_client_ip(request("1.1.1.1, 198.51.100.1"), settings)

    assert hashed == hash_ip("198.51.100.1", "secret-one")
    assert "198.51.100.1" not in hashed


def test_hashed_client_ip_refuses_without_a_secret() -> None:
    settings = Settings.model_construct(ip_hash_secret=None, trusted_proxy_count=0)

    with pytest.raises(RuntimeError, match="IP_HASH_SECRET"):
        hashed_client_ip(request(), settings)


# AC23 (uvicorn otherwise rewrites the client address from headers before the app sees it)
@pytest.mark.parametrize("name", ["Dockerfile", "README.md", "CLAUDE.md"])
def test_every_run_command_turns_off_uvicorns_proxy_headers(name: str) -> None:
    text = (REPO_ROOT / name).read_text(encoding="utf-8").replace("\\\n", " ")
    commands = [line for line in text.splitlines() if "uvicorn supportops.main:app" in line]

    assert commands
    for command in commands:
        assert "--no-proxy-headers" in command, command
