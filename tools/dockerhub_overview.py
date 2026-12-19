"""Set the Docker Hub mirror's two descriptions from this repository.

The short description is the catalogue tagline, ``pyproject.toml``'s
``description`` (``docs/IDENTITY.md``), and the overview is
``docs/docker-hub-overview.md``.  The release leg runs this at a stable
tag, after the image has been copied to Docker Hub (``.gitlab-ci.yml``,
the ``dockerhub-overview`` job); ``--dry-run`` checks both texts against
Docker Hub's limits and sends nothing.  A unit test runs the same check
on every change, so a text that is too long fails long before a release.

The token comes from the environment (``DOCKERHUB_USERNAME`` and
``DOCKERHUB_DESCRIPTION_TOKEN``), goes to hub.docker.com and nowhere
else -- a redirect is refused rather than followed -- and is never
printed: an error names the step and the HTTP status, never a body.
After the update the public repository record is read back, with no
token, and compared with what was sent, so a run that changed nothing
cannot pass.

Docker documents the token exchange (``POST /v2/auth/token``) and the
repository record (``GET /v2/namespaces/{ns}/repositories/{repo}``).
The update route, ``PATCH /v2/repositories/{ns}/{repo}`` with
``description`` and ``full_description``, it documents nowhere; it is
the one the ``peter-evans/dockerhub-description`` action uses, and the
read-back is what says whether it still works.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OVERVIEW = ROOT / "docs" / "docker-hub-overview.md"
PYPROJECT = ROOT / "pyproject.toml"

NAMESPACE = "netcanon"
REPOSITORY = "netcanon"
HUB = "https://hub.docker.com"

# Docker Hub's limits, in bytes (the dockerhub-description action states
# both; Docker's own pages state neither).
SHORT_LIMIT = 100
OVERVIEW_LIMIT = 25_000

TIMEOUT_SECONDS = 30


class HubError(Exception):
    """A step failed.  The message never holds a token or a response body."""


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """Answer a redirect with an error instead of following it.

    urllib sends a request's headers on to wherever a redirect points,
    the Authorization header included, so a token would leave
    hub.docker.com the moment a redirect named another host.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_RefuseRedirect)


def short_description(pyproject: Path = PYPROJECT) -> str:
    """Return the catalogue tagline, the package's own description."""
    with open(pyproject, "rb") as fh:
        return tomllib.load(fh)["project"]["description"]


def overview(path: Path = OVERVIEW) -> str:
    """Return the overview's Markdown, with line feeds whatever the checkout."""
    return path.read_text(encoding="utf-8")


def payload(short: str, full: str) -> dict[str, str]:
    """Return the update's body, or raise if Docker Hub would refuse a text.

    Raises:
        HubError: naming every text that is empty, too long or (the
            short description) more than one line.
    """
    problems = []
    if not short.strip():
        problems.append("the short description is empty")
    # Every character str.splitlines ends a line at, not the line feed alone.
    if "".join(short.splitlines()) != short:
        problems.append("the short description is more than one line")
    if len(short.encode("utf-8")) > SHORT_LIMIT:
        problems.append(
            f"the short description is {len(short.encode('utf-8'))} bytes, over {SHORT_LIMIT}"
        )
    if not full.strip():
        problems.append("the overview is empty")
    if len(full.encode("utf-8")) > OVERVIEW_LIMIT:
        problems.append(
            f"the overview is {len(full.encode('utf-8'))} bytes, over {OVERVIEW_LIMIT}"
        )
    if problems:
        raise HubError("; ".join(problems))
    return {"description": short, "full_description": full}


def _call(
    opener: Any,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    bearer: str | None = None,
) -> dict[str, Any]:
    """Make one request to Docker Hub and return its JSON answer."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(f"{HUB}{path}", data=data, method=method)
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", "netcanon-release")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if bearer:
        request.add_header("Authorization", f"Bearer {bearer}")
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            text = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise HubError(f"{method} {path} answered HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc.__class__.__name__)
        raise HubError(f"{method} {path} did not complete: {reason}") from None
    if not text.strip():
        return {}
    try:
        answer = json.loads(text)
    except ValueError:
        raise HubError(f"{method} {path} answered with something other than JSON") from None
    if not isinstance(answer, dict):
        raise HubError(f"{method} {path} answered with something other than a JSON object")
    return answer


def _same_text(a: Any, b: str) -> bool:
    """Compare two texts as a page shows them: line ends and trailing blanks aside.

    UNVERIFIED: that Docker Hub stores the overview as it was sent; this
    much it may change without changing what the page says.
    """
    if not isinstance(a, str):
        return False

    def norm(text: str) -> str:
        return "\n".join(line.rstrip() for line in text.strip().splitlines())

    return norm(a) == norm(b)


def sync(
    username: str,
    token: str,
    short: str,
    full: str,
    *,
    opener: Any = None,
    say: Callable[[str], None] = print,
) -> None:
    """Set both descriptions, then read the record back and compare.

    Raises:
        HubError: at the first step that fails, or when the record read
            back does not hold what was sent.
    """
    body = payload(short, full)
    opener = opener if opener is not None else _opener()
    answer = _call(opener, "POST", "/v2/auth/token", {"identifier": username, "secret": token})
    access = answer.get("access_token")
    if not isinstance(access, str) or not access:
        raise HubError("POST /v2/auth/token gave no access token")
    _call(opener, "PATCH", f"/v2/repositories/{NAMESPACE}/{REPOSITORY}", body, bearer=access)
    record = _call(opener, "GET", f"/v2/namespaces/{NAMESPACE}/repositories/{REPOSITORY}")
    for field, sent in body.items():
        if not _same_text(record.get(field), sent):
            raise HubError(f"the {field} read back from Docker Hub is not the one sent")
    say(
        f"Docker Hub {NAMESPACE}/{REPOSITORY}: description ({len(short.encode('utf-8'))} bytes) "
        f"and overview ({len(full.encode('utf-8'))} bytes) set and read back"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="check both texts against Docker Hub's limits and send nothing",
    )
    args = parser.parse_args(argv)
    try:
        short, full = short_description(), overview()
        payload(short, full)
        if args.dry_run:
            print(
                f"dry run: description {len(short.encode('utf-8'))} of {SHORT_LIMIT} bytes, "
                f"overview {len(full.encode('utf-8'))} of {OVERVIEW_LIMIT} bytes; nothing sent"
            )
            return 0
        username = os.environ.get("DOCKERHUB_USERNAME", "")
        token = os.environ.get("DOCKERHUB_DESCRIPTION_TOKEN", "")
        if not username or not token:
            raise HubError("DOCKERHUB_USERNAME and DOCKERHUB_DESCRIPTION_TOKEN must both be set")
        sync(username, token, short, full)
    except HubError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
