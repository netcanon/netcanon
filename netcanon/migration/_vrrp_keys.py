"""Which key of a VRRP or an HSRP group another platform can be given.

Sibling of :mod:`netcanon.migration._usm_keys` (SNMPv3) and
:mod:`netcanon.migration._radius_secrets` (RADIUS), for the key the
routers of a group share (``CanonicalVRRPGroup.authentication``).  The
routers of a group drop each other's packets where their keys differ, so
a wrong key makes two masters.

The tree holds ``<scheme>:<value>``:

============  ==========================================================
scheme        what the value is
============  ==========================================================
``plain``     the key as an operator types it, sent as it is.
``md5``       the key as an operator types it, for a digest.
``ah``        the same, of RouterOS (``authentication=ah``).
``carp-key``  the ``password`` of an OPNsense CARP address.
``junos``     ``<type>:<value>``: a value in the form Junos stores a key
              (``$9$...``), and the ``authentication-type`` beside it.
              **Not the key**: Junos alone reads it.
============  ==========================================================

A device that prints a key encoded another way (IOS-XE and NX-OS
``key-string 7``, EOS ``key-string 7``) has it left out by its parser, in
a row.  Junos's is kept because Junos prints every key so and takes the
form back; each other platform would take ``$9$...`` for the key itself.
Up to 0.8.2 four of them were given it, in jobs that said ``completed``.

A key named by no scheme here is not written by anything: the group is
written without it, under a line that shows no value.
"""

from __future__ import annotations

#: The scheme of a key in the form Junos stores one.
JUNOS_STORED = "junos"

#: How a value of Junos's stored form begins.
_JUNOS_FORM = "$9$"


def key_of_junos(kind: str, value: str) -> str:
    """The tree's form of a Junos ``authentication-type`` *kind* and
    ``authentication-key`` *value*; Juniper's ``simple`` is ``plain``."""
    if value.startswith(_JUNOS_FORM):
        return f"{JUNOS_STORED}:{kind}:{value}"
    return f"{'plain' if kind == 'simple' else kind}:{value}"


def stored_by_junos(authentication: str) -> tuple[str, str] | None:
    """The ``authentication-type`` and the stored value of a key Junos
    stored, or ``None`` for any other."""
    scheme, _, rest = authentication.partition(":")
    kind, _, value = rest.partition(":")
    return (kind, value) if scheme == JUNOS_STORED and value else None


def typed_key(authentication: str) -> tuple[str, str] | None:
    """The scheme (``plain``, ``md5`` or ``ah``) and the key of an
    *authentication* that holds a key as it is typed, or ``None``."""
    scheme, _, key = authentication.partition(":")
    return (scheme, key) if scheme in ("plain", "md5", "ah") and key else None


def why_not_written(authentication: str, target_label: str) -> str:
    """Why *target_label* is not given the key: a sentence for a comment
    line, which shows no value."""
    if stored_by_junos(authentication):
        return (
            "the source's authentication key is in the form Junos stores "
            f"it, which is not the key and which {target_label} cannot "
            "read: the group is written with none"
        )
    return (
        f"the source's authentication is not a key {target_label} takes as "
        "typed, so the group is written with none"
    )
