"""The PII guard must catch a leak without itself being one.

The guard that ``.github/workflows/pii-guard.yml`` and
``scripts/git-hooks/pre-push`` used to run spelled the maintainer's personal
email local part as a character-class regex, so that it would not match its own
text.  That kept the grep quiet and published the identifier to every reader of
the file.  The scanner that replaced it (``.github/scripts/pii_guard.py``)
matches personal identifiers by sha256 digest instead, listed in
``.github/pii-guard.hashes``.

Two properties keep that true, and this module holds both:

1. **The scanner is not vacuous.**  ``--self-test`` proves each layer (shape,
   digest, character-class spelling, private token) fires on a synthetic canary
   and that clean text passes.  A guard that silently matches nothing would
   pass every PR while protecting nothing.

2. **A binary file is read, not skipped.**  The tree scan once passed over any
   file with a NUL byte near its start, and over any file larger than its
   limit, saying only how many.  It reads such a file's printable runs (ASCII
   and UTF-16) and opens the containers it knows, and a file it cannot read
   fails.  ``--self-test`` holds each form; the tests below hold the tree
   scan that walks the files.

3. **The hashes file holds digests only.**  Every entry must be a 64-hex
   sha256, so a plaintext identifier can never be "listed" by pasting it in,
   and the canary's digest must stay listed so (1) and (2) can run.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_GUARD = _ROOT / ".github" / "scripts" / "pii_guard.py"
_HASHES = _ROOT / ".github" / "pii-guard.hashes"


def test_self_test_proves_every_layer_fires() -> None:
    """``pii_guard.py --self-test`` exits 0: each layer fires on its canary and clean text passes.

    Guards against a scanner edit that breaks a layer (a regex typo, a lost
    squash pass) and so passes every tree without checking it.
    """
    result = subprocess.run(
        [sys.executable, "-I", str(_GUARD), "--self-test"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_hashes_file_lists_digests_only_and_keeps_the_canary() -> None:
    """Every entry in ``.github/pii-guard.hashes`` is a sha256 digest, and the canary is listed.

    Guards against the original leak in a new shape: an identifier pasted into
    the list in plaintext is published the moment the file is.  The canary
    must stay listed or the self-test above cannot prove the digest layer.
    """
    entries = []
    for line in _HASHES.read_text(encoding="utf-8").splitlines():
        field = line.split("#", 1)[0].split()
        if field:
            entries.append(field[0])
    assert entries, "the hashes file lists nothing"
    bad = [e[:12] for e in entries if not re.fullmatch(r"[0-9a-f]{64}", e)]
    assert not bad, f"non-digest entries: {bad}"
    canary = "piiguard" + "canary" + "7f3a"
    canary_digest = hashlib.sha256(b"pii-guard/v1:" + canary.encode()).hexdigest()
    assert canary_digest in entries


def _guard():
    """The guard's module, loaded from its file (it is a script, not a package)."""
    spec = importlib.util.spec_from_file_location("pii_guard_under_test", _GUARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree_scan(tmp_path: Path, files: dict[str, bytes]) -> subprocess.CompletedProcess:
    """``--tree`` over a new repository that tracks *files* and a hashes file listing the canary."""
    guard = _guard()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    hashes = tmp_path / ".github" / "pii-guard.hashes"
    hashes.parent.mkdir()
    hashes.write_text(guard.digest(guard.CANARY) + "  # the canary\n", encoding="utf-8")
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    subprocess.run(["git", "-C", str(tmp_path), "add", ".github", *files], check=True)
    env = {k: v for k, v in os.environ.items() if k != "PII_GUARD_TOKENS"}
    return subprocess.run(
        [sys.executable, "-I", str(_GUARD), "--tree"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_tree_scan_reads_every_binary_form(tmp_path: Path) -> None:
    """Each binary form of the canary, tracked as a file, fails the tree scan, and so does each
    file the guard cannot read; no finding quotes what it found.

    Guards against the tree walk deciding a file is binary and passing it over, which the
    self-test cannot see: it hands its bytes to the scanner, not to the walk.
    """
    guard = _guard()
    holds, fails, _ = guard.binary_cases()
    files = {f"holds-{n}.bin": data for n, data in enumerate(holds.values())}
    unreadable = {
        f"fails-{n}.bin": data
        for n, (data, limit, _) in enumerate(fails.values())
        if limit == guard.MAX_BYTES
    }
    result = _tree_scan(tmp_path, {**files, **unreadable})
    assert result.returncode == 1, result.stdout + result.stderr
    flagged = {line.split("::error::", 1)[1].split()[0].split("!")[0].split(":")[0]
               for line in result.stdout.splitlines() if line.startswith("::error::")}
    assert flagged == set(files) | set(unreadable), result.stdout
    assert guard.CANARY not in result.stdout + result.stderr


def test_clean_bytes_pass_the_tree_scan(tmp_path: Path) -> None:
    """A binary file that holds nothing listed passes, and the scan says it read it as binary."""
    _, _, clean = _guard().binary_cases()
    result = _tree_scan(tmp_path, {"clean.bin": clean})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "(1 read as binary)" in result.stdout
