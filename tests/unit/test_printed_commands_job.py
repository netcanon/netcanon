"""What the landing page prints is asked of the image a release publishes.

``site/index.html`` prints commands to paste, and the release leg's
``printed-commands`` job runs them against the image the tag has just
published.  A release tag's pipeline cannot run here, but its shell can:
each test takes the job's script out of ``.gitlab-ci.yml`` and runs it with
``docker``, ``wget`` and ``sleep`` standing in as shell functions, the
demo's own printouts for what the image prints.

Held here: the job's commands are the page's, word for word but for the
image's name; the page prints no other command that runs the image; and
each entry of the job fails on the defect it is for.
"""

from __future__ import annotations

import html
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from netcanon.tools.demo import main as demo_main

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("landing_panes", _ROOT / "tools" / "landing_panes.py")
landing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(landing)

_JOB = "printed-commands"
_REGISTRY = "registry.example/netcanon/netcanon"
_DIGEST = "sha256:" + "a" * 64
_IMAGE = f"{_REGISTRY}@{_DIGEST}"
#: The image as the page names it.
_PRINTED_IMAGE = "registry.gitlab.com/netcanon/netcanon:latest"
_PAIRS = ("cisco__junos", "aruba__arista")


def _job() -> dict:
    return yaml.safe_load((_ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8"))[_JOB]


def _shell() -> str:
    found = shutil.which("sh")
    if found is None and os.name == "nt":
        git = Path(r"C:\Program Files\Git\bin\sh.exe")
        found = str(git) if git.exists() else None
    assert found, "no sh to run the pipeline's shell with"
    return found


#: Each call of ``docker`` is written down, its words quoted for a shell.
#: ``ANSWERS_AFTER`` is how many times ``wget`` is refused before it is
#: answered; ``IMAGE_FAILS`` ends every ``docker run`` as a failed one.
#: ``python3`` ends its lines as the job's does, on Windows too.
_STANDINS = """
docker() {
  { for word in "$@"; do printf '%s\\n' "$word"; done; echo; } >> calls.txt
  case "$1" in
    run) ;;
    logs) echo "the server's log"; return 0 ;;
    rm|logout) return 0 ;;
    login) cat > /dev/null; return 0 ;;
    pull) [ -z "$IMAGE_FAILS" ]; return ;;
    *) echo "docker $1 is not asked here" >&2; return 97 ;;
  esac
  [ -z "$IMAGE_FAILS" ] || return 1
  case "$*" in
    *" demo --pair "*) for pair in "$@"; do :; done; cat "answers/$pair.txt" ;;
    *" -d "*) echo 0123456789ab ;;
    *" sh "*) cat > given.txt; cat answers/sanitize.txt ;;
    *) return 97 ;;
  esac
}
wget() {
  asked=$(( $(cat asked.txt 2>/dev/null || echo 0) + 1 ))
  echo "$asked" > asked.txt
  [ "$asked" -gt "$ANSWERS_AFTER" ]
}
sleep() { :; }
apk() { :; }
python3() {
  code=0
  "$PYTHON_HERE" "$@" > python.txt || code=$?
  tr -d '\\r' < python.txt
  return "$code"
}
"""


@pytest.fixture
def where(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    """A checkout's page and tool, and what the image answers with: the
    demo's printouts and the sanitiser's, from the source tree."""
    from netcanon.cli import main as cli_main

    for part in ("tools/landing_panes.py", "site/index.html"):
        (tmp_path / part).parent.mkdir(exist_ok=True)
        shutil.copyfile(_ROOT / part, tmp_path / part)
    answers = tmp_path / "answers"
    answers.mkdir()
    capsys.readouterr()
    for pair in _PAIRS:
        assert demo_main(["--pair", pair]) == 0
        (answers / f"{pair}.txt").write_text(capsys.readouterr().out, encoding="utf-8", newline="\n")
    config = tmp_path / "my-config.txt"
    config.write_text("hostname edge-1\nsnmp-server community made-up-word RO\n", encoding="utf-8")
    assert cli_main(["sanitize", "-i", str(config), "--source-vendor", "cisco_iosxe_cli", "--dry-run"]) == 0
    (answers / "sanitize.txt").write_text(capsys.readouterr().out, encoding="utf-8", newline="\n")
    return tmp_path


def _run(entry: str, where: Path, *, answers_after: int = 0, image_fails: bool = False) -> tuple[int, str]:
    done = subprocess.run(
        [_shell(), "-c", _STANDINS + entry], cwd=where,
        env={
            **os.environ, "CI_REGISTRY_IMAGE": _REGISTRY, "IMAGE_DIGEST": _DIGEST,
            "CI_REGISTRY": "registry.example", "CI_REGISTRY_USER": "job", "CI_REGISTRY_PASSWORD": "not-a-token",
            "PYTHON_HERE": Path(sys.executable).as_posix(), "ANSWERS_AFTER": str(answers_after),
            "IMAGE_FAILS": "yes" if image_fails else "",
        },
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )
    return done.returncode, done.stdout + done.stderr


def _calls(where: Path) -> list[list[str]]:
    """The words of each ``docker`` call, in order."""
    return [call.split("\n") for call in (where / "calls.txt").read_text(encoding="utf-8").strip("\n").split("\n\n")]


def _entries() -> tuple[str, str, str]:
    panes, server, sanitiser = _job()["script"]
    return panes, server, sanitiser


def _printed_commands(page: str) -> list[list[str]]:
    """The words of each command block of *page* that runs netcanon."""
    found = []
    for block in re.findall(r"<pre><code>(.*?)</code></pre>", page, re.S):
        text = html.unescape(re.sub(r"<[^>]+>", "", block)).replace("\\\n", " ")
        if text.startswith(("docker run ", "netcanon ")):
            found.append(shlex.split(text))
    return found


def test_each_entry_passes_on_the_image_this_tree_makes(where: Path) -> None:
    for entry in _entries():
        code, said = _run(entry, where)
        assert code == 0, said
    assert [call[0] for call in _calls(where)] == ["run", "run", "run", "rm", "run"]
    assert (where / "given.txt").read_text(encoding="utf-8") == (
        where / "my-config.txt").read_text(encoding="utf-8")


def test_the_job_asks_what_the_page_prints_and_the_page_prints_no_more(where: Path) -> None:
    for entry in _entries():
        assert _run(entry, where)[0] == 0
    asked = [["docker", *call] for call in _calls(where) if call[0] == "run"]
    printed = _printed_commands((_ROOT / "site" / "index.html").read_text(encoding="utf-8"))

    def as_asked(words: list[str]) -> list[str]:
        words = [_IMAGE if word == _PRINTED_IMAGE else word for word in words]
        if "-p" in words:
            return ["docker", "run", "-d", *words[words.index("-p"):]]
        return words

    runs = [as_asked(words) for words in printed if words[0] == "docker"]
    # The sanitiser's command is the one the page prints for an install: the
    # job gives it to the shell of the container, after the file.
    (sanitiser,) = [words for words in printed if words[0] == "netcanon"]
    assert asked[:-1] == runs
    assert asked[-1][-2] == "-c" and _IMAGE in asked[-1]
    assert shlex.split(asked[-1][-1].partition("&&")[2]) == sanitiser


#: What the image prints, changed: the pair, the text taken, the text put.
_OTHER_PRINTOUTS = {
    "an output line gone": ("cisco__junos", "set system host-name access-sw-01\n", ""),
    "an input line changed": ("aruba__arista", 'hostname "', 'hostname "x'),
    "a refused section gone": ("cisco__junos", "  - ip nat inside", "  - ip nat outside"),
}


@pytest.mark.parametrize("case", sorted(_OTHER_PRINTOUTS))
def test_an_image_that_prints_otherwise_fails_the_job(case: str, where: Path) -> None:
    pair, taken, put = _OTHER_PRINTOUTS[case]
    answer = where / "answers" / f"{pair}.txt"
    text = answer.read_text(encoding="utf-8")
    assert taken in text
    answer.write_text(text.replace(taken, put, 1), encoding="utf-8", newline="\n")
    code, said = _run(_entries()[0], where)
    assert code != 0
    assert f"ERROR: {pair}: " in said


@pytest.mark.parametrize("entry", [0, 1, 2])
def test_an_image_that_does_not_run_fails_each_entry(entry: int, where: Path) -> None:
    assert _run(_entries()[entry], where, image_fails=True)[0] != 0


def test_a_server_that_does_not_answer_fails_the_job_and_shows_its_log(where: Path) -> None:
    code, said = _run(_entries()[1], where, answers_after=10_000)
    assert code != 0
    assert "the server did not answer" in said and "the server's log" in said
    assert int((where / "asked.txt").read_text(encoding="utf-8")) == 30


def test_a_server_that_answers_late_passes(where: Path) -> None:
    assert _run(_entries()[1], where, answers_after=29)[0] == 0


def test_a_sanitiser_that_shows_no_substitution_fails_the_job(where: Path) -> None:
    (where / "answers" / "sanitize.txt").write_text("=== Substitution audit (0 entries) ===\n", encoding="utf-8")
    code, said = _run(_entries()[2], where)
    assert code != 0
    assert "did not show what it changed" in said


def test_the_login_is_gone_before_the_image_runs(where: Path) -> None:
    (before,) = _job()["before_script"]
    code, said = _run(before, where)
    assert code == 0, said
    assert [call[0] for call in _calls(where)] == ["login", "pull", "logout"]
    assert _calls(where)[1][-1] == _IMAGE
    assert _run(before, where, image_fails=True)[0] != 0


def given_to_a_container(calls: list[list[str]]) -> list[str]:
    """What each ``docker run`` hands its container beside its command:
    a variable that is not the page's, a mount, a socket, a privilege."""
    found = []
    for call in calls:
        options = call[: next(n for n, word in enumerate(call) if word.startswith(_REGISTRY))]
        for option, value in zip(options, [*options[1:], ""], strict=True):
            if option in ("-e", "--env") and value == "NETCANON_ALLOW_INSECURE_BIND=1":
                continue
            if option.partition("=")[0] in (
                "-e", "--env", "--env-file", "-v", "--volume", "--mount", "--volumes-from",
                "--privileged", "--network", "--cap-add", "--device",
            ):
                found.append(f"{option} {value}".strip())
    return found


def test_no_container_is_handed_anything_of_the_job(where: Path) -> None:
    for entry in _entries():
        assert _run(entry, where)[0] == 0
    runs = [call for call in _calls(where) if call[0] == "run"]
    assert len(runs) == 4
    assert given_to_a_container(runs) == []


def test_the_check_sees_what_a_container_is_handed() -> None:
    def handed(*options: str) -> list[str]:
        return given_to_a_container([["run", *options, _IMAGE, "-v", "after the image"]])

    assert handed("-e", "NETCANON_ALLOW_INSECURE_BIND=1") == []
    assert handed("-e", "CI_JOB_TOKEN") == ["-e CI_JOB_TOKEN"]
    assert handed("--env-file", "x") == ["--env-file x"]
    assert handed("-v", "/var/run/docker.sock:/s") == ["-v /var/run/docker.sock:/s"]
    assert handed("--privileged") == ["--privileged"]


#: The variables that let a job publish or sign, by a part of the name.
_PUBLISHES = ("TOKEN", "SIGSTORE", "PASSWORD", "SECRET")


def job_problems(job: dict) -> list[str]:
    problems = []
    script = "\n".join(job["script"])
    if any(word in script for word in _PUBLISHES) or "docker login" in script:
        problems.append("holds a login or a token where the image runs")
    if "id_tokens" in job:
        problems.append("can sign")
    if job.get("allow_failure") is not True:
        problems.append("gates the release")
    if job.get("needs") != [{"job": "product-image", "artifacts": True}]:
        problems.append("does not wait for the image and its digest")
    if job.get("extends") != [".docker", ".product"]:
        problems.append("does not run at a product tag with docker")
    text = "\n".join([*job["before_script"], *job["script"]])
    if "--push" in text or "docker push" in text or "cosign" in text:
        problems.append("publishes or signs")
    if ":latest" in text or "@${IMAGE_DIGEST}" not in text:
        problems.append("does not name the image by its digest")
    return problems


def test_the_job_asks_the_published_digest_and_reports() -> None:
    assert job_problems(_job()) == []


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"allow_failure": False}, "gates the release"),
        ({"id_tokens": {"SIGSTORE_ID_TOKEN": {"aud": "sigstore"}}}, "can sign"),
        ({"script": ["docker login -u x", "docker run @${IMAGE_DIGEST}"]},
         "holds a login or a token where the image runs"),
        ({"script": ["docker run -e DOCKERHUB_TOKEN x@${IMAGE_DIGEST}"]},
         "holds a login or a token where the image runs"),
        ({"needs": []}, "does not wait for the image and its digest"),
        ({"extends": [".docker", ".demo"]}, "does not run at a product tag with docker"),
        ({"script": ["docker push x", "docker run @${IMAGE_DIGEST}"]}, "publishes or signs"),
        ({"script": ["docker run netcanon/netcanon:latest"]}, "does not name the image by its digest"),
    ],
)
def test_the_job_check_fails_on_each_defect(change: dict, said: str) -> None:
    assert job_problems({**_job(), **change}) == [said]


# -- The tool's own answers -------------------------------------------------------


def test_the_tool_names_the_pages_pairs(capsys: pytest.CaptureFixture[str]) -> None:
    assert landing.main(["pairs"]) == 0
    assert capsys.readouterr().out.split() == list(_PAIRS)


def test_a_page_the_tool_cannot_read_a_pair_from_fails_both_ways(
    where: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    page = (_ROOT / "site" / "index.html").read_text(encoding="utf-8")
    broken = where / "site" / "broken.html"
    monkeypatch.setattr(landing, "PAGE", broken)
    for text, said in (
        (page.replace('<div class="pane pane-', '<div class="pain pane-'), "the page has no pane"),
        (page.replace("demo --pair cisco__junos", "demo --pair ../cisco__junos"), "which is no one pair"),
    ):
        assert text != page
        broken.write_text(text, encoding="utf-8")
        assert landing.main(["pairs"]) == 1
        capsys.readouterr()
        assert landing.main(["check", str(where / "answers")]) == 1
        assert said in capsys.readouterr().err


def test_a_printout_that_is_not_there_fails_the_check(where: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (where / "answers" / "aruba__arista.txt").unlink()
    assert landing.main(["check", str(where / "answers")]) == 1
    assert "aruba__arista: there is no printout" in capsys.readouterr().err
