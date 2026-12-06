"""The cross-mesh results show no secret.

``tools/run_full_mesh.py`` writes each drifted cell's two sides into
the committed results table and the reconciliation baseline.  It wrote
them as they were parsed, so the table held every local user's hash,
RADIUS key and SNMP community of the committed inputs it drifted on,
and a v3 user's passphrase wherever the target wrote no ``snmp``.
Each secret leaf is a short digest of it now, from the dump on: two
secrets are still equal or not, so no cell moves.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from netcanon.migration.canonical import intent as intent_module
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
    CanonicalVRRPGroup,
)

pytestmark = pytest.mark.unit

_RUNNER_PATH = Path(__file__).resolve().parents[3] / "tools" / "run_full_mesh.py"
_spec = importlib.util.spec_from_file_location("run_full_mesh_h", _RUNNER_PATH)
assert _spec is not None and _spec.loader is not None
run_full_mesh = importlib.util.module_from_spec(_spec)
sys.modules["run_full_mesh_h"] = run_full_mesh
_spec.loader.exec_module(run_full_mesh)

compute_field_disposition = run_full_mesh.compute_field_disposition

#: Every secret value in the trees below starts with this, and nothing
#: else in them does.
_MARK = "fakeSecret"


def _tree(suffix: str, *, snmp: bool = True) -> CanonicalIntent:
    """A tree with a secret in each place one goes, each ending *suffix*."""
    return CanonicalIntent(
        hostname="r1",
        interfaces=[
            CanonicalInterface(
                name="vlan10",
                vrrp_groups=[CanonicalVRRPGroup(group_id=1, authentication=f"{_MARK}Vrrp{suffix}")],
            ),
        ],
        local_users=[CanonicalLocalUser(name="admin", hashed_password=f"$6${_MARK}User{suffix}")],
        radius_servers=[CanonicalRADIUSServer(host="192.0.2.10", key=f"{_MARK}Radius{suffix}")],
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community=f"{_MARK}Community{suffix}")],
            trap_hosts=[CanonicalSNMPTrapHost(address="192.0.2.20", community=f"{_MARK}Trap{suffix}")],
            v3_users=[
                CanonicalSNMPv3User(
                    name="opA",
                    auth_protocol="sha",
                    auth_passphrase=f"0x{_MARK}Auth{suffix}",
                    priv_protocol="aes",
                    priv_passphrase=f"0x{_MARK}Priv{suffix}",
                ),
            ],
        )
        if snmp
        else None,
    )


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (_tree("A"), _tree("B")),
        (_tree("A"), _tree("A", snmp=False)),
        (_tree("A", snmp=False), _tree("A")),
    ],
    ids=["every-secret-differs", "target-writes-no-snmp", "source-has-no-snmp"],
)
def test_no_cell_shows_a_secret(source: CanonicalIntent, target: CanonicalIntent) -> None:
    out = compute_field_disposition(source, target)
    assert _MARK not in repr(out)
    # And the cells drifted, so their sides were written.
    drifted = {field for field, record in out.items() if not record.get("preserved")}
    assert {"snmp"} <= drifted


def test_a_secret_that_differs_still_drifts_and_one_that_does_not_still_holds() -> None:
    """The digest keeps equal secrets equal and different ones apart."""
    same = compute_field_disposition(_tree("A"), _tree("A"))
    assert all(same[f]["preserved"] for f in ("interfaces", "local_users", "radius_servers", "snmp"))
    other = compute_field_disposition(_tree("A"), _tree("B"))
    for field in ("interfaces", "local_users", "radius_servers", "snmp"):
        assert other[field]["preserved"] is False, field


def test_an_empty_secret_stays_empty() -> None:
    """An empty leaf is not a secret: a digest there would say one was set."""
    hidden = run_full_mesh._hidden({"key": "", "community": "x", "name": "x"})
    assert hidden["key"] == ""
    assert hidden["name"] == "x"
    assert hidden["community"].startswith("<hidden ") and "x" not in hidden["community"][8:]


#: Field names of the canonical model that look like a secret's and are
#: not one: a protocol, a port, the kind of value a passphrase is, and an
#: OPNsense zone's key (the element an interface is configured under,
#: ``lan`` or ``opt1``: a name, not a secret).
_NOT_SECRETS = {
    "auth_kind", "priv_kind", "auth_protocol", "priv_protocol", "auth_port",
    "zone_key",
}


def test_every_secret_field_of_the_model_is_hidden() -> None:
    """A new secret field of the canonical model is in ``_SECRET_LEAVES``
    or the table prints it."""
    shaped = re.compile(r"key|secret|passw|passphrase|community|psk|auth|hash")
    names = set()
    for _, cls in inspect.getmembers(intent_module, inspect.isclass):
        if issubclass(cls, BaseModel) and cls.__module__ == intent_module.__name__:
            names |= {name for name in cls.model_fields if shaped.search(name)}
    assert names - _NOT_SECRETS == set(run_full_mesh._SECRET_LEAVES)
