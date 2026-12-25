"""A FortiOS interface has a ``set alias`` and a ``set description``.

The parser read the alias alone: an interface with a description and no
alias had no description on any target, and one with both lost the
description, in jobs that said nothing of it.  The renderer wrote every
description as an alias, cut at its 25 characters, with no word in the
output.  FortiOS holds 25 characters in an alias and 255 in a
description (Fortinet, FortiOS 7.0.12 CLI reference, ``config system
interface``)."""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface, CanonicalVlan
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_text

LONG = "the uplink to the building across the road"


def _config(lines: str, name: str = "port1") -> str:
    return (
        "config system interface\n"
        f'    edit "{name}"\n        set vdom "root"\n'
        "        set ip 192.0.2.1 255.255.255.0\n"
        f"        set type physical\n{lines}    next\nend\n"
    )


ALIAS = '        set alias "UPLINK"\n'
DESCRIPTION = f'        set description "{LONG}"\n'


def _job(text: str, target: str):
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), text, port_rename_map={},
    )


def _texts(rendered: str) -> list[str]:
    return [
        line.strip() for line in rendered.splitlines()
        if line.strip().startswith(("set alias", "set description"))
    ]


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize(("lines", "wanted", "row"), [
    (DESCRIPTION, LONG, False),
    (ALIAS, "UPLINK", False),
    (ALIAS + DESCRIPTION, LONG, True),
    ('        set alias "UPLINK"\n        set description "UPLINK"\n', "UPLINK", False),
    ('        set alias "UPLINK"\n        set description \'\'\n', "UPLINK", False),
])
def test_the_description_is_on_every_target(target: str, lines: str, wanted: str, row: bool) -> None:
    job = _job(_config(lines), target)
    assert wanted in job.rendered
    rows = [r for r in job.dropped_tier3_sections if "set alias" in r]
    assert rows == ([
        "config system interface edit port1: set alias beside a set description: the "
        "description is translated, and the alias is written onto a FortiOS target only",
    ] if row else [])
    if row and target != "fortigate_cli":
        assert "UPLINK" not in job.rendered


@pytest.mark.parametrize("parent", ["", "physical", "hard-switch"])
@pytest.mark.parametrize(("alias", "description"), [
    ("UPLINK", ""),
    ("", "short"),
    ("", LONG),
    ("UPLINK", "short"),
    ("UPLINK", LONG),
    ("WAN", "WAN to the provider"),
    ("WAN", "WAN to the provider across the road"),
    ("WAN", "WAN"),
    ("w" * 25, "w" * 25),
])
def test_a_fortios_config_gets_its_own_lines_back(alias: str, description: str, parent: str) -> None:
    """On a port, on a VLAN of a port and on a VLAN of a switch."""
    lines = [f'set alias "{alias}"'] * bool(alias) + [f'set description "{description}"'] * bool(description)
    body = "".join(f"        {line}\n" for line in lines)
    text = _config(body)
    if parent:
        text = (
            f'config system interface\n    edit "port1"\n        set type {parent}\n    next\n'
            '    edit "V10"\n        set vdom "root"\n        set ip 192.0.2.1 255.255.255.0\n'
            f'{body}        set interface "port1"\n        set vlanid 10\n    next\nend\n'
        )
    job = _job(text, "fortigate_cli")
    assert _texts(job.rendered) == lines
    # And once more, from the output.
    assert _texts(_job(job.rendered, "fortigate_cli").rendered) == lines


def test_an_alias_the_description_begins_with_is_not_said() -> None:
    text = _config('        set alias "WAN"\n        set description "WAN to the provider"\n')
    for target in list_public_codecs():
        job = _job(text, target)
        assert "WAN to the provider" in job.rendered, target
        assert not [r for r in job.dropped_tier3_sections if "set alias" in r]


@pytest.mark.parametrize(("own", "label", "wanted", "cut"), [
    ("x" * 25, "", ['set alias "' + "x" * 25 + '"'], []),
    ("x" * 26, "", ['set description "' + "x" * 26 + '"'], []),
    ("x" * 255, "", ['set description "' + "x" * 255 + '"'], []),
    ("x" * 256, "", ['set description "' + "x" * 255 + '"'], ["the description has 256 characters"]),
    ("own", "label", ['set alias "label"', 'set description "own"'], []),
    ("same", "same", ['set alias "same"'], []),
    ("", "y" * 26, ['set alias "' + "y" * 25 + '"', 'set description "' + "y" * 26 + '"'], []),
    ("own", "y" * 26, ['set alias "' + "y" * 25 + '"', 'set description "own"'],
     ["the source calls this " + "y" * 26]),
])
def test_what_is_written_and_what_is_cut(own: str, label: str, wanted: list[str], cut: list[str]) -> None:
    tree = CanonicalIntent(
        source_vendor="cisco_iosxe",
        vlans=[CanonicalVlan(id=10, name=label)],
        interfaces=[CanonicalInterface(
            name="Vlan10", description=own, interface_type="ianaift:l3ipvlan",
        )],
    )
    rendered = get_codec("fortigate_cli").render(tree)
    assert _texts(rendered) == wanted
    said = [line for line in rendered.splitlines() if "so it is cut" in line]
    assert len(said) == len(cut)
    assert all(f"# review: {words}" in line for words, line in zip(cut, said, strict=True))
    # A cut label is not taken for an alias of the interface's own.
    again = get_codec("fortigate_cli").parse(rendered)
    assert [r for r in again.dropped_tier3_sections if "set alias" in r] == []


def test_a_cut_is_a_warning_of_the_job() -> None:
    text = "interface Ethernet1\n   description " + "x" * 300 + "\n   no switchport\n!\n"
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("fortigate_cli"), text, port_rename_map={},
    )
    assert [w for w in job.warnings if "300 characters" in w and "so it is cut" in w]


def test_a_vlans_alias_is_its_label() -> None:
    """On a switch interface the VLAN is one of the tree, and holds it."""
    text = (
        'config system interface\n    edit "lan"\n        set type hard-switch\n    next\n'
        '    edit "VL_10"\n' + ALIAS + DESCRIPTION
        + '        set interface "lan"\n        set vlanid 10\n    next\nend\n'
    )
    tree = get_codec("fortigate_cli").parse(text)
    assert [(v.id, v.description) for v in tree.vlans] == [(10, "UPLINK")]
    assert not [r for r in tree.dropped_tier3_sections if "set alias" in r]
    assert _texts(_job(text, "fortigate_cli").rendered) == [
        'set alias "UPLINK"', f'set description "{LONG}"',
    ]


@pytest.mark.parametrize("copied", [
    lambda tree: tree.model_copy(), lambda tree: tree.model_copy(deep=True),
])
def test_a_copy_of_the_tree_keeps_the_alias(copied) -> None:
    """The alias is a private attribute, which the renderers' own copies
    of a tree have to carry."""
    codec = get_codec("fortigate_cli")
    tree = copied(codec.parse(_config(ALIAS + DESCRIPTION)))
    assert _texts(codec.render(tree)) == ['set alias "UPLINK"', f'set description "{LONG}"']


def _by_edit(rendered: str) -> dict[str, list[str]]:
    """The two texts of each ``edit`` of ``config system interface``."""
    body = rendered.split("config system interface\n", 1)[1].split("\nend\n", 1)[0]
    return {
        block.split('"', 2)[1]: _texts(block)
        for block in body.split("    edit ")[1:]
    }


def test_two_ports_that_swap_names_keep_their_own_texts() -> None:
    text = "config system interface\n" + "".join(
        f'    edit "port{n}"\n        set vdom "root"\n        set ip 192.0.{n}.1 255.255.255.0\n'
        f'        set type physical\n        set alias "A{n}"\n        set description "of {n}"\n    next\n'
        for n in (1, 2)
    ) + "end\n"
    codec = get_codec("fortigate_cli")
    job = run_plan_with_checked_names(
        codec, codec, text, port_rename_map={"port1": "port2", "port2": "port1"},
    )
    assert _by_edit(job.rendered) == {
        "port2": ['set alias "A1"', 'set description "of 1"'],
        "port1": ['set alias "A2"', 'set description "of 2"'],
    }


@pytest.mark.parametrize("parent", ["hard-switch", "physical"])
def test_two_vlans_that_swap_numbers_keep_their_own_texts(parent: str) -> None:
    """On a hardware switch the alias is the VLAN's label; on a port the
    interface is a routed sub-interface, with the alias beside it."""
    text = (
        f'config system interface\n    edit "port1"\n        set type {parent}\n    next\n'
        + "".join(
            f'    edit "V{n}"\n        set vdom "root"\n        set ip 192.0.{n}.1 255.255.255.0\n'
            f'        set alias "A{n}"\n        set description "of {n}"\n'
            f'        set interface "port1"\n        set vlanid {n}\n    next\n'
            for n in (10, 20)
        ) + "end\n"
    )
    codec = get_codec("fortigate_cli")
    job = run_plan_with_checked_names(
        codec, codec, text, port_rename_map={}, vlan_rename_map={10: 20, 20: 10},
    )
    found = {}
    for block in job.rendered.split("    edit ")[1:]:
        block = block.split("    next")[0]
        if "set vlanid" in block:
            address = block.split("set ip ", 1)[1].split()[0]
            found[address] = (int(block.split("set vlanid ", 1)[1].split()[0]), _texts(block))
    assert found == {
        "192.0.10.1": (20, ['set alias "A10"', 'set description "of 10"']),
        "192.0.20.1": (10, ['set alias "A20"', 'set description "of 20"']),
    }


@pytest.mark.parametrize(("length", "wanted"), [
    (25, 'set alias "{}"'), (26, 'set description "{}"'), (255, 'set description "{}"'),
])
def test_a_length_counts_characters(length: int, wanted: str) -> None:
    """Fortinet's page does not say characters or bytes: a text in
    another alphabet, two bytes a character, is cut by characters."""
    text = "\u0436" * length
    codec = get_codec("fortigate_cli")
    for more, shown in (("", text), ("\u0436" * (length == 255), text)):
        tree = CanonicalIntent(interfaces=[CanonicalInterface(name="port1", description=text + more)])
        assert _texts(codec.render(tree)) == [wanted.format(shown)]


def test_the_alias_beside_the_tree_is_one_line_and_is_sanitised() -> None:
    """No walk of the tree's fields sees it."""
    text = _config('        set alias "UP\nend\nLINK"\n' + DESCRIPTION)
    assert 'set alias "UP end LINK"' in _texts(_job(text, "fortigate_cli").rendered)
    clean = sanitize_text(_config(ALIAS + DESCRIPTION), "fortigate_cli").sanitized_text
    assert "UPLINK" not in clean and LONG not in clean
