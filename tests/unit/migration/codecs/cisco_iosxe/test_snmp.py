"""SNMP on IOS-XE over NETCONF: what is read, what is left out and said,
and what is written.

Up to 0.8.2 the NETCONF codec neither read nor wrote SNMP: a document's
communities, location, contact and trap hosts were in no output, and a
NETCONF output had none of the source's.  OpenConfig has no SNMP model;
IOS-XE states its SNMP in the native model, ``/native/snmp-server``
(Cisco-IOS-XE-native, with the children Cisco-IOS-XE-snmp augments in).
Now a community (``community-config``, ``permission`` ``ro`` -- the
default -- or ``rw``; the older ``community`` list with its ``RO`` /
``RW`` leaves), the location, the contact and a v1/v2c host
(``host-config``'s ``ip-community``, and ``ip-community-port`` with
``udp-port`` 162; the older ``host`` list) are read, and written back as
``community-config`` and ``ip-community`` entries.

A community restricted to a view or an ACL, one stored encrypted, and
one with a setting the codec does not read are left out; so is a host in
a VRF, one sent to another port, one stored encrypted, one sent SNMPv3
notifications, and one of a list the codec does not read; and every
other element of ``snmp-server``.  Each is counted in a row that shows
no value.

The forms are typed by hand, each with what it states.  A document with
every form goes onto every public codec, and the addresses and the
communities left out are looked for in the OUTPUT as text, beside the
hosts and the communities that are read; a NETCONF output is read as
text by a reader of the test's own.  The checks are handed the parser
with each rule taken out, and fail.
"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

import pytest

from netcanon.migration.canonical.intent import CanonicalSNMPTrapHost
from netcanon.migration.codecs.cisco_iosxe import snmp as nc_snmp
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

S = "http://cisco.com/ns/yang/Cisco-IOS-XE-snmp"

#: Each community entry, and what it states: ``(community,
#: read-write)`` where it is read, or ``None`` where it is left out.
#: Typed by hand from Cisco-IOS-XE-snmp.
COMMUNITY_ENTRIES: list[tuple[str, tuple[str, bool] | None]] = [
    (f'<community-config xmlns="{S}"><name>fakeDefault</name></community-config>',
     ("fakeDefault", False)),
    (f'<community-config xmlns="{S}"><name>fakeRo</name><permission>ro</permission>'
     "</community-config>", ("fakeRo", False)),
    (f'<community-config xmlns="{S}"><name>fakeRw</name><permission>rw</permission>'
     "</community-config>", ("fakeRw", True)),
    (f'<community-config xmlns="{S}"><name>fakeZero</name><encryption>0</encryption>'
     "</community-config>", ("fakeZero", False)),
    (f'<community xmlns="{S}"><name>fakeOldRw</name><RW/></community>', ("fakeOldRw", True)),
    (f'<community xmlns="{S}"><name>fakeOldRo</name><RO/></community>', ("fakeOldRo", False)),
    (f'<community-config xmlns="{S}"><name>fakeView</name><permission>ro</permission>'
     "<view>fakeViewName</view></community-config>", None),
    (f'<community-config xmlns="{S}"><name>fakeAcl</name>'
     "<access-list-name>fakeAclName</access-list-name></community-config>", None),
    (f'<community-config xmlns="{S}"><name>fakeV6</name><ipv6>fakeAclName</ipv6>'
     "</community-config>", None),
    (f'<community-config xmlns="{S}"><name>fakeEncrypted</name><encryption>7</encryption>'
     "</community-config>", None),
    (f'<community-config xmlns="{S}"><name>fakeOdd</name><fake-setting>1</fake-setting>'
     "</community-config>", None),
]

#: The hosts that are read as hosts sent traps.
READ_HOSTS = ["192.0.2.101", "192.0.2.102", "192.0.2.103"]
#: The host that is read as a host sent informs, which the NETCONF
#: renderer says in a comment and every other target writes or says.
INFORM_HOST = "192.0.2.113"


def _in_host_config(entry: str) -> str:
    return f'<host-config xmlns="{S}">{entry}</host-config>'


#: Each host entry, and whether it is read.  Typed by hand from
#: Cisco-IOS-XE-snmp: ``ip-community`` sends to the default port, 162.
HOST_ENTRIES: list[tuple[str, bool]] = [
    (_in_host_config(
        "<ip-community><ip-address>192.0.2.101</ip-address>"
        "<community-or-user>fakeRo</community-or-user><version>2c</version></ip-community>"),
     True),
    (_in_host_config(
        "<ip-community-port><ip-address>192.0.2.102</ip-address>"
        "<community-or-user>fakeRo</community-or-user><udp-port>162</udp-port>"
        "</ip-community-port>"), True),
    (f'<host xmlns="{S}"><ip-address>192.0.2.103</ip-address>'
     "<community-or-user>fakeRo</community-or-user></host>", True),
    # A host sent informs is read as one (``notification``).
    (f'<host xmlns="{S}"><ip-address>192.0.2.113</ip-address>'
     "<community-or-user>fakeRo</community-or-user><informs/></host>", True),
    (_in_host_config(
        "<ip-community-port><ip-address>192.0.2.104</ip-address>"
        "<community-or-user>fakeRo</community-or-user><udp-port>2000</udp-port>"
        "</ip-community-port>"), False),
    (_in_host_config(
        "<ip-vrf-community><ip-address>192.0.2.105</ip-address><vrf>fakeVrf</vrf>"
        "<community-or-user>fakeRo</community-or-user></ip-vrf-community>"), False),
    (_in_host_config(
        "<ip-vrf-community-port><ip-address>192.0.2.106</ip-address><vrf>fakeVrf</vrf>"
        "<community-or-user>fakeRo</community-or-user><udp-port>162</udp-port>"
        "</ip-vrf-community-port>"), False),
    (f'<host xmlns="{S}"><ip-address>192.0.2.107</ip-address><vrf>fakeVrf</vrf>'
     "<community-or-user>fakeRo</community-or-user></host>", False),
    (f'<host xmlns="{S}"><ip-address>192.0.2.108</ip-address>'
     "<community-or-user>fakeUser</community-or-user><version>3</version></host>", False),
    (f'<host xmlns="{S}"><ip-address>192.0.2.109</ip-address>'
     "<community-or-user>fakeBlob</community-or-user><encryption>7</encryption></host>",
     False),
    (_in_host_config(
        "<fake-list><ip-address>192.0.2.110</ip-address>"
        "<community-or-user>fakeRo</community-or-user></fake-list>"), False),
]

LEFT_OUT_HOSTS = [
    m.group(1) for entry, read in HOST_ENTRIES if not read
    for m in [re.search(r"<ip-address>([^<]+)</ip-address>", entry)] if m
]
#: The communities of :data:`COMMUNITY_ENTRIES` that are left out.
LEFT_OUT_COMMUNITIES = ["fakeView", "fakeAcl", "fakeV6", "fakeEncrypted", "fakeOdd"]


def _doc(*inside: str) -> str:
    """A ``<get-config>`` reply whose native ``snmp-server`` holds
    *inside*, beside one interface (the codec reads none without)."""
    return (
        '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">\n'
        '<interfaces xmlns="http://openconfig.net/yang/interfaces">'
        "<interface><name>GigabitEthernet1</name>"
        "<config><name>GigabitEthernet1</name></config></interface></interfaces>\n"
        '<native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><snmp-server>\n'
        + "\n".join(inside)
        + "\n</snmp-server></native>\n</data>\n"
    )


def _config() -> str:
    return _doc(
        *(entry for entry, _ in COMMUNITY_ENTRIES),
        f'<location xmlns="{S}">fake lab</location>',
        f'<contact xmlns="{S}">fakeContact</contact>',
        *(entry for entry, _ in HOST_ENTRIES),
    )


def _parse(text: str | None = None):
    return get_codec("cisco_iosxe").parse(text if text is not None else _config())


@pytest.mark.parametrize(
    ("entry", "state"), COMMUNITY_ENTRIES,
    ids=[re.search(r"<name>([^<]+)", c[0]).group(1) for c in COMMUNITY_ENTRIES],
)
def test_each_community_entry_states_what_it_says(
    entry: str, state: tuple[str, bool] | None,
) -> None:
    tree = _parse(_doc(entry))
    got = [(c.community, c.read_write) for c in tree.snmp.communities] if tree.snmp else []
    rows = [r for r in tree.dropped_tier3_sections
            if r.startswith("snmp-server community: 1 community(ies)")]
    if state is None:
        assert got == []
        assert len(rows) == 1
    else:
        assert got == [state]
        assert rows == []


@pytest.mark.parametrize(
    ("entry", "read"), HOST_ENTRIES,
    ids=[re.search(r"<ip-address>([^<]+)", h[0]).group(1) for h in HOST_ENTRIES],
)
def test_each_host_entry_is_read_or_said(entry: str, read: bool) -> None:
    tree = _parse(_doc(COMMUNITY_ENTRIES[1][0], entry))
    assert tree.snmp is not None
    hosts = [h.address for h in tree.snmp.trap_hosts]
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("snmp-server host: 1 host(s)")]
    address = re.search(r"<ip-address>([^<]+)</ip-address>", entry).group(1)
    if read:
        assert hosts == [address]
        assert rows == []
    else:
        assert hosts == []
        assert len(rows) == 1


def test_the_whole_config() -> None:
    snmp = _parse().snmp
    assert snmp is not None
    assert [(c.community, c.read_write) for c in snmp.communities] == [
        state for _, state in COMMUNITY_ENTRIES if state is not None
    ]
    assert snmp.location == "fake lab"
    assert snmp.contact == "fakeContact"
    assert [(h.address, h.notification) for h in snmp.trap_hosts] == [
        *((a, "trap") for a in READ_HOSTS), (INFORM_HOST, "inform"),
    ]
    assert {snmp.community_of(h) for h in snmp.trap_hosts} == {"fakeRo"}


def test_an_element_it_does_not_read_is_counted() -> None:
    """An SNMPv3 user and group are named in their rows; an element
    whose name the codec does not know is counted, and not named."""
    tree = _parse(_doc(
        f'<user xmlns="{S}"><names><username>fakeUser</username></names></user>',
        f'<group xmlns="{S}"><id>fakeGroup</id></group>',
        f'<fakeSecretName xmlns="{S}">1</fakeSecretName>',
    ))
    rows = tree.dropped_tier3_sections
    assert "snmp-server user: 1 element(s) this codec does not read; not translated" in rows
    assert "snmp-server group: 1 element(s) this codec does not read; not translated" in rows
    assert "snmp-server: 1 element(s) this codec does not read; not translated" in rows
    assert not any(word in row for row in rows
                   for word in ("fakeUser", "fakeGroup", "fakeSecretName"))
    assert tree.snmp is None


def test_no_row_shows_a_value() -> None:
    rows = [r for r in _parse().dropped_tier3_sections if r.startswith("snmp-server")]
    assert rows
    for row in rows:
        for word in (*LEFT_OUT_HOSTS, *LEFT_OUT_COMMUNITIES, "fakeRo", "fakeUser",
                     "fakeBlob", "fakeVrf", "fakeViewName", "fakeAclName"):
            assert word not in row


# --- the output, read as text ------------------------------------------------


def _joined(out: str) -> str:
    """*out*'s lines, stripped and joined, its XML comments left out: a
    pretty-printed document read as one text."""
    return "".join(
        line.strip() for line in out.splitlines() if not line.strip().startswith("<!--")
    )


#: A ``community-config`` entry as the renderer writes it, read by the test.
_NC_COMMUNITY = re.compile(
    r"<community-config(?: [^>]*)?><name>([^<]*)</name>"
    r"<permission>(ro|rw)</permission></community-config>",
)
#: An ``ip-community`` entry: the default port, 162.
_NC_HOST = re.compile(
    r"<ip-community><ip-address>([^<]*)</ip-address>"
    r"<community-or-user>([^<]*)</community-or-user>"
    r"<version>2c</version></ip-community>",
)


def test_a_netconf_output_writes_what_was_read() -> None:
    out = get_codec("cisco_iosxe").render(_parse())
    joined = _joined(out)
    assert _NC_COMMUNITY.findall(joined) == [
        (name, "rw" if rw else "ro")
        for _, state in COMMUNITY_ENTRIES if state is not None
        for name, rw in [state]
    ]
    assert _NC_HOST.findall(joined) == [(a, "fakeRo") for a in READ_HOSTS]
    assert f'<location xmlns="{S}">fake lab</location>' in joined
    assert f'<contact xmlns="{S}">fakeContact</contact>' in joined
    # The document an ``<edit-config>`` carries: one ``<config>``, the
    # interfaces and the native model in it.
    root = ET.fromstring(out)
    assert root.tag == "{urn:ietf:params:xml:ns:netconf:base:1.0}config"
    assert [child.tag.rsplit("}", 1)[-1] for child in root] == ["interfaces", "native"]


def test_the_older_lists_are_read_and_never_written() -> None:
    out = get_codec("cisco_iosxe").render(_parse())
    assert "<community xmlns" not in out
    assert "<host xmlns" not in out
    assert "<RW" not in out and "<RO" not in out


def test_a_value_is_the_text_of_an_element() -> None:
    """A community with white space, a quote or markup in it is written
    whole and read back the same; a comment holds no ``--``."""
    odd = 'fake a"b<c>&d'
    tree = _parse(_doc(
        f'<community-config xmlns="{S}"><name>{_xml(odd)}</name></community-config>',
        f'<host xmlns="{S}"><ip-address>192.0.2.120</ip-address>'
        "<community-or-user>fakeNone</community-or-user></host>",
    ))
    assert [c.community for c in tree.snmp.communities] == [odd]
    tree.snmp.trap_hosts.append(
        CanonicalSNMPTrapHost(address="192.0.2.121", v3_user="fake--user", security_level="priv"),
    )
    out = get_codec("cisco_iosxe").render(tree)
    ET.fromstring(out)  # well formed
    back = get_codec("cisco_iosxe").parse(out)
    assert [c.community for c in back.snmp.communities] == [odd]
    comments = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("<!--")]
    assert comments and all("--" not in c[4:-3] for c in comments)


def _xml(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _naming(out: str, word: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(word)}(?![\w.])", out) is not None


PUBLIC = sorted(list_public_codecs())


def _problems(target: str) -> list[str]:
    job = run_plan(get_codec("cisco_iosxe"), get_codec(target), _config())
    assert job.rendered is not None, job.error
    out = job.rendered
    found = [f"{w} is in the output" for w in (*LEFT_OUT_HOSTS, *LEFT_OUT_COMMUNITIES)
             if _naming(out, w)]
    found += [
        f"{a} is not in the output" for a in (*READ_HOSTS, INFORM_HOST)
        if not _naming(out, a)
    ]
    return found


@pytest.mark.parametrize("target", PUBLIC)
def test_onto_every_codec(target: str) -> None:
    assert _problems(target) == []


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "arista_eos", "cisco_nxos"])
def test_a_host_onto_netconf_is_an_ip_community_entry(source: str) -> None:
    text = {
        "cisco_iosxe_cli": "hostname r1\nsnmp-server community fakeA RO\n"
                           "snmp-server host 192.0.2.111 version 2c fakeA\n",
        "arista_eos": "hostname r1\nsnmp-server community fakeA ro\n"
                      "snmp-server host 192.0.2.111 version 2c fakeA\n",
        "cisco_nxos": "hostname r1\nsnmp-server community fakeA group network-operator\n"
                      "snmp-server host 192.0.2.111 traps version 2c fakeA\n",
    }[source]
    job = run_plan(get_codec(source), get_codec("cisco_iosxe"), text)
    assert job.rendered is not None, job.error
    assert _NC_HOST.findall(_joined(job.rendered)) == [("192.0.2.111", "fakeA")]
    back = get_codec("cisco_iosxe").parse(job.rendered)
    assert back.snmp is not None
    assert [(h.address, back.snmp.community_of(h)) for h in back.snmp.trap_hosts] == [
        ("192.0.2.111", "fakeA"),
    ]


def test_a_v3_host_onto_netconf_is_a_comment() -> None:
    text = (
        "hostname r1\nsnmp-server group fakeGroup v3 priv\n"
        "snmp-server user fakeUser fakeGroup v3 auth sha fakeAuthPass priv aes 128 fakePrivPass\n"
        "snmp-server host 192.0.2.112 version 3 priv fakeUser\n"
    )
    job = run_plan(get_codec("cisco_iosxe_cli"), get_codec("cisco_iosxe"), text)
    assert job.rendered is not None, job.error
    host_lines = [ln.strip() for ln in job.rendered.splitlines() if "192.0.2.112" in ln]
    assert host_lines and all(ln.startswith("<!--") for ln in host_lines)
    assert "fakeAuthPass" not in job.rendered and "fakePrivPass" not in job.rendered


# --- each check, handed the parser with its rule taken out --------------------


def test_the_checks_fail_without_the_host_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    def _every_host(list_name, entry):
        children = nc_snmp._children(entry)
        return CanonicalSNMPTrapHost(
            address=nc_snmp._text(children.get("ip-address")),
            community=nc_snmp._text(children.get("community-or-user")),
        ), ""

    monkeypatch.setattr(nc_snmp, "_host", _every_host)
    found = _problems("arista_eos")
    assert "192.0.2.104 is in the output" in found
    assert "192.0.2.105 is in the output" in found


def test_the_checks_fail_without_the_community_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    def _every_community(communities, entry):
        communities.state(nc_snmp._text(nc_snmp._children(entry).get("name")), False)

    monkeypatch.setattr(nc_snmp, "_state_community", _every_community)
    found = _problems("juniper_junos")
    assert "fakeView is in the output" in found
    assert "fakeEncrypted is in the output" in found


def test_the_checks_fail_without_the_list_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nc_snmp, "_HOST_LISTS", nc_snmp._HOST_LISTS | {"fake-list"})
    assert "192.0.2.110 is in the output" in _problems("cisco_iosxe_cli")
