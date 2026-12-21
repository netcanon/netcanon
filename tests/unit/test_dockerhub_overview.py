"""The Docker Hub mirror's descriptions, and the job that sets them.

``tools/dockerhub_overview.py`` sets the mirror's short description (the
tagline in ``pyproject.toml``) and its overview
(``docs/docker-hub-overview.md``) at a stable release, from the
``dockerhub-overview`` job of ``.gitlab-ci.yml``.  These tests hold:

* both texts within Docker Hub's limits, on every change rather than at a
  release, and the overview's links absolute (Docker Hub resolves no path
  of this repository);
* the script's requests: the token to hub.docker.com only, a redirect
  refused, the token in no message, and a record read back that does not
  hold what was sent failing the run;
* the job: a stable tag, after the copy, both tokens present, reporting
  rather than gating, and the token it reads its own.

See also: SECURITY.md "Distribution channels and what each provides";
docs/IDENTITY.md "Tagline".
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "dockerhub_overview", _ROOT / "tools" / "dockerhub_overview.py"
)
hub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hub)

_TOKEN = "dckr_pat_not-a-real-token"
_ACCESS = "access-not-a-real-token"


# -- The two texts --------------------------------------------------------------


def test_both_texts_are_within_docker_hubs_limits() -> None:
    body = hub.payload(hub.short_description(), hub.overview())
    assert body["description"] == hub.short_description()
    assert len(body["description"].encode("utf-8")) <= hub.SHORT_LIMIT
    assert len(body["full_description"].encode("utf-8")) <= hub.OVERVIEW_LIMIT


def test_the_dry_run_sends_nothing_and_passes(capsys, monkeypatch) -> None:
    def refuse(*_a, **_k):
        raise AssertionError("a dry run opened a connection")

    monkeypatch.setattr(hub, "_opener", refuse)
    assert hub.main(["--dry-run"]) == 0
    assert "nothing sent" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("short", "full", "said"),
    [
        ("", "text", "short description is empty"),
        ("x" * 101, "text", "over 100"),
        ("one\ntwo", "text", "more than one line"),
        ("one\u2028two", "text", "more than one line"),
        ("tagline", "  \n", "overview is empty"),
        ("tagline", "x" * 25_001, "over 25000"),
    ],
)
def test_a_text_docker_hub_would_refuse_is_refused_here(short, full, said) -> None:
    with pytest.raises(hub.HubError, match=said):
        hub.payload(short, full)


_LINK = re.compile(r"\]\(([^)]*)\)|<([^>\s]+)>")


def relative_links(text: str) -> list[str]:
    """Return every link target that is not an absolute https URL or an anchor."""
    found = []
    for match in _LINK.finditer(text):
        target = match.group(1) if match.group(1) is not None else match.group(2)
        if not target.startswith(("https://", "#")):
            found.append(target)
    return found


def test_every_link_of_the_overview_is_absolute() -> None:
    assert relative_links(hub.overview()) == []


@pytest.mark.parametrize("text", ["[SECURITY.md](SECURITY.md)", "<docs/x.md>", "[a](http://x)"])
def test_the_link_check_fails_on_each_defect(text: str) -> None:
    assert relative_links(text) != []


def test_the_overview_says_it_is_a_mirror_and_where_the_signed_image_is() -> None:
    text = hub.overview()
    assert "registry.gitlab.com/netcanon/netcanon" in text
    assert "Docker Hub holds neither" in text
    assert "netcanon/netcanon:latest" in text


# -- The requests ---------------------------------------------------------------


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class _Hub:
    """Stands in for hub.docker.com: records each request and answers it."""

    def __init__(self, record: dict | None = None, fail: dict | None = None) -> None:
        self.requests: list[urllib.request.Request] = []
        self.record = record
        self.fail = fail or {}

    def open(self, request, timeout=None):
        self.requests.append(request)
        method = request.get_method()
        if method in self.fail:
            raise urllib.error.HTTPError(
                request.full_url, self.fail[method], "no", {}, io.BytesIO(_TOKEN.encode())
            )
        if method == "POST":
            return _Answer(json.dumps({"access_token": _ACCESS}).encode())
        if method == "PATCH":
            self.sent = json.loads(request.data.decode())
            return _Answer(json.dumps(self.sent).encode())
        record = self.record if self.record is not None else self.sent
        return _Answer(json.dumps(record).encode())


def _sync(fake: _Hub) -> list[str]:
    said: list[str] = []
    hub.sync("netcanon", _TOKEN, "tagline", "# Overview\n\ntext\n", opener=fake, say=said.append)
    return said


def test_the_token_goes_to_docker_hub_only_and_the_record_is_read_back() -> None:
    fake = _Hub()
    said = _sync(fake)
    assert [(r.get_method(), r.full_url) for r in fake.requests] == [
        ("POST", "https://hub.docker.com/v2/auth/token"),
        ("PATCH", "https://hub.docker.com/v2/repositories/netcanon/netcanon"),
        ("GET", "https://hub.docker.com/v2/namespaces/netcanon/repositories/netcanon"),
    ]
    login, update, read = fake.requests
    assert json.loads(login.data.decode()) == {"identifier": "netcanon", "secret": _TOKEN}
    assert login.get_header("Authorization") is None
    assert update.get_header("Authorization") == f"Bearer {_ACCESS}"
    assert json.loads(update.data.decode()) == {
        "description": "tagline", "full_description": "# Overview\n\ntext\n"}
    assert read.get_header("Authorization") is None
    assert len(said) == 1 and _TOKEN not in said[0] and _ACCESS not in said[0]


def test_a_record_that_does_not_hold_what_was_sent_fails_the_run() -> None:
    stale = {"description": "tagline", "full_description": "an older overview"}
    with pytest.raises(hub.HubError, match="full_description read back"):
        _sync(_Hub(record=stale))


def test_line_ends_and_trailing_blanks_are_not_a_difference() -> None:
    stored = {"description": "tagline", "full_description": "# Overview  \r\n\r\ntext"}
    _sync(_Hub(record=stored))


@pytest.mark.parametrize("method", ["POST", "PATCH", "GET"])
def test_a_refusal_names_the_step_and_the_status_and_never_the_token(method, capsys, monkeypatch) -> None:
    fake = _Hub(fail={method: 401})
    monkeypatch.setattr(hub, "_opener", lambda: fake)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "netcanon")
    monkeypatch.setenv("DOCKERHUB_DESCRIPTION_TOKEN", _TOKEN)
    assert hub.main([]) == 1
    out = capsys.readouterr()
    assert f"{method} " in out.err and "HTTP 401" in out.err
    assert _TOKEN not in out.err + out.out and _ACCESS not in out.err + out.out


def test_no_token_is_a_failure_in_words(capsys, monkeypatch) -> None:
    monkeypatch.delenv("DOCKERHUB_DESCRIPTION_TOKEN", raising=False)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "netcanon")
    assert hub.main([]) == 1
    assert "DOCKERHUB_DESCRIPTION_TOKEN" in capsys.readouterr().err


def test_a_redirect_is_refused_not_followed() -> None:
    handler = hub._RefuseRedirect()
    request = urllib.request.Request("https://hub.docker.com/v2/auth/token", method="POST")
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://elsewhere.example/") is None
    assert any(isinstance(h, hub._RefuseRedirect) for h in hub._opener().handlers)


# -- The job --------------------------------------------------------------------


def _job() -> dict:
    doc = yaml.safe_load((_ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8"))
    return doc["dockerhub-overview"]


def job_problems(job: dict) -> list[str]:
    problems = []
    rules = job.get("rules") or [{}]
    rule = rules[0].get("if", "")
    if len(rules) != 1:
        problems.append("more than one rule")
    if r"/^v[0-9]+\.[0-9]+\.[0-9]+$/" not in rule:
        problems.append("not a stable tag only")
    for token in ("$DOCKERHUB_TOKEN", "$DOCKERHUB_DESCRIPTION_TOKEN"):
        if f"&& {token}" not in rule:
            problems.append(f"runs without {token}")
    needs = [n if isinstance(n, str) else n.get("job") for n in job.get("needs", [])]
    if needs != ["image-dockerhub", "product-image"]:
        problems.append("does not wait for the copy and the decision")
    if job.get("allow_failure") is not True:
        problems.append("gates the release")
    script = "\n".join(job.get("script", []))
    if "tools/dockerhub_overview.py" not in script or "--dry-run" in script:
        problems.append("does not run the script")
    if "DOCKERHUB_TOKEN" in script.replace("DOCKERHUB_DESCRIPTION_TOKEN", ""):
        problems.append("reads the copy's token")
    if job.get("services") or "docker" in str(job.get("image", "")):
        problems.append("runs docker")
    return problems


def test_the_job_runs_at_a_stable_tag_after_the_copy_and_reports() -> None:
    assert job_problems(_job()) == []


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"rules": [{"if": "$CI_COMMIT_TAG =~ /^v[0-9]/ && $DOCKERHUB_TOKEN && $DOCKERHUB_DESCRIPTION_TOKEN"}]},
         "not a stable tag only"),
        ({"rules": [{"if": "$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+$/ && $DOCKERHUB_TOKEN"}]},
         "runs without $DOCKERHUB_DESCRIPTION_TOKEN"),
        ({"needs": [{"job": "product-image"}]}, "does not wait for the copy and the decision"),
        ({"allow_failure": False}, "gates the release"),
        ({"script": ["python -I tools/dockerhub_overview.py --dry-run"]}, "does not run the script"),
        ({"script": ["DOCKERHUB_DESCRIPTION_TOKEN=$DOCKERHUB_TOKEN python -I tools/dockerhub_overview.py"]},
         "reads the copy's token"),
        ({"services": [{"name": "$DIND_IMAGE"}]}, "runs docker"),
    ],
)
def test_the_job_check_fails_on_each_defect(change: dict, said: str) -> None:
    assert said in job_problems({**_job(), **change})
