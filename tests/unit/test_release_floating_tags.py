"""A release on an older line leaves ``latest`` where it is.

The release leg gave every stable tag the minor tag and ``latest``, so a
fix released on 0.8 after 0.9.0 would have taken ``latest`` back to 0.8,
and the Docker Hub copy and page with it.  ``product-image`` now decides
once, from the project's own list of tags, compared as numbers; the copy
takes the tags it decided and the page is set only where ``latest`` moved.

A release tag's pipeline cannot run here, but its shell can: each test
takes the text of a job's script out of ``.gitlab-ci.yml`` and runs it with
``git``, ``docker``, ``jq`` and ``python`` standing in as shell functions.
Each check is handed a text with the defect it is for and has to fail.
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

pytestmark = pytest.mark.unit

_PIPELINE = Path(__file__).resolve().parents[2] / ".gitlab-ci.yml"
_REGISTRY = "registry.example/netcanon/netcanon"
_DIGEST = "sha256:" + "a" * 64
_NEWER_DIGEST = "sha256:" + "b" * 64


def _pipeline() -> dict:
    return yaml.safe_load(_PIPELINE.read_text(encoding="utf-8"))


def _shell() -> str:
    found = shutil.which("sh")
    if found is None and os.name == "nt":
        git = Path(r"C:\Program Files\Git\bin\sh.exe")
        found = str(git) if git.exists() else None
    assert found, "no sh to run the pipeline's shell with"
    return found


def _run(script: str, where: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_shell(), "-c", script], cwd=where, env={**os.environ, **env},
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )


# -- Which tags a release moves ---------------------------------------------------

#: ``git ls-remote`` alone, answering from the environment.
_GIT = """
git() {
  [ "$1" = ls-remote ] || { echo "git $1 is not asked here" >&2; exit 97; }
  [ -z "$REMOTE_FAILS" ] || return 128
  printf '%s' "$REMOTE_TAGS"
}
"""


def _deciding_entry(doc: dict) -> str:
    (entry,) = [item for item in doc["product-image"]["script"] if "image-tags.txt" in item and ">" in item
                and "docker buildx build" not in item]
    return entry


class _Moves(NamedTuple):
    stopped: bool
    floating: set[str]
    latest: str | None
    said: str


def _decide(
    where: Path, tag: str, tags: list[str], *, fails: bool = False, entry: str | None = None,
) -> _Moves:
    """Run the entry that decides, for *tag* in a project that has *tags*."""
    for name in ("image-tags.txt", "floating.env"):
        (where / name).unlink(missing_ok=True)
    done = _run(
        _GIT + (entry or _deciding_entry(_pipeline())) + "\necho went on\n", where,
        CI_COMMIT_TAG=tag, CI_REGISTRY_IMAGE=_REGISTRY, REMOTE_FAILS="yes" if fails else "",
        REMOTE_TAGS="".join(f"{number:040x}\trefs/tags/{name}\n" for number, name in enumerate(tags)),
    )
    said = done.stdout + done.stderr
    if done.returncode or "went on" not in done.stdout:
        assert not (where / "image-tags.txt").exists(), said
        return _Moves(True, set(), None, said)
    refs = [word for word in (where / "image-tags.txt").read_text(encoding="utf-8").split() if word != "-t"]
    names = {ref.removeprefix(f"{_REGISTRY}:") for ref in refs}
    assert refs[0] == f"{_REGISTRY}:{tag[1:]}"
    latest = (where / "floating.env").read_text(encoding="utf-8").strip().removeprefix("MOVES_LATEST=")
    return _Moves(False, names - {tag[1:]}, latest, said)


_TAGS = ["v0.7.7", "v0.8.0-rc1", "v0.8.0", "v0.8.1", "demo-v0.1.12"]

#: A tag, the project's tags when it is built, and the floating tags it
#: moves, typed by hand.
_DECISIONS = {
    "the newest release": ("v0.8.1", _TAGS, {"0.8", "latest"}),
    "the first release of a line": ("v0.9.0", [*_TAGS, "v0.9.0"], {"0.9", "latest"}),
    "the first release there is": ("v0.1.0", ["v0.1.0"], {"0.1", "latest"}),
    "an older line's newest": ("v0.8.2", [*_TAGS, "v0.9.0", "v0.8.2"], {"0.8"}),
    "an older patch": ("v0.8.0", _TAGS, set()),
    "an older patch of an older line": ("v0.8.0", [*_TAGS, "v0.9.0"], set()),
    "0.10 after 0.9": ("v0.10.0", ["v0.9.0", "v0.10.0"], {"0.10", "latest"}),
    "0.9 after 0.10": ("v0.9.1", ["v0.10.0", "v0.9.0", "v0.9.1"], {"0.9"}),
    "patch 10 after patch 9": ("v0.8.10", ["v0.8.9", "v0.8.10"], {"0.8", "latest"}),
    "patch 9 after patch 10": ("v0.8.9", ["v0.8.10", "v0.8.9"], set()),
    "0.1 beside 0.10": ("v0.1.5", ["v0.1.5", "v0.10.0"], {"0.1"}),
    "1.0.0 after 0.10": ("v1.0.0", ["v0.10.9", "v1.0.0"], {"1.0", "latest"}),
    "a pre-release": ("v0.9.0-rc1", [*_TAGS, "v0.9.0-rc1"], set()),
    "a pre-release above it does not count": ("v0.8.1", [*_TAGS, "v0.9.0-rc3"], {"0.8", "latest"}),
    "a demo tag above it does not count": ("v0.8.1", [*_TAGS, "demo-v9.9.9"], {"0.8", "latest"}),
    "a name that is no release does not count": (
        "v0.8.1", [*_TAGS, "v9", "v9.9", "v9.9.9.9", "xv9.9.9", "release/v9.9.9"], {"0.8", "latest"}),
}


@pytest.mark.parametrize("case", _DECISIONS)
def test_a_release_moves_the_tags_it_is_the_highest_of(case: str, tmp_path: Path) -> None:
    tag, tags, wanted = _DECISIONS[case]
    for order in (tags, tags[::-1]):
        moves = _decide(tmp_path, tag, order)
        assert not moves.stopped, moves.said
        assert moves.floating == wanted
        assert moves.latest == ("yes" if "latest" in wanted else "no")


#: What stops the job before anything is pushed: the tags, and whether the
#: question itself fails.
_STOPS = {
    "the list cannot be read": (_TAGS, True),
    "the list is empty": ([], False),
    "the tag is not in it": (["v0.7.7", "v0.8.0"], False),
    "a longer name is not the tag": (["v0.8.0", "v0.8.10", "v0.8.1-rc1", "demo-v0.8.1"], False),
}


@pytest.mark.parametrize("tag", ["v0.8.1", "v0.8.1-rc2"])
@pytest.mark.parametrize("case", _STOPS)
def test_with_no_answer_nothing_is_pushed(case: str, tag: str, tmp_path: Path) -> None:
    tags, fails = _STOPS[case]
    assert _decide(tmp_path, tag, tags, fails=fails).stopped


@pytest.mark.parametrize(
    ("tag", "said"),
    [
        ("v0.8.2", ["latest stays where it is: v0.9.0 is the highest release tag, published or not"]),
        ("v0.8.0", ["0.8 stays where it is: v0.8.2 is the highest 0.8 tag, published or not",
                    "latest stays where it is: v0.9.0 is the highest release tag, published or not"]),
        ("v0.9.0", []),
        ("v0.9.1-rc1", ["v0.9.1-rc1 is a pre-release: it moves no floating tag"]),
    ],
)
def test_the_log_names_the_tag_a_floating_tag_stays_for(tag: str, said: list[str], tmp_path: Path) -> None:
    """The highest tag may be one that was never published: a floating tag
    stays then too, so the log names the tag it stays for."""
    moves = _decide(tmp_path, tag, ["v0.8.0", "v0.8.2", "v0.9.0", "v0.9.1-rc1"])
    assert [line for line in moves.said.splitlines() if "stays" in line or "pre-release" in line] == said


def _wrong(tag_and_tags: tuple[str, list[str], set[str]], where: Path, entry: str) -> bool:
    tag, tags, wanted = tag_and_tags
    moves = _decide(where, tag, tags, entry=entry)
    return moves.stopped or moves.floating != wanted or (moves.latest == "yes") != ("latest" in wanted)


#: What the entry said before it asked for the tags.
_AS_IT_WAS = """
set -eu
version="${CI_COMMIT_TAG#v}"
tags="-t ${CI_REGISTRY_IMAGE}:${version}"
case "$version" in
  *-*) ;;
  *) minor="$(echo "$version" | cut -d. -f1-2)"
     tags="$tags -t ${CI_REGISTRY_IMAGE}:${minor} -t ${CI_REGISTRY_IMAGE}:latest" ;;
esac
echo "$tags" > image-tags.txt
echo "MOVES_LATEST=yes" > floating.env
"""

#: A change to the entry, and the decisions it gets wrong.
_DEFECTS = {
    "compared as text": (
        ("n[2] + 0 > b", 'n[2] "" > b ""'), {"0.10 after 0.9", "0.9 after 0.10"}),
    "the patch compared as text": (
        ("n[3] + 0 > c", 'n[3] "" > c ""'), {"patch 10 after patch 9", "patch 9 after patch 10"}),
    "the patch is not compared": (
        ("n[3] + 0 > c", "0"), {"patch 10 after patch 9"}),
    "a pre-release counts": (
        ("[0-9]+$/ ||", "[0-9]+/ ||"), {"a pre-release above it does not count"}),
    "0.10 is taken for 0.1": (
        ('highest "v${minor}."', 'highest "v${minor}"'), {"0.1 beside 0.10"}),
}


def test_the_decisions_fail_on_what_it_did_before(tmp_path: Path) -> None:
    wrong = {case for case, row in _DECISIONS.items() if _wrong(row, tmp_path, _AS_IT_WAS)}
    assert {"an older line's newest", "an older patch", "an older patch of an older line"} <= wrong


@pytest.mark.parametrize("defect", _DEFECTS)
def test_the_decisions_fail_on_each_defect(defect: str, tmp_path: Path) -> None:
    (old, new), wanted = _DEFECTS[defect]
    entry = _deciding_entry(_pipeline())
    assert entry.count(old) == 1
    wrong = {case for case, row in _DECISIONS.items() if _wrong(row, tmp_path, entry.replace(old, new))}
    assert wanted <= wrong


@pytest.mark.parametrize(
    ("old", "new", "case"),
    [
        ('refs origin)"', 'refs origin || true)"', None),
        ("END { exit !found }", "END { exit 0 }", "the tag is not in it"),
        ("$2 == tag {", "index($2, tag) {", "a longer name is not the tag"),
    ],
)
def test_the_stops_fail_on_each_defect(old: str, new: str, case: str | None, tmp_path: Path) -> None:
    entry = _deciding_entry(_pipeline())
    assert entry.count(old) == 1
    changed = entry.replace(old, new)
    if case is None:
        # Two things stop a job whose question failed: the call itself, and
        # the empty list it leaves.  With both gone it goes on.
        assert _decide(tmp_path, "v0.8.1", _TAGS, fails=True, entry=changed).stopped
        changed = changed.replace("END { exit !found }", "END { exit 0 }")
        assert not _decide(tmp_path, "v0.8.1-rc1", _TAGS, fails=True, entry=changed).stopped
        return
    tags, fails = _STOPS[case]
    assert not _decide(tmp_path, "v0.8.1-rc1" if case != "a longer name is not the tag" else "v0.8.1",
                       tags, fails=fails, entry=changed).stopped


# -- The Docker Hub copy follows ----------------------------------------------------

#: ``docker`` and ``jq``: what a tag holds comes from the environment (one
#: ``<ref> <digest>`` a line), and each copy goes on ``copied.txt``.
_DOCKER = """
docker() {
  shift 2
  case "$1" in
    inspect)
      grep -F "$2 " copied.txt registry.txt | tail -1 | sed 's/.* \\(sha256:[0-9a-f]*\\)$/{"digest":"\\1"}/' ;;
    create) echo "$3 ${4##*@}" >> copied.txt ;;
  esac
}
jq() { sed -n 's/.*"digest":"\\(sha256:[0-9a-f]*\\)".*/\\1/p'; }
"""


def _copied(where: Path, registry: dict[str, str], script: str | None = None) -> tuple[int, dict[str, str], str]:
    """Run the copy for 0.8.1, which was decided to move `0.8` and `latest`,
    where the signed registry's tags are *registry* by now."""
    (where / "copied.txt").write_text("", encoding="utf-8")
    (where / "registry.txt").write_text(
        "".join(f"{_REGISTRY}:{tag} {digest}\n" for tag, digest in registry.items()), encoding="utf-8")
    (where / "image-tags.txt").write_text(
        "".join(f"-t {_REGISTRY}:{tag} " for tag in ("0.8.1", "0.8", "latest")), encoding="utf-8")
    job = _pipeline()["image-dockerhub"]
    done = _run(
        _DOCKER + (script or "\n".join(job["script"])), where, CI_COMMIT_TAG="v0.8.1",
        CI_REGISTRY_IMAGE=_REGISTRY, IMAGE_DIGEST=_DIGEST, DOCKERHUB_IMAGE="hub.example/netcanon",
    )
    lines = (where / "copied.txt").read_text(encoding="utf-8").splitlines()
    copied = dict(line.removeprefix("hub.example/netcanon:").split() for line in lines)
    return done.returncode, copied, done.stdout + done.stderr


def test_the_copy_takes_the_tags_that_were_decided(tmp_path: Path) -> None:
    code, copied, said = _copied(tmp_path, dict.fromkeys(("0.8.1", "0.8", "latest"), _DIGEST))
    assert (code, copied) == (0, dict.fromkeys(("0.8.1", "0.8", "latest"), _DIGEST)), said


@pytest.mark.parametrize("moved", [{"latest"}, {"0.8", "latest"}])
def test_the_copy_takes_no_tag_back_from_a_newer_release(moved: set[str], tmp_path: Path) -> None:
    registry = {tag: _NEWER_DIGEST if tag in moved else _DIGEST for tag in ("0.8.1", "0.8", "latest")}
    code, copied, said = _copied(tmp_path, registry)
    assert code == 0, said
    assert copied == dict.fromkeys({"0.8.1", "0.8", "latest"} - moved, _DIGEST)
    assert said.count("is not copied") == len(moved)


def test_the_copy_stops_where_the_registry_does_not_answer(tmp_path: Path) -> None:
    code, copied, _said = _copied(tmp_path, {"0.8.1": _DIGEST})
    assert code != 0
    assert set(copied) == {"0.8.1"}


def test_the_copy_check_fails_on_what_it_did_before(tmp_path: Path) -> None:
    script = "\n".join(_pipeline()["image-dockerhub"]["script"])
    before = re.sub(r'  if \[ "\$tag" != "\$\{CI_COMMIT_TAG#v\}" \]; then\n.*?\n  fi\n', "", script, flags=re.S)
    assert before != script
    registry = {"0.8.1": _DIGEST, "0.8": _DIGEST, "latest": _NEWER_DIGEST}
    code, copied, said = _copied(tmp_path, registry, before)
    assert code == 0, said
    assert copied["latest"] == _DIGEST


# -- The page follows too -------------------------------------------------------------


@pytest.mark.parametrize(
    ("moves", "code", "ran"), [("yes", 0, True), ("no", 0, False), ("", 1, False), ("maybe", 1, False)],
)
def test_the_page_is_set_only_where_latest_moved(moves: str, code: int, ran: bool, tmp_path: Path) -> None:
    script = "\n".join(_pipeline()["dockerhub-overview"]["script"])
    done = _run('python() { echo "ran $*"; }\n' + script, tmp_path, CI_COMMIT_TAG="v0.8.2", MOVES_LATEST=moves)
    assert done.returncode == code, done.stdout + done.stderr
    assert ("ran -I tools/dockerhub_overview.py" in done.stdout) is ran


# -- One place decides ------------------------------------------------------------------


def _scripts(doc: dict) -> dict[str, list[str]]:
    return {
        name: [str(item) for item in job["script"]]
        for name, job in doc.items() if isinstance(job, dict) and isinstance(job.get("script"), list)
    }


def one_place_problems(doc: dict) -> list[str]:
    """What lets a floating tag be decided twice, late, or by two pipelines at once."""
    problems = []
    scripts = _scripts(doc)
    for word in (":latest", "MOVES_LATEST="):
        deciding = [name for name, items in scripts.items() if any(word in item for item in items)]
        if deciding != ["product-image"]:
            problems.append(f"{word} is written by {', '.join(deciding) or 'no job'}")
    items = scripts["product-image"]
    asks = [n for n, item in enumerate(items) if "git ls-remote --tags" in item]
    pushes = [n for n, item in enumerate(items) if "--push" in item]
    if len(asks) != 1 or not pushes or asks[0] >= min(pushes):
        problems.append("the tags are not asked for before the push")
    if not any("floating.env >> image.env" in item for item in items):
        problems.append("the decision is not handed on")
    groups = {doc[name].get("resource_group") for name in ("product-image", "image-dockerhub")}
    if len(groups) != 1 or None in groups:
        problems.append("two pipelines can move a tag at once")
    for name in ("image-dockerhub", "dockerhub-overview"):
        if {"job": "product-image", "artifacts": True} not in doc[name].get("needs", []):
            problems.append(f"{name} is not given the decision")
    return problems


def test_one_place_decides() -> None:
    assert one_place_problems(_pipeline()) == []


def test_the_one_place_check_fails_on_each_defect() -> None:
    def changed(change) -> list[str]:
        doc = copy.deepcopy(_pipeline())
        change(doc)
        return one_place_problems(doc)

    def drop(job: str, key: str):
        return lambda doc: doc[job].pop(key)

    assert changed(lambda doc: doc["image-dockerhub"]["script"].append("docker tag a b:latest")) == [
        ":latest is written by product-image, image-dockerhub"]
    assert changed(lambda doc: doc["gate"]["script"].append("echo MOVES_LATEST=yes")) == [
        "MOVES_LATEST= is written by gate, product-image"]
    assert changed(lambda doc: doc["product-image"]["script"].reverse()) == [
        "the tags are not asked for before the push"]
    assert changed(lambda doc: doc["product-image"]["script"].remove(_deciding_entry(doc))) == [
        ":latest is written by no job", "MOVES_LATEST= is written by no job",
        "the tags are not asked for before the push"]
    for job in ("product-image", "image-dockerhub"):
        assert changed(drop(job, "resource_group")) == ["two pipelines can move a tag at once"]
    assert changed(drop("image-dockerhub", "needs")) == ["image-dockerhub is not given the decision"]
    assert changed(drop("dockerhub-overview", "needs")) == ["dockerhub-overview is not given the decision"]
