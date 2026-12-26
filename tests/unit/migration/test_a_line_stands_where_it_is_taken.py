"""A line of the output stands where its platform takes it.

A renderer wrote three lines in a form, or in a place, its platform does
not have, and each codec's own parser read them back, so that every
round trip agreed:

* AOS-CX, ``mtu`` under ``interface vlan N`` and under a sub-interface.
  HPE's command reference gives ``mtu`` in the context of a port and
  ``ip mtu`` in those two and a port's (68 to 9198, "only allowed when
  routing is enabled on the interface").  No AOS-CX configuration of
  this repository has an ``mtu`` in either.
* Junos, ``set interfaces irb unit N vlan-id N``, for a VLAN whose
  address the source states on the VLAN.  Juniper binds an IRB unit to
  its VLAN by the VLAN's ``l3-interface``, and gives an ``irb`` unit no
  ``vlan-id`` on its pages about them.
* FortiOS, a FortiGate's own SNMPv3 key as ``"ENC <blob>"``, between
  quotes: one value, where the device prints two words.

So the text is read here, by readers written here, and never with a
codec's parser.  Each reader is handed the line it is for.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalSNMP,
    CanonicalSNMPv3User,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan_with_checked_names

REAL = Path(__file__).resolve().parents[2] / "fixtures" / "real"
_NOT_A_CONFIG = {".md", ".json", ".yaml", ".yml", ".py"}


def _stanzas(text: str) -> dict[str, list[str]]:
    """Each ``interface`` stanza of an AOS-CX *text* by its header: the
    indented lines after it, without their indentation."""
    found: dict[str, list[str]] = {}
    lines: list[str] | None = None
    for line in text.splitlines():
        if line[:1].strip():
            header = line.strip()
            lines = found.setdefault(header, []) if header.startswith("interface ") else None
        elif lines is not None and line.strip():
            lines.append(line.strip())
    return found


def _mtu_out_of_place(text: str) -> list[str]:
    """The VLAN interfaces and sub-interfaces of an AOS-CX *text* that
    hold an ``mtu`` line."""
    return [
        header for header, lines in _stanzas(text).items()
        if re.match(r"interface (vlan ?\d+$|\d+/\d+/\d+\.\d+$|lag ?\d+\.\d+$)", header)
        and any(re.match(r"mtu\s", line) for line in lines)
    ]


def _irb_vlan_ids(text: str) -> list[str]:
    """The ``vlan-id`` lines of the IRB units of a Junos *text*."""
    return re.findall(r"^set interfaces irb unit \d+ vlan-id \d+$", text, re.MULTILINE)


def _quoted_blobs(text: str) -> int:
    """How many secrets of a FortiOS *text* have ``ENC`` inside the
    quotes.  A count: a blob is not shown."""
    return len(re.findall(r'^\s*set \S+ "ENC ', text, re.MULTILINE))


def _inputs() -> list[tuple[str, Path]]:
    """The committed inputs, each with its codec."""
    return [
        (DIR_TO_CODEC_NAME[path.parent.name], path)
        for path in sorted(REAL.glob("*/*"))
        if path.is_file() and path.suffix not in _NOT_A_CONFIG
        and path.parent.name in DIR_TO_CODEC_NAME
    ]


def _render(target: str, **fields) -> str:
    """*target*'s output for a tree of an IOS-XE config."""
    fields.setdefault("source_vendor", "cisco_iosxe")
    return get_codec(target).render(
        CanonicalIntent(source_format="cli", hostname="r1", **fields),
    )


def _aoscx(name: str, **fields) -> list[str]:
    """The lines of the one interface *name* in an AOS-CX output."""
    text = _render("aruba_aoscx", interfaces=[CanonicalInterface(
        name=name, interface_type="ianaift:l3ipvlan", **fields,
    )])
    (lines,) = _stanzas(text).values()
    return lines


V4 = CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)
V6 = CanonicalIPv6Address(ip="2001:db8::1", prefix_length=64)


# --- the readers, handed the line each is for --------------------------


def test_the_readers_find_the_line_each_is_for() -> None:
    assert _mtu_out_of_place(
        "interface vlan 10\n    description a\n    mtu 9000\n!\n"
        "interface 1/1/1.20\n    mtu 9000\ninterface lag 5.7\n    mtu 9000\n",
    ) == ["interface vlan 10", "interface 1/1/1.20", "interface lag 5.7"]
    assert not _mtu_out_of_place(
        "interface vlan 10\n    ip mtu 9000\n!\ninterface 1/1/1\n    mtu 9000\n"
        "interface lag 5\n    mtu 9000\n",
    )
    assert _irb_vlan_ids("set interfaces irb unit 7 vlan-id 7\n")
    assert _quoted_blobs('        set auth-pwd "ENC fakeBlob=="\n') == 1
    assert not _quoted_blobs("        set auth-pwd ENC fakeBlob==\n")


# --- every committed input ---------------------------------------------


def _outputs(target: str) -> dict[str, str]:
    """*target*'s output for every committed input, by the input's name."""
    return {
        path.name: run_plan_with_checked_names(
            get_codec(codec), get_codec(target),
            path.read_text(encoding="utf-8", errors="replace"),
            port_rename_map={},
        ).rendered or ""
        for codec, path in _inputs()
    }


def test_no_aoscx_output_has_mtu_where_a_port_is_not() -> None:
    outputs = _outputs("aruba_aoscx")
    # The check has something to read: VLAN interfaces that state a size.
    sized = sum(
        header.startswith("interface vlan") and any(ln.startswith("ip mtu ") for ln in lines)
        for text in outputs.values() for header, lines in _stanzas(text).items()
    )
    assert sized > 40, sized
    assert {n: bad for n, t in outputs.items() if (bad := _mtu_out_of_place(t))} == {}


def test_no_junos_output_gives_an_irb_unit_a_vlan_id() -> None:
    outputs = _outputs("juniper_junos")
    assert sum("l3-interface irb." in t for t in outputs.values()) > 10
    assert {n: bad for n, t in outputs.items() if (bad := _irb_vlan_ids(t))} == {}


def test_no_fortios_output_quotes_an_encrypted_secret() -> None:
    outputs = _outputs("fortigate_cli")
    assert sum(" ENC " in t for t in outputs.values()) >= 3
    assert {n: bad for n, t in outputs.items() if (bad := _quoted_blobs(t))} == {}


# --- AOS-CX: which line states the size --------------------------------


@pytest.mark.parametrize("name", ["vlan 10", "1/1/3.10"])
@pytest.mark.parametrize("addresses", [
    {}, {"ipv4_addresses": [V4]}, {"ipv6_addresses": [V6]}, {"dhcp_client": True},
], ids=["none", "ipv4", "ipv6", "dhcp"])
def test_a_vlan_interface_states_its_payload_as_ip_mtu(name: str, addresses: dict) -> None:
    lines = _aoscx(name, mtu=9000, **addresses)
    assert "ip mtu 9000" in lines
    assert not [ln for ln in lines if ln.startswith("mtu")]


def test_a_vlan_interface_of_two_sizes_states_the_ip_mtu() -> None:
    lines = _aoscx("vlan 10", mtu=9000, ip_mtu=1400, ipv4_addresses=[V4])
    assert [ln for ln in lines if "mtu" in ln] == ["ip mtu 1400"]


@pytest.mark.parametrize("sizes", [{"mtu": 1500}, {"mtu": 9000, "ip_mtu": 1500}])
def test_the_default_is_no_line_on_a_vlan_interface(sizes: dict) -> None:
    """HPE gives ``ip mtu`` a default of 1500."""
    assert not [ln for ln in _aoscx("vlan 10", ipv4_addresses=[V4], **sizes) if "mtu" in ln]


@pytest.mark.parametrize(("name", "fields", "want"), [
    ("1/1/3", {"ipv4_addresses": [V4]}, ["mtu 9000", "ip mtu 9000"]),
    ("1/1/3", {}, ["mtu 9000"]),
    ("lag 3", {}, ["mtu 9000"]),
    ("1/1/3", {"switchport_mode": "access", "access_vlan": 10}, ["mtu 9000"]),
])
def test_a_port_keeps_its_mtu_line(name: str, fields: dict, want: list[str]) -> None:
    assert [ln for ln in _aoscx(name, mtu=9000, **fields) if "mtu" in ln] == want


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "cisco_nxos", "arista_eos"])
def test_the_size_of_a_vlan_interface_survives_aoscx(source: str) -> None:
    """A size stated in another platform's grammar, onto AOS-CX and read
    from the text."""
    address = {
        "cisco_iosxe_cli": " ip address 192.0.2.1 255.255.255.0\n",
        "cisco_nxos": "  ip address 192.0.2.1/24\n",
        "arista_eos": "   ip address 192.0.2.1/24\n",
    }[source]
    space = address[: len(address) - len(address.lstrip())]
    text = (
        f"hostname r1\n!\nvlan 10\n{space}name USERS\n!\n"
        f"interface Vlan10\n{space}mtu 9000\n{address}{space}no shutdown\n!\n"
    )
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoscx"), text, port_rename_map={},
    )
    lines = _stanzas(job.rendered)["interface vlan 10"]
    assert [ln for ln in lines if "mtu" in ln] == ["ip mtu 9000"]
    assert job.status.value == "completed"


# --- Junos: the VLAN of an IRB unit ------------------------------------


def test_a_vlans_address_is_bound_by_its_l3_interface() -> None:
    text = _render("juniper_junos", vlans=[
        CanonicalVlan(id=10, name="USERS", ipv4_addresses=[V4]),
    ])
    lines = text.splitlines()
    assert "set interfaces irb unit 10 family inet address 192.0.2.1/24" in lines
    assert "set vlans USERS l3-interface irb.10" in lines
    assert "set vlans USERS vlan-id 10" in lines
    assert not _irb_vlan_ids(text)
    back = get_codec("juniper_junos").parse(text)
    assert [(v.id, [a.ip for a in v.ipv4_addresses]) for v in back.vlans] == [(10, ["192.0.2.1"])]


# --- FortiOS: a key as the device prints it ----------------------------


def _keys(vendor: str, auth: str, priv: str, kind: str = "") -> list[str]:
    """The key lines of a FortiOS output for one SNMPv3 user."""
    text = _render("fortigate_cli", source_vendor=vendor, snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group="fakeGroup", auth_protocol="sha256", auth_passphrase=auth,
            priv_protocol="aes128", priv_passphrase=priv, auth_kind=kind, priv_kind=kind,
        ),
    ]))
    return [ln.strip() for ln in text.splitlines() if "-pwd " in ln]


def test_a_fortigates_own_key_is_two_words() -> None:
    assert _keys("fortigate", "ENC fakeAuthBlob+/==", "ENC fakePrivBlob==") == [
        "set auth-pwd ENC fakeAuthBlob+/==", "set priv-pwd ENC fakePrivBlob==",
    ]


def test_a_typed_passphrase_is_one_quoted_value() -> None:
    assert _keys("cisco_iosxe", "fake auth words", 'fake"priv', "plaintext") == [
        'set auth-pwd "fake auth words"', 'set priv-pwd "fake\\"priv"',
    ]


@pytest.mark.parametrize("value", [
    "ENC fakeBlob set status disable", 'ENC fake"Blob', "ENC fake\\Blob", "ENC ",
])
def test_what_is_no_blob_adds_no_word_to_the_line(value: str) -> None:
    """A tree is not only a parser's: a value that is not one word after
    ``ENC`` stays one quoted value."""
    line, _ = _keys("fortigate", value, "ENC fakePrivBlob==")
    assert re.fullmatch(r'set auth-pwd "ENC (?:[^"\\]|\\.)*"', line), line


def test_a_fortios_key_comes_back_as_it_was() -> None:
    text = (
        "config system global\n    set hostname \"fw1\"\nend\n"
        "config system snmp sysinfo\n    set status enable\nend\n"
        "config system snmp user\n"
        "    edit \"fakeUser\"\n"
        "        set security-level auth-priv\n"
        "        set auth-proto sha256\n"
        "        set auth-pwd ENC fakeAuthBlob==\n"
        "        set priv-proto aes256\n"
        "        set priv-pwd ENC fakePrivBlob==\n"
        "    next\nend\n"
    )
    codec = get_codec("fortigate_cli")
    out = [ln.strip() for ln in codec.render(codec.parse(text)).splitlines()]
    assert "set auth-pwd ENC fakeAuthBlob==" in out
    assert "set priv-pwd ENC fakePrivBlob==" in out
