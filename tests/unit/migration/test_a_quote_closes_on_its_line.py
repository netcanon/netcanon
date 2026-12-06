"""A set-form line whose quoted value does not close on it is refused in
words by the Junos and VyOS parsers.

Both read the set form a statement a line.  A line that opened a quote
and did not close it was read as far as the line went, and the lines
after it were read as statements of their own: text of the value shaped
like a statement -- here an account with super-user rights -- was
configuration, written onto every target in a job that said nothing.
Where the value ends cannot be told from the text, so the parser
refuses it, naming the line and quoting nothing of it.

Tested here:

(a) each such text is refused, by its line, quoting nothing; through
    the pipeline the job fails onto every public codec and no output
    holds the account;
(b) what is not such a text is read as it was: a quoted value closed on
    its line, an escaped quote inside one, a VyOS value with an
    apostrophe inside its quotes, and a Junos ``'`` that does not close
    (whether the device takes it for a quote is not established);
(c) the hierarchical forms are not refused, and make no account of a
    value of several lines;
(d) no committed input of either codec has such a line;
(e) the check, taken out, lets the account through.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.codecs.vyos import parse as vyos_parse
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: The account the value's text would make, and the value's own words.
_ACCOUNT = "intruder"
_VALUE_WORDS = ("Authorised", "only")


def _junos_set(opening: str) -> str:
    """A Junos set form whose third line is *opening*, a statement whose
    ``"`` is not closed on its line."""
    return (
        "set version 21.4R3\n"
        "set system host-name r1\n"
        f"{opening}\n"
        f"set system login user {_ACCOUNT} class super-user\n"
        'only"\n'
        "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n"
    )


#: Each statement of the set form whose words are read, opening a quote.
_JUNOS_OPENINGS = {
    "set": 'set system login message "Authorised',
    "set, a backslash at its end": 'set system login message "Authorised\\',
    # Read as a quote, the ``'`` hid the ``"`` after it.
    "set, a ' before it": 'set system login message Bob\'s "Authorised',
    "deactivate": 'deactivate interfaces ge-0/0/0 description "Authorised',
    "delete": 'delete interfaces ge-0/0/0 description "Authorised',
}

_VYOS_SET = (
    "set system host-name 'r1'\n"
    "set system login banner pre-login 'Authorised\n"
    f"set system login user {_ACCOUNT} authentication plaintext-password 'fakePlainNotReal'\n"
    "only'\n"
    "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
)

#: Each text, its codec and the line it opens its quote on.
_OPEN = {
    **{
        f"juniper_junos {name}": ("juniper_junos", _junos_set(line), 3)
        for name, line in _JUNOS_OPENINGS.items()
    },
    "vyos": ("vyos", _VYOS_SET, 2),
}


# ---------------------------------------------------------------------------
# (a) Refused, by its line, quoting nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_OPEN))
def test_the_text_is_refused_by_its_line(name: str) -> None:
    codec, text, line = _OPEN[name]
    with pytest.raises(ParseError) as caught:
        get_codec(codec).parse(text)
    message = str(caught.value)
    assert message.startswith(f"{codec}: line {line} opens a quoted value"), message
    for word in (_ACCOUNT, *_VALUE_WORDS):
        assert word not in message
    assert caught.value.snippet == ""


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("name", sorted(_OPEN))
def test_no_target_holds_the_account(name: str, target: str) -> None:
    codec, text, line = _OPEN[name]
    job = run_plan(get_codec(codec), get_codec(target), text)
    assert job.status is MigrationJobStatus.failed
    assert f"line {line} opens a quoted value" in (job.error or "")
    assert _ACCOUNT not in (job.rendered or "")


# ---------------------------------------------------------------------------
# (b) What is not such a text is read as it was
# ---------------------------------------------------------------------------


def _descriptions(codec: str, text: str) -> dict[str, str | None]:
    tree = get_codec(codec).parse(text)
    return {i.name: i.description for i in tree.interfaces}


def test_junos_reads_a_value_closed_on_its_line() -> None:
    text = (
        "set system host-name r1\n"
        'set interfaces ge-0/0/0 description "WAN uplink"\n'
        'set interfaces ge-0/0/1 description "say \\"hi\\""\n'
        "set interfaces ge-0/0/2 description Bob's\n"
        "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n"
    )
    got = _descriptions("juniper_junos", text)
    assert got["ge-0/0/0"] == "WAN uplink"
    assert got["ge-0/0/1"] == 'say "hi"'
    # A ``'`` the line does not close is a character of the word.
    assert got["ge-0/0/2"] == "Bob's"


def test_vyos_reads_a_value_closed_on_its_line() -> None:
    text = (
        "set system host-name 'r1'\n"
        "set interfaces ethernet eth0 description 'Bob's link'\n"
        "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
        "set interfaces ethernet eth1 description 'say \"hi\"'\n"
        "set interfaces ethernet eth2 description WAN\n"
    )
    got = _descriptions("vyos", text)
    assert got["eth0"] == "Bob's link"
    assert got["eth1"] == 'say "hi"'
    assert got["eth2"] == "WAN"


# ---------------------------------------------------------------------------
# (c) The hierarchical forms
# ---------------------------------------------------------------------------

_JUNOS_BLOCK = f"""version 21.4R3;
system {{
    host-name r1;
    login {{
        message "Authorised
    user {_ACCOUNT} {{
        class super-user;
    }}
only";
    }}
}}
interfaces {{
    ge-0/0/0 {{
        unit 0 {{
            family inet {{
                address 192.0.2.1/24;
            }}
        }}
    }}
}}
"""

_VYOS_BOOT = f"""system {{
    host-name r1
    login {{
        banner {{
            pre-login "Authorised
        user {_ACCOUNT} {{
            authentication {{
                plaintext-password fakePlainNotReal
            }}
        }}
only"
        }}
    }}
}}
interfaces {{
    ethernet eth0 {{
        address 192.0.2.1/24
    }}
}}
"""


@pytest.mark.parametrize(
    ("codec", "text"),
    [("juniper_junos", _JUNOS_BLOCK), ("vyos", _VYOS_BOOT)],
)
def test_the_hierarchical_form_makes_no_account(codec: str, text: str) -> None:
    tree = get_codec(codec).parse(text)
    assert _ACCOUNT not in [u.name for u in tree.local_users]


# ---------------------------------------------------------------------------
# (d) No committed input has such a line
# ---------------------------------------------------------------------------


def _committed(codec: str, folder: str, pattern: str) -> list[Path]:
    found = sorted((_FIXTURES / "real" / folder).glob(pattern))
    found += sorted((_FIXTURES / "synthetic" / codec).glob(pattern))
    assert found, (codec, pattern)
    return found


def test_no_committed_junos_set_form_opens_a_quote() -> None:
    for path in _committed("juniper_junos", "junos", "*.set"):
        lines = path.read_text(encoding="utf-8").splitlines()
        assert [n for n, line in enumerate(lines, 1) if junos_parse._opens_a_quote(line.strip())] == [], path.name


def test_no_committed_vyos_input_opens_a_quote() -> None:
    for path in _committed("vyos", "vyos", "*.conf"):
        assert vyos_parse._first_open_quote(path.read_text(encoding="utf-8")) == 0, path.name


# ---------------------------------------------------------------------------
# (e) The check, taken out, lets the account through
# ---------------------------------------------------------------------------


def test_without_the_junos_check_the_account_is_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(junos_parse, "_opens_a_quote", lambda line: False)
    tree = get_codec("juniper_junos").parse(_junos_set(_JUNOS_OPENINGS["set"]))
    assert _ACCOUNT in [u.name for u in tree.local_users]


def test_without_the_vyos_check_the_account_is_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vyos_parse, "_first_open_quote", lambda raw: 0)
    tree = get_codec("vyos").parse(_VYOS_SET)
    assert _ACCOUNT in [u.name for u in tree.local_users]
