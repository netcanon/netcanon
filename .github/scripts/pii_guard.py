#!/usr/bin/env python3
"""PII guard: fail when a tracked file, or a commit being merged, carries a maintainer identifier.

The guard must never itself be the leak. So it holds no identifier in readable form, and a finding
names the file, line and rule, never the matched text. Three layers:

  1. STRUCTURAL (built in, names nobody): an operator-machine user-profile path, in any spelling
     (drive-letter with single, doubled or forward slashes, and the Git-Bash /c/... form).
  2. DIGESTS (.github/pii-guard.hashes): sha256 digests of identifiers that must never ship, such
     as the maintainer's personal email address and its local part. Each alphanumeric run and each
     email-shaped string in the scanned text is hashed and looked up. The file publishes digests
     only: it can confirm a guess, never reveal a value.
  3. PRIVATE TOKENS (optional): regexes, one per line, from $PII_GUARD_TOKENS (CI injects a
     repository secret; it is absent on fork and Dependabot PRs) for the names that identify one
     deployment: hostnames, domains, cluster ids, LAN prefixes.

Layer 2 also checks each line with `[`, `]` and `\\` removed, because the usual way to keep a
grep pattern from matching itself (`ab[c]d`) still publishes the identifier it spells.

A binary file is read too, by every layer: the printable runs of its bytes, as ASCII and as
UTF-16 in either byte order, and the members of a container the guard can open -- zip and the
formats built on it (docx, xlsx, jar), gzip, bzip2, xz, tar, and the compressed text chunks of a
PNG -- nested up to MAX_DEPTH deep, each member's name included. A member is named by its number,
never by its name. Nothing is skipped in silence: a file over MAX_BYTES, one that does not open as
what its first bytes say it is, one nested deeper than MAX_DEPTH, one that unpacks to more than
four times MAX_BYTES, and one of a compressed format this guard has no reader for (7z, rar, zstd,
PDF, WOFF) is a finding of its own. A binary format it does not recognise is read for its
printable runs only, so text it keeps compressed is not seen.

Escape hatch: a same-line `pii-guard: allow <reason>` marker exempts that line, visibly, in review.
It exempts nothing in a binary file or inside a container: no review shows that text.

Usage:
    pii_guard.py --tree                 every git-tracked file
    pii_guard.py --range BASE HEAD      author/committer identities + messages of BASE..HEAD
                                        (CI: an empty or all-zero BASE means HEAD alone)
    pii_guard.py --commits REV...       the same, for any `git log` revision arguments
                                        (the pre-push hook: `<sha> --not --remotes`, `A..B`)
    --no-paths                          (with any scan) skip layer 1: for a PRIVATE repo
                                        whose working notes name operator paths; drop it before
                                        the repo goes public
    pii_guard.py --hash                 identifiers on stdin -> digest lines for the hashes file
    pii_guard.py --self-test            each layer fires on a synthetic canary, in text and in
                                        each binary form; clean text and bytes pass
Exit 0 clean, 1 finding, 2 the scan could not run (fail closed).
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import io
import lzma
import os
import re
import subprocess
import sys
import tarfile
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path

SALT = b"pii-guard/v1:"
ALLOW_MARK = "pii-guard: allow"
MAX_BYTES = 16_000_000
MAX_DEPTH = 4
HASHES_REL = ".github/pii-guard.hashes"
# The canary's digest ships in every hashes file, so --self-test proves layer 2 fires on every
# checkout and a scan that finds nothing is never a scan that checked nothing.
CANARY = "piiguard" + "canary" + "7f3a"

# Layer 1. Character classes ([u]) keep this file from holding the contiguous literal it hunts.
_PROFILE_PATH = re.compile(
    r"(?i)(?<![a-z0-9])[a-z]:(?:\\|/)+[u]sers(?:\\|/)+"  # drive letter, any slash spelling
    r"|(?<![\w.])/[a-z]/[u]sers/"  # the Git-Bash /c/... form
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_WORD = re.compile(r"[A-Za-z0-9]{4,}")
_OBFUSCATION = re.compile(r"[\[\]\\]")

# The printable runs of a binary file, as `strings` finds them, in each encoding text is kept in.
_RUNS = (
    ("ascii", re.compile(rb"[\t\x20-\x7e]{4,}"), "ascii"),
    ("utf-16le", re.compile(rb"(?:[\t\x20-\x7e]\x00){4,}"), "utf-16-le"),
    ("utf-16be", re.compile(rb"(?:\x00[\t\x20-\x7e]){4,}"), "utf-16-be"),
)
# Compressed formats this guard cannot open: such a file fails rather than pass unread.
_NO_READER = {"7z", "rar", "zstd", "pdf", "woff", "woff2"}


def digest(identifier: str) -> str:
    """sha256 over the salted, lower-cased identifier: the one digest form the hashes file holds."""
    return hashlib.sha256(SALT + identifier.strip().lower().encode("utf-8")).hexdigest()


def load_digests(root: Path) -> set[str]:
    """The digests in .github/pii-guard.hashes (first field per line). A missing file fails."""
    path = root / HASHES_REL
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        field = line.split("#", 1)[0].split()
        if field:
            if not re.fullmatch(r"[0-9a-f]{64}", field[0]):
                raise ValueError(f"{HASHES_REL}: not a sha256 digest: {field[0][:12]}...")
            out.add(field[0])
    return out


def load_tokens() -> list[re.Pattern[str]]:
    """Layer-3 regexes from $PII_GUARD_TOKENS, one per line. Unset means no layer 3."""
    raw = os.environ.get("PII_GUARD_TOKENS", "")
    lines = [t.strip() for t in raw.splitlines()]
    return [re.compile(t, re.IGNORECASE) for t in lines if t and not t.startswith("#")]


class Scanner:
    def __init__(self, digests: set[str], tokens: list[re.Pattern[str]], paths: bool = True):
        self.digests = digests
        self.tokens = tokens
        self.paths = paths
        self._seen: dict[str, bool] = {}

    def _listed(self, tok: str) -> bool:
        key = tok.lower()
        hit = self._seen.get(key)
        if hit is None:
            hit = self._seen[key] = digest(key) in self.digests
        return hit

    def _identifier(self, line: str) -> str | None:
        for m in _EMAIL.finditer(line):
            email = m.group(0)
            if self._listed(email) or self._listed(email.split("@", 1)[0]):
                return "listed identifier (email)"
        for m in _WORD.finditer(line):
            if self._listed(m.group(0)):
                return "listed identifier"
        return None

    def identifier_finding(self, line: str) -> str | None:
        """The layer-2 label for `line`, or None. Other guards may call this directly."""
        hit = self._identifier(line)
        if hit is None:
            # A regex that spells an identifier with character classes or escapes (`ab[c]d`, `a\.b`)
            # to dodge matching itself still publishes it: check the line with those stripped too.
            squashed = _OBFUSCATION.sub("", line)
            if squashed != line:
                hit = self._identifier(squashed)
                if hit:
                    hit += ", spelled with [] or \\"
        return hit

    def line_findings(self, line: str, allow: bool = True) -> list[str]:
        """Rule labels that fire on one line. Labels never include the matched text.

        `allow` is False for text no review shows (a binary file, a container's member): there the
        allow marker exempts nothing.
        """
        if allow and ALLOW_MARK in line:
            return []
        out = []
        if self.paths and _PROFILE_PATH.search(line):
            out.append("user-profile path")
        hit = self.identifier_finding(line)
        if hit:
            out.append(hit)
        for n, pat in enumerate(self.tokens, 1):
            m = pat.search(line)
            if m:
                out.append(f"private token#{n} sha256:{digest(m.group(0))[:8]}")
        return out

    def text_findings(self, text: str, allow: bool = True) -> list[tuple[int, str]]:
        lines = enumerate(text.splitlines(), 1)
        return [(ln, rule) for ln, line in lines for rule in self.line_findings(line, allow)]


class _Unreadable(Exception):
    """A container that does not open as what its first bytes say it is."""


class _TooBig(Exception):
    """A container that unpacks to more than its file's budget."""


class _Budget:
    """What one tracked file may unpack to, all its members together."""

    def __init__(self, limit: int) -> None:
        self.limit = self.left = limit

    def take(self, read) -> bytes:
        """`read(n)` at most what is left, plus one byte to tell "exactly" from "more"."""
        out = read(self.left + 1)
        if len(out) > self.left:
            raise _TooBig
        self.left -= len(out)
        return out


def _kind(data: bytes) -> str | None:
    """The container or compressed format the first bytes of `data` name, if any."""
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if data.startswith(b"\x1f\x8b\x08"):
        return "gzip"
    if re.match(rb"BZh[1-9]1AY&SY", data[:10]):
        return "bzip2"
    if data.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if data[257:262] == b"ustar":
        return "tar"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    for magic, kind in (
        (b"7z\xbc\xaf\x27\x1c", "7z"),
        (b"Rar!\x1a\x07", "rar"),
        (b"\x28\xb5\x2f\xfd", "zstd"),
        (b"%PDF-", "pdf"),
        (b"wOFF", "woff"),
        (b"wOF2", "woff2"),
    ):
        if data.startswith(magic):
            return kind
    return None


def _inflate(payload: bytes, budget: _Budget) -> bytes:
    d = zlib.decompressobj()
    return budget.take(lambda n: d.decompress(payload, n))


def _members(kind: str, data: bytes, budget: _Budget) -> Iterator[tuple[str, bytes | str]]:
    """(label, content) for each member of a container: bytes to scan, or a str that is a name."""
    if kind in ("gzip", "bzip2", "xz"):
        opener = {"gzip": lambda s: gzip.GzipFile(fileobj=s), "bzip2": bz2.BZ2File,
                  "xz": lzma.LZMAFile}[kind]
        with opener(io.BytesIO(data)) as fh:
            yield "#1", budget.take(fh.read)
    elif kind == "zip":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for n, info in enumerate(zf.infolist(), 1):
                yield f"#{n}", info.filename
                if info.is_dir():
                    continue
                if info.flag_bits & 0x1:
                    raise _Unreadable("an encrypted member")
                with zf.open(info) as fh:
                    yield f"#{n}", budget.take(fh.read)
    elif kind == "tar":
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
            for n, member in enumerate(tf, 1):
                yield f"#{n}", f"{member.name} {member.linkname}"
                fh = tf.extractfile(member) if member.isfile() else None
                if fh is not None:
                    yield f"#{n}", budget.take(fh.read)
    elif kind == "png":
        pos, n = 8, 0
        while pos + 8 <= len(data):
            length = int.from_bytes(data[pos : pos + 4], "big")
            ctype, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + length]
            if len(body) < length:
                raise _Unreadable("a chunk runs past the end")
            n += 1
            if ctype in (b"zTXt", b"iCCP"):  # keyword NUL method data
                yield f"#{n}", _inflate(body.partition(b"\0")[2][1:], budget)
            elif ctype == b"iTXt":  # keyword NUL flag method language NUL keyword NUL text
                rest = body.partition(b"\0")[2]
                if rest[:1] == b"\x01":
                    text = rest[2:].partition(b"\0")[2].partition(b"\0")[2]
                    yield f"#{n}", _inflate(text, budget)
            elif ctype == b"IEND":
                return
            pos += 12 + length


def _runs(where: str, data: bytes, sc: Scanner) -> list[str]:
    """Findings in the printable runs of `data`: each rule once an encoding, at its first run."""
    out, seen = [], set()
    for enc, pattern, codec in _RUNS:
        for m in pattern.finditer(data):
            for rule in sc.line_findings(m.group(0).decode(codec), allow=False):
                if (enc, rule) not in seen:
                    seen.add((enc, rule))
                    out.append(f"{where} ({enc} run at byte {m.start()}): {rule}")
    return out


def scan_blob(where: str, data: bytes, sc: Scanner, budget: _Budget, depth: int = 0) -> list[str]:
    """Findings in the bytes of one file, or of one member of a container (depth > 0)."""
    kind = _kind(data)
    if kind in _NO_READER:
        return [f"{where}: not scanned: a {kind} file, which this guard has no reader for"]
    if kind is not None:
        if depth >= MAX_DEPTH:
            return [f"{where}: not scanned: a {kind} nested more than {MAX_DEPTH} deep"]
        out = _runs(where, data, sc)
        try:
            for label, content in _members(kind, data, budget):
                sub = f"{where}!{label}"
                if isinstance(content, str):
                    out += [f"{sub} (name): {r}" for r in sc.line_findings(content, allow=False)]
                else:
                    out += scan_blob(sub, content, sc, budget, depth + 1)
        except _TooBig:
            out.append(f"{where}: not scanned whole: unpacks to more than {budget.limit} bytes")
        except (_Unreadable, OSError, EOFError, ValueError, zlib.error, zipfile.BadZipFile,
                tarfile.TarError, lzma.LZMAError) as e:
            # The type only: a library's message can quote a member's name.
            out.append(f"{where}: unreadable {kind} ({type(e).__name__})")
        return out
    if b"\0" in data[:8192]:
        return _runs(where, data, sc)
    text = data.decode("utf-8", errors="replace")
    return [f"{where}:{ln}: {rule}" for ln, rule in sc.text_findings(text, allow=depth == 0)]


def _oversize(where: str, size: int, limit: int) -> str:
    return f"{where}: not scanned: {size} bytes, over the {limit}-byte limit"


def scan_bytes(where: str, data: bytes, sc: Scanner, limit: int = MAX_BYTES) -> list[str]:
    """Findings in one tracked file's bytes; a file over `limit` is a finding, not a skip."""
    if len(data) > limit:
        return [_oversize(where, len(data), limit)]
    return scan_blob(where, data, sc, _Budget(4 * limit))


def is_binary(data: bytes) -> bool:
    return _kind(data) is not None or b"\0" in data[:8192]


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True).stdout


def scan_tree(root: Path, sc: Scanner) -> tuple[list[str], int]:
    """Findings in every tracked file, and how many were read as binary."""
    findings, binary = [], 0
    for rel in git(root, "ls-files", "-z").decode("utf-8").split("\0"):
        if not rel:
            continue
        path = root / rel
        if not path.is_file():
            continue
        try:
            size = path.stat().st_size
            if size > MAX_BYTES:
                findings.append(_oversize(rel, size, MAX_BYTES))
                continue
            data = path.read_bytes()
        except OSError as e:
            findings.append(f"{rel}: unreadable ({type(e).__name__})")
            continue
        binary += is_binary(data)
        findings += scan_bytes(rel, data, sc)
    return findings, binary


def range_revs(base: str, head: str) -> list[str]:
    """CI's BASE..HEAD. An empty or all-zero BASE (new branch, first push) means HEAD alone."""
    return ["-1", head] if not base or set(base) == {"0"} else [f"{base}..{head}"]


def scan_commits(root: Path, sc: Scanner, revs: list[str]) -> list[str]:
    """Author, committer and message of every commit `git log <revs>` lists."""
    findings = []
    out = git(root, "log", "--format=%H%x00%an <%ae>%x00%cn <%ce>%x00%B%x1e", *revs, "--")
    for rec in out.decode("utf-8", errors="replace").split("\x1e"):
        parts = rec.strip("\n").split("\0")
        if len(parts) < 4:
            continue
        sha, author, committer, body = parts[0][:10], parts[1], parts[2], parts[3]
        for field, text in (("author", author), ("committer", committer), ("message", body)):
            hits = sc.text_findings(text)
            findings += [f"commit {sha} {field}:{ln}: {rule}" for ln, rule in hits]
    return findings


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _tar(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _png(chunks: list[tuple[bytes, bytes]]) -> bytes:
    def chunk(ctype: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(ctype + body).to_bytes(4, "big")
        return len(body).to_bytes(4, "big") + ctype + body + crc

    ihdr = (1).to_bytes(4, "big") * 2 + b"\x08\x00\x00\x00\x00"
    idat = zlib.compress(b"\x00\x00")
    parts = [chunk(b"IHDR", ihdr), *(chunk(t, b) for t, b in chunks), chunk(b"IDAT", idat)]
    return b"\x89PNG\r\n\x1a\n" + b"".join(parts) + chunk(b"IEND", b"")


def binary_cases() -> tuple[dict[str, bytes], dict[str, tuple[bytes, int, str]], bytes]:
    """The self-test's bytes: forms that hold the canary, forms that must fail, and clean bytes."""
    text = f"by {CANARY} today\n".encode()

    def nested(depth: int) -> bytes:
        data = text
        for _ in range(depth):
            data = _zip({"a": data})
        return data

    holds = {
        "an ascii run": b"\x00\x01\x02" + text + b"\x00",
        "utf-16le": b"\xff\xfe" + text.decode().encode("utf-16-le"),
        "utf-16be": b"\xfe\xff" + text.decode().encode("utf-16-be"),
        "gzip": gzip.compress(text, mtime=0),
        "bzip2": bz2.compress(text),
        "xz": lzma.compress(text),
        "zip": _zip({"a.txt": text}),
        "a zip member's name": _zip({f"{CANARY}.txt": b"nothing"}),
        "tar in gzip": gzip.compress(_tar({"a.txt": text}), mtime=0),
        "zip in a zip": nested(2),
        "png zTXt": _png([(b"zTXt", b"Comment\0\0" + zlib.compress(text))]),
        "png iTXt": _png([(b"iTXt", b"Comment\0\x01\x00\0\0" + zlib.compress(text))]),
        "the allow marker in a binary": b"\x00" + f"{CANARY} # {ALLOW_MARK} x".encode(),
    }
    fails = {
        "oversize": (b"x" * 11, 10, "over the 10-byte limit"),
        "a gzip that does not open": (b"\x1f\x8b\x08\x00" + b"\xff" * 20, MAX_BYTES, "unreadable"),
        "a format with no reader": (b"7z\xbc\xaf\x27\x1c" + b"\x00" * 8, MAX_BYTES, "no reader"),
        "nested too deep": (nested(MAX_DEPTH + 1), MAX_BYTES, "nested more than"),
        "unpacks too large": (gzip.compress(b"a" * 1000, mtime=0), 100, "unpacks to more than"),
    }
    clean = bytes(range(256)) * 4 + gzip.compress(b"nothing to see here\n", mtime=0)
    return holds, fails, clean


def self_test(root: Path) -> list[str]:
    """Each layer must fire on a synthetic canary, and clean text must pass. Returns failures."""
    fails = []
    try:
        digests = load_digests(root)
    except (OSError, ValueError) as e:
        return [f"hashes file unreadable: {e}"]
    if digest(CANARY) not in digests:
        fails.append(f"{HASHES_REL} lacks the canary digest (layer 2 would be unproven)")
    sc = Scanner(digests, [re.compile("canary-lab" + r"\.invalid", re.IGNORECASE)])
    profile = "C:" + "\\" + "Us" + "ers" + "\\someone\\repo"
    cases = {
        "layer 1 (profile path)": (f"see {profile}", "user-profile path"),
        "layer 1 (git-bash path)": ("cd /c/" + "Us" + "ers/someone/x", "user-profile path"),
        "layer 2 (word)": (f"by {CANARY} today", "listed identifier"),
        "layer 2 (email)": (f"mail {CANARY}@example.invalid", "listed identifier (email)"),
        "layer 2 (char-class spelling)": (
            f"grep -E '{CANARY[:3]}[{CANARY[3]}]{CANARY[4:]}'",
            "listed identifier",
        ),
        # Assembled at runtime, so a repo whose token list holds this canary never flags this file.
        "layer 3 (private token)": ("host." + "canary-lab" + ".invalid", "private token#1"),
    }
    for name, (text, want) in cases.items():
        got = sc.line_findings(text)
        if not any(r.startswith(want) for r in got):
            fails.append(f"{name} did not fire")
    if sc.line_findings(f"{CANARY} {profile}  # {ALLOW_MARK} self-test"):
        fails.append("the allow marker did not exempt its line")
    if sc.line_findings("C:/Program Files/app and /usr/share/doc and user@example.com"):
        fails.append("clean text was flagged")
    holds, failing, clean = binary_cases()
    for name, data in holds.items():
        if not any("listed identifier" in f for f in scan_bytes("x", data, sc)):
            fails.append(f"binary ({name}) did not fire")
    for name, (data, limit, want) in failing.items():
        if not any(want in f for f in scan_bytes("x", data, sc, limit)):
            fails.append(f"binary ({name}) did not fail")
    if scan_bytes("x", clean, sc):
        fails.append("clean bytes were flagged")
    return fails


def main(argv: list[str]) -> int:
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").decode().strip())
    if argv[:1] == ["--hash"]:
        for ident in sys.stdin.read().splitlines():
            if ident.strip():
                print(digest(ident))
        return 0
    if argv[:1] == ["--self-test"]:
        fails = self_test(root)
        for f in fails:
            print(f"::error::pii-guard self-test: {f}")
        ok = "every layer fires on its canary, in text and in each binary form; clean input passes"
        print("pii-guard self-test: " + ("FAILED" if fails else ok))
        return 1 if fails else 0
    paths = "--no-paths" not in argv
    argv = [a for a in argv if a != "--no-paths"]
    sc = Scanner(load_digests(root), load_tokens(), paths=paths)
    layer3 = "no private tokens (secret unset, fork or Dependabot PR)"
    if sc.tokens:
        layer3 = f"{len(sc.tokens)} private token(s)"
    if not paths:
        layer3 += "; user-profile path layer OFF (--no-paths)"
    if argv[:1] == ["--tree"]:
        findings, binary = scan_tree(root, sc)
        what = f"tracked files ({binary} read as binary)"
    elif argv[:1] == ["--range"] and len(argv) == 3:
        revs = range_revs(argv[1], argv[2])
        findings, what = scan_commits(root, sc, revs), "commits " + " ".join(r[:21] for r in revs)
    elif argv[:1] == ["--commits"] and len(argv) > 1:
        findings, what = scan_commits(root, sc, argv[1:]), "commits " + " ".join(argv[1:])
    else:
        print(__doc__)
        return 2
    for f in findings:
        print(f"::error::{f}")
    print(f"pii-guard: {len(findings)} finding(s) in {what}; {len(sc.digests)} digest(s), {layer3}")
    return 1 if findings else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        print(f"::error::pii-guard could not run: {e}")
        sys.exit(2)
