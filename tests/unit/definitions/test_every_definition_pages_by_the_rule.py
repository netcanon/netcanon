"""
The paging Hard Rule, over every shipped device definition.

The rule (``AGENTS.md``): never ``terminal length 0`` for Cisco paging;
use space injection, ``connection.cisco_more_paging: true``.  The
per-definition tests beside this module pin each definition they load,
and none of them loads the IOS-XE definitions.  This module reads every
shipped definition file instead, found by glob, so a definition added
later is checked without anyone listing it.

What it holds is what the rule says, and no more:

* no command a Cisco definition sends (its ``pre``, ``config`` and
  ``post`` commands, and its probe command) holds ``terminal length``;
* every Cisco IOS or IOS-XE definition sets ``cisco_more_paging: true``.
  The NX-OS and IOS XR definitions set it false, and rightly: space
  injection is for IOS and IOS-XE (``ConnectionConfig``), and those two
  page through their collector.

A definition of another vendor is not held to the rule here.  Some
per-definition tests check their own definition's ``pre`` commands for
``terminal length`` all the same; whether the rule should say so for
every vendor is a question for the rule, not for this check.

Each file is validated here, not through ``DefinitionLoader.load_all``,
which skips a file that does not validate with only a log line: a
definition this module cannot read fails it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from netcanon.definitions import LIBRARY_DIR
from netcanon.definitions.loader import _RESERVED_SUBDIRS
from netcanon.definitions.schema import DeviceDefinition

pytestmark = pytest.mark.unit

#: Library subdirectories that hold other schemas, not device definitions.
#: Written out here so that what is left out is visible; compared with the
#: loader's own set below.
_NOT_DEVICE_DEFINITIONS = frozenset({"target_profiles", "model_families"})

#: The Cisco definitions the rule is about, each with its ``os``.  They
#: must all be found: a library moved elsewhere fails here, rather than
#: passing over nothing.
_CISCO = {
    "cisco/ios-xe/17.x.yaml": "IOS-XE",
    "cisco/ios-xe/17.12.yaml": "IOS-XE",
    "cisco/ios-xr/7.x.yaml": "IOS-XR",
    "cisco/nx-os/10.x.yaml": "NX-OS",
}

#: The Cisco operating systems this module knows.  The IOS-XE clause
#: applies by ``os``, so a Cisco definition spelled another way would
#: escape it without a word: an ``os`` not listed fails instead.
_CISCO_OS = frozenset({"IOS", "IOS-XE", "IOS-XR", "NX-OS"})

#: Where the space-injection clause applies.
_SPACE_INJECTION_OS = frozenset({"IOS", "IOS-XE"})

#: At least this many shipped device definitions (twelve on 2026-12-24).
#: A new definition does not fail the module; a lost directory does.
_AT_LEAST = 12


def shipped_definitions(root: Path = LIBRARY_DIR) -> list[Path]:
    """Every ``*.yaml`` under *root* outside the directories of other schemas."""
    return sorted(
        path
        for path in root.rglob("*.yaml")
        if path.relative_to(root).parts[0] not in _NOT_DEVICE_DEFINITIONS
    )


def load(path: Path) -> DeviceDefinition:
    return DeviceDefinition(**yaml.safe_load(path.read_text(encoding="utf-8")))


def library_problems(root: Path = LIBRARY_DIR) -> list[str]:
    """What is wrong with where the definitions were looked for, in words."""
    found = {path.relative_to(root).as_posix() for path in shipped_definitions(root)}
    problems = [f"{name} not found" for name in sorted(set(_CISCO) - found)]
    if len(found) < _AT_LEAST:
        problems.append(f"{len(found)} definitions found, fewer than {_AT_LEAST}")
    return problems


def commands_sent(definition: DeviceDefinition) -> list[str]:
    sent = [*definition.commands.pre, definition.commands.config, *definition.commands.post]
    if definition.probe.command:
        sent.append(definition.probe.command)
    return sent


def paging_faults(definition: DeviceDefinition) -> list[str]:
    """What breaks the paging rule in one definition, in words."""
    if definition.vendor.casefold() != "cisco":
        return []
    faults = [f"sends {c!r}" for c in commands_sent(definition) if "terminal length" in c.casefold()]
    if definition.os not in _CISCO_OS:
        faults.append(f"a Cisco os this check does not know: {definition.os!r}")
    elif definition.os in _SPACE_INJECTION_OS and not definition.connection.cisco_more_paging:
        faults.append("does not set connection.cisco_more_paging: true")
    return faults


def _definition(**changes) -> DeviceDefinition:
    """A Cisco IOS-XE definition that keeps the rule, with *changes* applied."""
    raw = {
        "vendor": "Cisco",
        "os": "IOS-XE",
        "type_key": "Cisco",
        "connection": {"needs_enable": True, "cisco_more_paging": True},
        "commands": {"pre": [], "config": "show running-config", "post": []},
    }
    for key, value in changes.items():
        section, _, field = key.partition("__")
        if field:
            raw[section] = {**raw[section], field: value}
        else:
            raw[section] = value
    return DeviceDefinition(**raw)


def _rel(path: Path) -> str:
    return path.relative_to(LIBRARY_DIR).as_posix()


class TestTheLibrary:
    def test_it_is_where_it_is_looked_for(self) -> None:
        assert library_problems() == []

    def test_what_is_left_out_is_what_the_loader_leaves_out(self) -> None:
        assert _NOT_DEVICE_DEFINITIONS == _RESERVED_SUBDIRS

    @pytest.mark.parametrize("name", sorted(_CISCO))
    def test_each_cisco_definition_is_the_os_it_is_listed_as(self, name: str) -> None:
        definition = load(LIBRARY_DIR / name)
        assert (definition.vendor, definition.os) == ("Cisco", _CISCO[name])


class TestEveryDefinition:
    @pytest.mark.parametrize("path", shipped_definitions(), ids=_rel)
    def test_it_pages_by_the_rule(self, path: Path) -> None:
        assert paging_faults(load(path)) == []


class TestTheCheckFindsWhatItIsFor:
    """Each check is handed the defect it is for, and has to find it."""

    def test_a_definition_that_keeps_the_rule(self) -> None:
        assert paging_faults(_definition()) == []

    def test_terminal_length_in_any_command(self) -> None:
        assert paging_faults(_definition(commands__pre=["terminal length 0"])) == ["sends 'terminal length 0'"]
        assert paging_faults(_definition(commands__post=["Terminal Length 24"])) != []
        assert paging_faults(_definition(commands__config="terminal length 0 ; show run")) != []
        assert paging_faults(_definition(probe={"command": "terminal length 0"})) != []

    def test_ios_xe_without_space_injection(self) -> None:
        assert paging_faults(_definition(connection__cisco_more_paging=False)) == [
            "does not set connection.cisco_more_paging: true"
        ]
        assert paging_faults(_definition(os="IOS", connection__cisco_more_paging=False)) != []

    def test_nx_os_and_ios_xr_page_through_their_collector(self) -> None:
        for os in ("NX-OS", "IOS-XR"):
            assert paging_faults(_definition(os=os, connection__cisco_more_paging=False)) == []
            assert paging_faults(_definition(os=os, commands__pre=["terminal length 0"])) != []

    def test_a_cisco_os_spelled_another_way(self) -> None:
        assert paging_faults(_definition(os="IOS XE", connection__cisco_more_paging=False)) != []

    def test_another_vendor_is_not_held_to_it(self) -> None:
        other = _definition(vendor="Arista", os="EOS", connection__cisco_more_paging=False)
        assert paging_faults(other) == []

    def test_a_shipped_definition_with_the_defect_written_in(self, tmp_path: Path) -> None:
        library = tmp_path / "library"
        shutil.copytree(LIBRARY_DIR, library)
        target = library / "cisco" / "ios-xe" / "17.x.yaml"
        text = target.read_text(encoding="utf-8")
        assert "cisco_more_paging: true" in text and "pre: []" in text
        text = text.replace("cisco_more_paging: true", "cisco_more_paging: false", 1)
        target.write_text(text.replace("pre: []", 'pre: ["terminal length 0"]', 1), encoding="utf-8")
        faults = {
            path.relative_to(library).as_posix(): paging_faults(load(path))
            for path in shipped_definitions(library)
        }
        assert {name: found for name, found in faults.items() if found} == {
            "cisco/ios-xe/17.x.yaml": [
                "sends 'terminal length 0'",
                "does not set connection.cisco_more_paging: true",
            ]
        }

    def test_a_library_that_is_not_there(self, tmp_path: Path) -> None:
        problems = library_problems(tmp_path)
        assert f"0 definitions found, fewer than {_AT_LEAST}" in problems
        assert "cisco/ios-xe/17.x.yaml not found" in problems
