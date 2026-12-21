"""An account the source holds disabled is never written open.

RouterOS, OPNsense and VyOS lock an account and keep it.  Their parsers
read one with ``CanonicalLocalUser.disabled`` set, and a target is handed
it only where its codec says it writes the account back disabled
(``CodecBase.writes_disabled_user``, ``False`` unless a codec says
otherwise): RouterOS, OPNsense and VyOS, each for an account of its own
platform.  Everywhere else the account is left out before anything of the
pipeline reads the tree, and again at the boundary each ``render``
crosses (:mod:`netcanon.migration._disabled_accounts`).

What is written is read twice: as text, by a reader typed here for each
platform's own form of the lock, and by the platform's own parser.  A
codec made here that says nothing is handed such an account by nobody,
and each gate is taken out in turn to show that the checks see it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, ClassVar

import pytest
from defusedxml import ElementTree as DET

import netcanon.migration  # noqa: F401  (registers the codecs)
from netcanon.migration import _disabled_accounts
from netcanon.migration._tier3_detection import is_disabled_account_part_row, left_out_rows
from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalLocalUser
from netcanon.migration.canonical.local_user_names import translate_local_user_names
from netcanon.migration.codecs import base
from netcanon.migration.codecs._mock.codec import MockCodec
from netcanon.migration.codecs.base import CodecBase
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import CapabilityMatrix, DeviceClass, MigrationJobStatus
from netcanon.services import migration_pipeline
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools import sanitize
from tests.unit.migration.test_a_role_is_the_platforms_own import PLATFORMS, _a_hash_it_takes
from tests.unit.migration.test_an_account_with_no_password import _accounts

pytestmark = pytest.mark.unit

#: Not the hash of anything: the shapes of a crypt(3) SHA-512 one and of
#: a bcrypt one.
_SHA512 = "$6$fakesaltfakesalt$" + "fakeHash" * 10 + "abcdef"
_BCRYPT = "$2y$10$" + "fakeHash" * 6 + "abcde"

#: Each platform that locks an account: a config with ``zqlocked``, which
#: is locked, and ``zqopen``, which is not, each with a password; and the
#: row of an account that is left out.
SOURCES: dict[str, str] = {
    "mikrotik_routeros": (
        "/system identity\nset name=r1\n/user\n"
        "add address=192.0.2.0/24 disabled=yes group=full name=zqlocked password=Typed-pw1\n"
        "add group=full name=zqopen password=Typed-pw2\n"
    ),
    "opnsense": (
        "<opnsense><system><hostname>fw1</hostname>"
        f"<user><name>zqlocked</name><password>{_BCRYPT}</password><disabled>1</disabled></user>"
        f"<user><name>zqopen</name><password>{_BCRYPT}</password></user>"
        "</system></opnsense>"
    ),
    "vyos": (
        "system {\n    host-name r1\n    login {\n"
        "        user zqlocked {\n            authentication {\n"
        f"                encrypted-password {_SHA512}\n            }}\n"
        "            disable\n        }\n"
        "        user zqopen {\n            authentication {\n"
        f"                encrypted-password {_SHA512}\n            }}\n        }}\n"
        "    }\n}\n"
    ),
}

_WHY = "an account the source holds disabled, so no one logs in with it; not translated"
ROWS = {
    "mikrotik_routeros": f"disabled: user ({_WHY})",
    "opnsense": f"disabled: system user ({_WHY})",
    "vyos": f"disabled: system login user ({_WHY})",
}


def locked_in(platform: str, text: str, name: str) -> bool | None:
    """Whether *text*, a config of *platform*, holds account *name*
    disabled; ``None`` where it has no such account.  Typed here for each
    platform's own form, and no parser of the product's is asked."""
    if platform == "mikrotik_routeros":
        (line,) = [
            line for line in text.splitlines()
            if line.startswith("add ") and re.search(rf"\bname={name}\b", line)
        ] or [""]
        return " disabled=yes " in f"{line} " if line else None
    if platform == "opnsense":
        users = [
            user for user in DET.fromstring(text).findall("system/user")
            if user.findtext("name") == name
        ]
        return users[0].findtext("disabled") == "1" if users else None
    block = re.search(
        rf"^        user {name} \{{\n(.*?)^        \}}\n", text, re.MULTILINE | re.DOTALL,
    )
    return "            disable" in block.group(1).splitlines() if block else None


def job_of(source: str, target: CodecBase, text: str = "", **more: Any):
    return run_plan_with_checked_names(
        get_codec(source), target, text or SOURCES[source], port_rename_map={}, **more,
    )


# ---------------------------------------------------------------------------
# Onto its own platform
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("platform", sorted(SOURCES))
def test_the_reader_of_this_module_reads_the_source(platform: str) -> None:
    assert locked_in(platform, SOURCES[platform], "zqlocked") is True
    assert locked_in(platform, SOURCES[platform], "zqopen") is False
    assert locked_in(platform, SOURCES[platform], "zqnone") is None


@pytest.mark.parametrize("platform", sorted(SOURCES))
def test_onto_its_own_platform_the_account_is_written_disabled(platform: str) -> None:
    job = job_of(platform, get_codec(platform))
    assert job.status == MigrationJobStatus.completed, (job.error, job.warnings)
    assert ROWS[platform] not in job.dropped_tier3_sections
    assert locked_in(platform, job.rendered, "zqlocked") is True
    assert locked_in(platform, job.rendered, "zqopen") is False
    read = get_codec(platform).parse(job.rendered)
    sent = get_codec(platform).parse(SOURCES[platform])
    assert [user.model_dump() for user in read.local_users] == [
        user.model_dump() for user in sent.local_users
    ]
    assert [(user.name, user.disabled) for user in read.local_users] == [
        ("zqlocked", True), ("zqopen", False),
    ]


#: The password taken out of the account that is locked.
_NO_PASSWORD = {
    "mikrotik_routeros": (" password=Typed-pw1", ""),
    "opnsense": (f"<name>zqlocked</name><password>{_BCRYPT}</password>", "<name>zqlocked</name>"),
    "vyos": (
        "user zqlocked {\n            authentication {\n"
        f"                encrypted-password {_SHA512}\n            }}\n",
        "user zqlocked {\n",
    ),
}


@pytest.mark.parametrize("platform", sorted(SOURCES))
def test_a_locked_account_with_no_password_is_left_out(platform: str) -> None:
    """Written with none it would be open to anybody once it is enabled;
    a RouterOS export holds no password at all."""
    old, new = _NO_PASSWORD[platform]
    assert SOURCES[platform].count(old) == 1
    job = job_of(platform, get_codec(platform), SOURCES[platform].replace(old, new))
    assert "zqlocked" not in job.rendered
    assert not any("zqlocked" in told for told in job.warnings)
    assert ROWS[platform] in job.dropped_tier3_sections
    assert locked_in(platform, job.rendered, "zqopen") is False


def test_a_routeros_account_with_two_networks_is_left_out() -> None:
    """RouterOS is given one network for an account, so one of two is not
    written, locked or not."""
    text = SOURCES["mikrotik_routeros"].replace("192.0.2.0/24", "192.0.2.0/24,198.51.100.0/24")
    job = job_of("mikrotik_routeros", get_codec("mikrotik_routeros"), text)
    assert "zqlocked" not in job.rendered
    assert ROWS["mikrotik_routeros"] in job.dropped_tier3_sections


@pytest.mark.parametrize("platform", sorted(SOURCES))
def test_a_config_of_a_locked_account_alone(platform: str) -> None:
    """It is something the parser read: onto its own platform the job is
    ``completed`` and has it, and onto another it is not."""
    text = {
        "mikrotik_routeros": "/user\nadd disabled=yes group=full name=zqlocked password=Typed-pw1\n",
        "opnsense": (
            f"<opnsense><system><user><name>zqlocked</name><password>{_BCRYPT}</password>"
            "<disabled>1</disabled></user></system></opnsense>"
        ),
        "vyos": (
            f"set system login user zqlocked authentication encrypted-password '{_SHA512}'\n"
            "set system login user zqlocked disable\n"
        ),
    }[platform]
    own = job_of(platform, get_codec(platform), text)
    assert own.status == MigrationJobStatus.completed, own.error
    assert locked_in(platform, own.rendered, "zqlocked") is True
    other = job_of(platform, get_codec("juniper_junos"), text)
    assert other.status != MigrationJobStatus.completed
    assert "zqlocked" not in (other.rendered or "")


# ---------------------------------------------------------------------------
# Nobody else is handed one
# ---------------------------------------------------------------------------


def written_open(target: str, vendor: str) -> list[str]:
    """What is wrong with the output of *target* for a tree of *vendor*
    that holds ``zqlocked``, disabled, with a password *target* takes,
    beside ``zqopen``: handed to ``render`` as it is, with no pipeline."""
    secret = _a_hash_it_takes(target)
    own = target in SOURCES and get_codec(target).capabilities.vendor_id == vendor
    # AOS-S writes one account of each of its two roles; VyOS writes none
    # below an administrator, and its parser reads none.
    level = 15 if own else 1
    tree = CanonicalIntent(hostname="sw1", source_vendor=vendor, local_users=[
        CanonicalLocalUser(name="zqlocked", privilege_level=level, hashed_password=secret, disabled=True),
        CanonicalLocalUser(name="zqopen", privilege_level=15, hashed_password=secret),
    ])
    text = get_codec(target).render(tree)
    assert [user.name for user in tree.local_users] == ["zqlocked", "zqopen"]
    said = []
    if not _accounts(target, text, "zqopen"):
        said.append("zqopen: not written")
    if own:
        if locked_in(target, text, "zqlocked") is not True:
            said.append("zqlocked: not written as disabled")
    elif "zqlocked" in text:
        said.append(f"zqlocked: in the output, {_accounts(target, text, 'zqlocked')[:1]}")
    return said


WRITERS = [name for name in list_public_codecs() if name != "cisco_iosxe"]


@pytest.mark.parametrize("vendor", PLATFORMS)
@pytest.mark.parametrize("target", WRITERS)
def test_no_renderer_writes_one_open(target: str, vendor: str) -> None:
    assert written_open(target, vendor) == []


def test_the_codecs_that_write_one() -> None:
    """Every public codec is asked, with an account that only its being
    disabled could keep out."""
    def writes(name: str, vendor: str) -> bool:
        user = CanonicalLocalUser(
            name="zqlocked", disabled=True,
            hashed_password="" if name == "cisco_iosxe" else _a_hash_it_takes(name),
        )
        return get_codec(name).writes_disabled_user(user, vendor)

    assert {
        (name, vendor) for name in list_public_codecs() for vendor in PLATFORMS
        if writes(name, vendor)
    } == {(name, name) for name in SOURCES}


class _SaysNothing(CodecBase):
    """A codec somebody adds later: it renders accounts, and says nothing
    of ones that are disabled."""

    name: ClassVar[str] = "zq_says_nothing"
    handed: ClassVar[list[tuple[str, bool]]] = []
    _CAPS: ClassVar[CapabilityMatrix] = MockCodec._CAPS.model_copy(
        update={"device_classes": list(DeviceClass), "adapter": "zq_says_nothing"},
    )

    @property
    def capabilities(self) -> CapabilityMatrix:
        return self._CAPS

    def parse(self, raw: str) -> CanonicalIntent:
        return CanonicalIntent(hostname=raw.strip())

    def render(self, tree: Any) -> str:
        type(self).handed = [(user.name, user.disabled) for user in tree.local_users]
        return "".join(f"account {user.name}\n" for user in tree.local_users)


def a_codec_that_says_nothing_sees(source: str) -> list[tuple[str, bool]]:
    job = job_of(source, _SaysNothing())
    assert job.rendered == "account zqopen\n", job.error
    assert ROWS[source] in job.dropped_tier3_sections
    assert not any("zqlocked" in told for told in job.warnings)
    _SaysNothing().render(get_codec(source).parse(SOURCES[source]))
    return _SaysNothing.handed


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_codec_that_says_nothing_never_sees_one(source: str) -> None:
    assert a_codec_that_says_nothing_sees(source) == [("zqopen", False)]


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


_PART = "part of an account the source holds disabled; not translated"
_PARTS = SOURCES["opnsense"].replace(
    "<disabled>1</disabled>",
    "<disabled>1</disabled><descr>zqdescr</descr><expires>01/01/2000</expires><uid/>",
)


def test_what_is_not_carried_with_an_account_is_said_where_it_is_written() -> None:
    rows = [
        f"disabled: system user descr ({_PART})",
        f"disabled: system user expires ({_PART})",
    ]
    assert job_of("opnsense", get_codec("opnsense"), _PARTS).dropped_tier3_sections == rows
    assert all(is_disabled_account_part_row(row) for row in rows)


def test_the_parts_stay_where_one_of_two_accounts_is_written() -> None:
    """Two are locked and one of them, with no password, is left out: the
    parts of the other are still said."""
    text = _PARTS.replace(
        "</system>", "<user><name>zqbare</name><disabled>1</disabled></user></system>",
    )
    job = job_of("opnsense", get_codec("opnsense"), text)
    assert locked_in("opnsense", job.rendered, "zqlocked") is True
    assert "zqbare" not in job.rendered
    assert job.dropped_tier3_sections == [
        f"disabled: system user descr ({_PART})",
        f"disabled: system user expires ({_PART})",
        ROWS["opnsense"],
    ]


def test_the_row_of_an_account_stands_for_its_parts_where_it_is_not() -> None:
    job = job_of("opnsense", get_codec("juniper_junos"), _PARTS)
    assert job.dropped_tier3_sections == [ROWS["opnsense"]]
    assert not is_disabled_account_part_row(ROWS["opnsense"])


def test_no_other_row_is_taken_for_a_part() -> None:
    kept = [
        "<system><user><descr>",
        *left_out_rows([("disabled-user", ("system", "user")), ("disabled", ("dhcpd", "lan"))]),
    ]
    assert not any(is_disabled_account_part_row(row) for row in kept)
    twice = left_out_rows([("disabled-user-part", ("system", "user", "descr"))] * 2)
    assert twice == [f"disabled: system user descr ({_PART}; 2 statements)"]
    assert is_disabled_account_part_row(twice[0])


def test_the_accounts_left_out_are_one_row_that_counts_them() -> None:
    tree = get_codec("mikrotik_routeros").parse(
        "/user\nadd name=a disabled=yes group=full\nadd name=b disabled=yes group=read\n"
    )
    assert [(user.name, user.disabled) for user in tree.local_users] == [("a", True), ("b", True)]
    assert tree.dropped_tier3_sections == []
    left = _disabled_accounts.without_disabled_accounts(tree, lambda user, vendor: False)
    assert left.local_users == []
    assert left.dropped_tier3_sections == [f"disabled: user ({_WHY}; 2 statements)"]
    assert _disabled_accounts.without_disabled_accounts(left, lambda user, vendor: False) is left
    assert len(tree.local_users) == 2 and tree.dropped_tier3_sections == []


def test_a_tree_with_none_is_the_same_tree() -> None:
    def never(user: object, vendor: str) -> bool:
        raise AssertionError("asked of an account that is not disabled")

    tree = CanonicalIntent(hostname="sw1", local_users=[CanonicalLocalUser(name="a")])
    assert _disabled_accounts.without_disabled_accounts(tree, never) is tree
    other = {"/interfaces/eth0/ip": "192.0.2.1"}
    assert _disabled_accounts.without_disabled_accounts(other, never) is other


# ---------------------------------------------------------------------------
# Everything else that reads the accounts of a tree
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["zqlocked", "zqopen"])
def test_two_accounts_merged_are_disabled_where_one_is(first: str) -> None:
    """The password of a locked account is never put on an open one."""
    users = [
        CanonicalLocalUser(name="zqlocked", hashed_password="Typed-pw1", disabled=True),
        CanonicalLocalUser(name="zqopen"),
    ]
    if first == "zqopen":
        users.reverse()
    tree = CanonicalIntent(local_users=users)
    said = translate_local_user_names(tree, rename_map={"zqlocked": "zqopen"})
    assert [(user.name, user.disabled) for user in tree.local_users] == [("zqopen", True)]
    assert "so the merged account is disabled" in said.warnings[-1]


def test_a_merged_account_the_target_does_not_write_is_a_row() -> None:
    """The merged account has the password of the one stated first, which
    is open and whose password is a hash OPNsense does not take, and is
    disabled: it is left out, and the job says so."""
    text = (
        "<opnsense><system><hostname>fw1</hostname>"
        "<user><name>zqopen</name><password>$5$fake$hash</password></user>"
        f"<user><name>zqlocked</name><password>{_BCRYPT}</password><disabled>1</disabled></user>"
        "</system></opnsense>"
    )
    job = job_of(
        "opnsense", get_codec("opnsense"), text, local_user_rename_map={"zqlocked": "zqopen"},
    )
    assert locked_in("opnsense", job.rendered, "zqopen") is None
    assert "zqlocked" not in job.rendered
    assert job.dropped_tier3_sections == [ROWS["opnsense"]]


def test_two_open_accounts_merged_are_open() -> None:
    tree = CanonicalIntent(local_users=[
        CanonicalLocalUser(name="a"), CanonicalLocalUser(name="b"),
    ])
    said = translate_local_user_names(tree, rename_map={"a": "b"})
    assert [(user.name, user.disabled) for user in tree.local_users] == [("b", False)]
    assert not any("disabled" in line for line in said.warnings)


@pytest.mark.parametrize("platform", sorted(SOURCES))
def test_an_account_renamed_stays_disabled(platform: str) -> None:
    job = job_of(platform, get_codec(platform), local_user_rename_map={"zqlocked": "zqnew"})
    assert locked_in(platform, job.rendered, "zqnew") is True
    assert locked_in(platform, job.rendered, "zqlocked") is None


def test_the_list_of_accounts_to_rename_has_none_that_is_left_out() -> None:
    names = {"zqlocked", "zqopen"}
    own = job_of("vyos", get_codec("vyos"), local_user_rename_map={})
    other = job_of("vyos", get_codec("arista_eos"), local_user_rename_map={})
    assert set(own.source_local_users) == names
    assert set(other.source_local_users) == {"zqopen"}


@pytest.mark.parametrize("platform", sorted(SOURCES))
def test_the_sanitised_text_holds_it_disabled(platform: str) -> None:
    done = sanitize.sanitize_text(SOURCES[platform], platform)
    assert "zqlocked" not in done.sanitized_text
    read = get_codec(platform).parse(done.sanitized_text)
    assert [user.disabled for user in read.local_users] == [True, False]
    assert [
        locked_in(platform, done.sanitized_text, user.name) for user in read.local_users
    ] == [True, False]
    old, new = _NO_PASSWORD[platform]
    bare = sanitize.sanitize_text(SOURCES[platform].replace(old, new), platform)
    assert [user.disabled for user in get_codec(platform).parse(bare.sanitized_text).local_users] == [False]
    # Nor does the list of what was replaced name an account that is not
    # in the text.
    replaced = {sub.original for sub in bare.substitutions}
    assert "zqopen" in replaced and "zqlocked" not in replaced


STORED = sorted((Path(__file__).resolve().parents[2] / "fixtures" / "stored_trees").glob("*.json"))


@pytest.mark.parametrize("path", STORED, ids=[path.stem for path in STORED])
def test_a_tree_stored_before_the_field_holds_no_disabled_account(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    tree = CanonicalIntent.model_validate(data)
    assert not any("disabled" in user for user in data.get("local_users", []))
    assert not any(user.disabled for user in tree.local_users)


def test_a_stored_tree_keeps_the_flag() -> None:
    tree = get_codec("vyos").parse(SOURCES["vyos"])
    again = CanonicalIntent.model_validate_json(tree.model_dump_json())
    assert [user.disabled for user in again.local_users] == [True, False]


# ---------------------------------------------------------------------------
# The checks can fail
# ---------------------------------------------------------------------------


def _let_all(tree: Any, writes: object) -> Any:
    del writes
    return tree


def test_with_no_gate_a_codec_that_says_nothing_writes_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "without_disabled_accounts", _let_all)
    monkeypatch.setattr(migration_pipeline, "without_disabled_accounts", _let_all)
    assert job_of("vyos", _SaysNothing()).rendered == "account zqlocked\naccount zqopen\n"
    assert _SaysNothing.handed == [("zqlocked", True), ("zqopen", False)]
    with pytest.raises(AssertionError):
        a_codec_that_says_nothing_sees("vyos")
    open_on = {target for target in WRITERS if written_open(target, "vyos")}
    assert open_on == set(WRITERS) - {"vyos"}


def test_with_the_gate_of_the_render_alone_the_output_has_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """The row is the pipeline's: the first gate is where it is made."""
    monkeypatch.setattr(migration_pipeline, "without_disabled_accounts", _let_all)
    job = job_of("vyos", _SaysNothing())
    assert job.rendered == "account zqopen\n"
    assert ROWS["vyos"] not in job.dropped_tier3_sections


def test_with_the_gate_of_the_pipeline_alone_a_render_is_handed_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "without_disabled_accounts", _let_all)
    assert job_of("vyos", _SaysNothing()).rendered == "account zqopen\n"
    assert a_codec_that_says_nothing_sees("vyos") == [("zqlocked", True), ("zqopen", False)]


@pytest.mark.parametrize("target", WRITERS)
def test_a_codec_that_says_yes_to_all_is_caught(
    monkeypatch: pytest.MonkeyPatch, target: str,
) -> None:
    monkeypatch.setattr(
        type(get_codec(target)), "writes_disabled_user", lambda self, user, vendor: True,
    )
    vendor = next(name for name in sorted(SOURCES) if name != target)
    assert written_open(target, vendor) != []
