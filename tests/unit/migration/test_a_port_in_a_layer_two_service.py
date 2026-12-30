"""
A port in a layer 2 service: IOS-XE ``service instance`` and
``xconnect``, IOS XR ``l2transport``.

Up to 0.9.0 the service was in no output and in no row.  The port was
written as a routed one, and the job said ``completed`` onto most targets,
its own platform among them.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HOLDS = "; the job is partial for this"

_AHEAD = {
    "cisco_iosxe_cli": (
        "hostname r1\n!\ninterface GigabitEthernet1/0/1\n no switchport\n"
        " ip address 192.0.2.1 255.255.255.0\n!\n"
    ),
    "cisco_iosxr": (
        "hostname x1\ninterface GigabitEthernet0/0/0/0\n ipv4 address 192.0.2.1 255.255.255.0\n!\n"
    ),
}

_XE = "interface GigabitEthernet1/0/5\n no switchport\n no ip address\n{}!\n"
_INSTANCE = " service instance {} ethernet\n  encapsulation dot1q 10\n  bridge-domain 10\n{} !\n"

#: For each word: a port with it, the same port without it, and the port's name.
_WITH_AND_WITHOUT = {
    "service instance": (
        "cisco_iosxe_cli", _XE.format(_INSTANCE.format(10, "")), _XE.format(""), "GigabitEthernet1/0/5",
    ),
    "xconnect": (
        "cisco_iosxe_cli", _XE.format(" xconnect 192.0.2.9 100 encapsulation mpls\n"), _XE.format(""),
        "GigabitEthernet1/0/5",
    ),
    "l2transport": (
        "cisco_iosxr", "interface GigabitEthernet0/0/0/0.10 l2transport\n encapsulation dot1q 10\n!\n",
        "interface GigabitEthernet0/0/0/0.10\n encapsulation dot1q 10\n!\n", "GigabitEthernet0/0/0/0.10",
    ),
}


def _text(source: str, stanzas: str) -> str:
    return f"{_AHEAD[source]}{stanzas}end\n"


def _rows(source: str, stanzas: str) -> list[str]:
    return get_codec(source).parse(_text(source, stanzas)).dropped_tier3_sections


def _job(source: str, stanzas: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _text(source, stanzas), port_rename_map={},
    )


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("word", list(_WITH_AND_WITHOUT))
def test_the_job_is_held_and_the_row_names_the_port(word: str, target: str) -> None:
    source, with_it, _, port = _WITH_AND_WITHOUT[word]
    job = _job(source, with_it, target)
    assert job.status.value == "partial"
    [row] = [r for r in job.dropped_tier3_sections if r.startswith(f"{word}: ")]
    assert row.startswith(f"{word}: 1 on 1 interface(s) ({port}): ")
    assert row.endswith(_HOLDS)
    assert "192.0.2" not in row


@pytest.mark.parametrize("word", list(_WITH_AND_WITHOUT))
def test_the_same_port_without_it_is_completed(word: str) -> None:
    """So it is the row that holds the job; and nothing else of the
    output is another."""
    source, with_it, without, _ = _WITH_AND_WITHOUT[word]
    completed = 0
    for target in list_public_codecs():
        plain = _job(source, without, target)
        completed += plain.status.value == "completed"
        assert not any(word in row for row in plain.dropped_tier3_sections)
        assert _job(source, with_it, target).rendered == plain.rendered, target
    assert completed >= 5


@pytest.mark.parametrize(("stanzas", "begins"), [
    # The word ``trunk`` is no number of an instance.
    (_XE.format(_INSTANCE.format("trunk 1", "")), "1 on 1 interface(s) (GigabitEthernet1/0/5): "),
    (_XE.format(_INSTANCE.format("trunk 1", "") + _INSTANCE.format("trunk 2", "")), "2 on 1 interface(s) "),
    # What is shut is the instance, not the port, and a port that is shut
    # shuts no instance in the count.
    (
        _XE.format(_INSTANCE.format(10, "  shutdown\n") + _INSTANCE.format(20, "")),
        "2 on 1 interface(s) (GigabitEthernet1/0/5), 1 of them shut: ",
    ),
    (_XE.format(_INSTANCE.format(10, "") + " shutdown\n"), "1 on 1 interface(s) (GigabitEthernet1/0/5): "),
    (_XE.format(_INSTANCE.format(10, "  no shutdown\n")), "1 on 1 interface(s) (GigabitEthernet1/0/5): "),
    # A port met twice, its name written another way, is one port, and an
    # instance met twice is one: the later word on it stands.
    (
        _XE.format(_INSTANCE.format(10, "  shutdown\n"))
        + "interface gigabitethernet 1/0/5\n"
        + _INSTANCE.format(10, "  no shutdown\n") + _INSTANCE.format(20, "") + "!\n",
        "2 on 1 interface(s) (GigabitEthernet1/0/5): ",
    ),
    # Met again with nothing of its state, it is as it was; and what stands
    # behind its number is no other instance.
    (
        _XE.format(_INSTANCE.format(10, "  shutdown\n"))
        + "interface GigabitEthernet1/0/5\n service instance 10 ethernet CUSTOMER\n"
        "  rewrite ingress tag pop 1\n !\n!\n",
        "1 on 1 interface(s) (GigabitEthernet1/0/5), 1 of them shut: ",
    ),
    # An empty line ends no stanza, and a comment is no line of one.
    (_XE.format("\n" + _INSTANCE.format(10, "")), "1 on 1 interface(s) (GigabitEthernet1/0/5): "),
    (
        "interface GigabitEthernet1/0/5\n  ! a note\n" + _INSTANCE.format(10, "  shutdown\n") + "!\n",
        "1 on 1 interface(s) (GigabitEthernet1/0/5), 1 of them shut: ",
    ),
    # The indent is that of the stanza, whatever another's is.
    (
        "interface GigabitEthernet1/0/5\n   service instance 10 ethernet\n      shutdown\n   !\n!\n",
        "1 on 1 interface(s) (GigabitEthernet1/0/5), 1 of them shut: ",
    ),
    # A block after the instance is not the instance.
    (
        _XE.format(_INSTANCE.format(10, "") + " vrrp 1 address-family ipv4\n  shutdown\n !\n"),
        "1 on 1 interface(s) (GigabitEthernet1/0/5): ",
    ),
    ("interface Port-channel7\n" + _INSTANCE.format(1, "") + "!\n", "1 on 1 interface(s) (Port-channel7): "),
    (
        "".join(f"interface GigabitEthernet1/1/{n}\n{_INSTANCE.format(1, '')}!\n" for n in range(1, 10)),
        "9 on 9 interface(s) (GigabitEthernet1/1/1, GigabitEthernet1/1/2, GigabitEthernet1/1/3 and 6 more): ",
    ),
])
def test_what_an_ios_xe_row_counts(stanzas: str, begins: str) -> None:
    [row] = [r for r in _rows("cisco_iosxe_cli", stanzas) if r.startswith("service instance")]
    assert row.startswith(f"service instance: {begins}")


@pytest.mark.parametrize(("stanzas", "begins"), [
    ("interface GigabitEthernet0/0/0/1\n l2transport\n  propagate remote-status\n !\n!\n",
     "1 on 1 interface(s) (GigabitEthernet0/0/0/1): "),
    ("interface GigabitEthernet0/0/0/1\n shutdown\n l2transport\n !\n!\n",
     "1 on 1 interface(s) (GigabitEthernet0/0/0/1): "),
    ("interface Bundle-Ether 1.20 l2transport\n encapsulation dot1q 20\n!\n",
     "1 on 1 interface(s) (Bundle-Ether1.20): "),
    # The sub-interface is the service: its own line shuts it, and one of a
    # block below it does not.
    ("interface GigabitEthernet0/0/0/0.10 l2transport\n encapsulation dot1q 10\n ethernet cfm\n  shutdown\n !\n!\n",
     "1 on 1 interface(s) (GigabitEthernet0/0/0/0.10): "),
    ("interface GigabitEthernet0/0/0/0.10 l2transport\n encapsulation dot1q 10\n shutdown\n!\n"
     "interface GigabitEthernet0/0/0/0.20 l2transport\n encapsulation dot1q 20\n!\n",
     "2 on 2 interface(s) (GigabitEthernet0/0/0/0.10, GigabitEthernet0/0/0/0.20), 1 of them shut: "),
])
def test_what_an_ios_xr_row_counts(stanzas: str, begins: str) -> None:
    [row] = [r for r in _rows("cisco_iosxr", stanzas) if r.startswith("l2transport")]
    assert row.startswith(f"l2transport: {begins}")
    assert "as a routed interface" in row


@pytest.mark.parametrize(("source", "stanzas"), [
    # A word below another block of the port, in a comment or in a text is
    # no service of the port, and nor is one that is taken back.
    ("cisco_iosxe_cli", _XE.format(" vrrp 1 address-family ipv4\n  xconnect 192.0.2.9 1 encapsulation mpls\n !\n")),
    ("cisco_iosxe_cli", _XE.format(" ! service instance 10 ethernet\n description xconnect to B\n")),
    ("cisco_iosxe_cli", _XE.format(" no xconnect\n no service instance 10\n")),
    ("cisco_iosxe_cli", _XE.format("") + "l2vpn xconnect context A\n xconnect 1\n!\n"),
    ("cisco_iosxr", "interface GigabitEthernet0/0/0/0.10\n description l2transport\n encapsulation dot1q 10\n!\n"),
])
def test_a_word_in_another_place_is_no_service(source: str, stanzas: str) -> None:
    assert not any(r.startswith(tuple(f"{w}: " for w in _WITH_AND_WITHOUT)) for r in _rows(source, stanzas))


def test_a_pseudowire_of_an_instance_is_the_instances() -> None:
    inside = _INSTANCE.format(10, "  xconnect 192.0.2.9 100 encapsulation mpls\n")
    rows = _rows("cisco_iosxe_cli", _XE.format(inside))
    assert [r.partition(":")[0] for r in rows] == ["service instance"]


def test_a_port_is_an_end_of_one_pseudowire() -> None:
    """A second line for it is the later word on the first."""
    again = " xconnect 192.0.2.9 100 encapsulation mpls\n xconnect 192.0.2.10 200 encapsulation mpls\n"
    [row] = _rows("cisco_iosxe_cli", _XE.format(again))
    assert row.startswith("xconnect: 1 on 1 interface(s) ")


def test_a_long_name_is_cut_and_no_text_is_shown() -> None:
    name = "GigabitEthernet1/0/" + "5" * 300
    [row] = _rows("cisco_iosxe_cli", f"interface {name}\n description SECRET-TEXT\n" + _INSTANCE.format(1, "") + "!\n")
    assert len(row) < 200
    assert "SECRET-TEXT" not in row
