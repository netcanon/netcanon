"""
Shared validation helpers for device-related models.

Centralised here so that ``device.py`` and ``device_profile.py`` share
the same hostname/IP validation logic without duplication.
"""

from __future__ import annotations

import ipaddress
import re

# RFC-1123 hostname: labels of 1-63 alphanumeric/hyphen chars, not starting
# or ending with a hyphen, separated by dots.  The repeat of labels is
# possessive (``*+``): a repeat of a group keeps a record of every time
# round, and a label given back leaves a dot the last label cannot take.
HOSTNAME_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.)*+"
    r"[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?$"
)


#: The characters a server's host or address may hold: a host name's
#: letters, digits, dots and hyphens, and an address's colons and the
#: ``%`` and underscore of an IPv6 zone.  No quote, no white space, no
#: control character: such a value is written into a config line.
_SERVER_CHARACTERS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:%_"
)


def is_server_host(value: object) -> bool:
    """Whether *value* is a server's host as a rename map may name one:
    text of 1 to 253 characters, each in :data:`_SERVER_CHARACTERS`,
    that :func:`validate_host` accepts as it stands (nothing to strip).

    Args:
        value: A key or a target of an NTP- or DNS-server rename map.

    Returns:
        ``True`` for an IPv4 or IPv6 address or an RFC-1123 host name.
    """
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        return False
    if not set(value) <= _SERVER_CHARACTERS:
        return False
    try:
        return validate_host(value) == value
    except ValueError:
        return False


def validate_host(v: str) -> str:
    """Accept a valid IPv4, IPv6, or RFC-1123 hostname; reject everything else."""
    v = v.strip()
    try:
        ipaddress.ip_address(v)
        return v
    except ValueError:
        pass
    if HOSTNAME_RE.match(v):
        return v
    raise ValueError(
        f"Invalid host {v!r}: must be a valid IPv4 address, IPv6 address, "
        f"or RFC-1123 hostname.  Example: '192.168.1.1', '2001:db8::1', "
        f"or 'core-sw-01.example.com'."
    )
