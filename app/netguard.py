"""Keeps the service from being used to reach private networks (SSRF guard).

Checking the link a user sends is not enough: a public page can redirect to an
internal address, and a DNS name can change between the check and the request.
So the check sits on the socket itself and runs for every outgoing connection
this process makes, whichever library opens it.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

_NAT64 = ipaddress.ip_network("64:ff9b::/96")

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_allowed: set[str] = set()


class BlockedAddress(OSError):
    """Raised instead of connecting to a non-public address."""


def is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        # An IPv4 address can hide inside an IPv6 one: judge the inner address.
        inner = addr.ipv4_mapped or addr.sixtofour or (addr.teredo[1] if addr.teredo else None)
        if inner is None and addr in _NAT64:
            inner = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
        if inner is not None:
            addr = inner
    return addr.is_global and not addr.is_multicast


def _resolve(host: str, port: int | None, family: int = 0, kind: int = socket.SOCK_STREAM) -> list[str]:
    return list(dict.fromkeys(ai[4][0] for ai in socket.getaddrinfo(host, port, family, kind)))


def host_is_public(host: str, port: int | None = None) -> bool:
    """False when any address behind [host] is private. Unknown hosts pass:
    the request itself will fail with a clearer error."""
    try:
        ips = _resolve(host, port)
    except (OSError, UnicodeError):
        return True
    return all(is_public(ip) for ip in ips)


def url_is_public(url: str) -> bool:
    try:
        parts = urlparse(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    return host_is_public(parts.hostname, port)


def _checked(sock: socket.socket, address):
    if sock.family not in (socket.AF_INET, socket.AF_INET6) or not isinstance(address, tuple):
        return address
    host, port = address[0], address[1]
    try:
        ipaddress.ip_address(str(host).split("%", 1)[0])
        ips = [str(host)]
    except ValueError:
        ips = _resolve(str(host), port, sock.family, sock.type)
    for ip in ips:
        if ip not in _allowed and not is_public(ip):
            raise BlockedAddress(f"blocked address: {ip}")
    # Connect to the address that was checked, not to a name that could change.
    return (ips[0], *address[1:]) if ips else address


def _connect(self, address):
    return _real_connect(self, _checked(self, address))


def _connect_ex(self, address):
    return _real_connect_ex(self, _checked(self, address))


def install(allow_url: str | None = None) -> None:
    """Turns the guard on. [allow_url] is an outgoing proxy that may be private."""
    if allow_url:
        host = urlparse(allow_url).hostname
        if host:
            try:
                _allowed.update(_resolve(host, None))
            except OSError:
                pass
    socket.socket.connect = _connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _connect_ex  # type: ignore[method-assign]


def uninstall() -> None:
    socket.socket.connect = _real_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _real_connect_ex  # type: ignore[method-assign]
    _allowed.clear()
