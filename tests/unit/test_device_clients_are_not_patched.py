"""
No test patches ``ConnectHandler`` or ``paramiko.SSHClient``.

The Hard Rule (``AGENTS.md``): never patch either directly in tests;
patch ``netcanon.api.routes.backups.get_collector``, the one factory
the backup route calls.  This module reads every Python file under
``tests/`` as a syntax tree and fails for any of these, where the name
patched is exactly ``ConnectHandler`` or ``SSHClient``:

* ``patch(...)`` -- ``mock.patch``, ``mocker.patch``, ``patch`` imported
  under another name, as a call or a decorator -- with the target as
  its first argument or ``target=``, written out or held in a
  module-level string;
* ``patch.object(owner, name, ...)``;
* ``monkeypatch.setattr(owner, name, ...)`` and
  ``monkeypatch.setattr("dotted.name", ...)``;
* ``setattr(owner, name, ...)``;
* an assignment to ``<owner>.ConnectHandler`` or ``<owner>.SSHClient``.

Making a real ``paramiko.SSHClient()`` is not patching it: the
host-key tests do, against a local server.  What the scan does not
see: a target built when the test runs (joined, formatted, read from
elsewhere), and a patch of something that HOLDS either name, such as
the ``paramiko`` module inside a collector -- the rule names the two
clients, and so does this check.
"""

from __future__ import annotations

import ast
import shutil
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

TESTS = Path(__file__).resolve().parents[1]

#: The names the rule says are not to be patched.
CLIENTS = frozenset({"ConnectHandler", "SSHClient"})

#: Where ``patch`` comes from, when it is imported by name.
_PATCH_MODULES = frozenset({"unittest.mock", "mock"})

#: The scan reads at least this many files (several hundred on
#: 2026-12-24); a test tree it cannot find fails, not passes empty.
_AT_LEAST = 300

#: Files that must be among those read.
_MUST_READ = (
    "conftest.py",
    "integration/conftest.py",
    "unit/test_hostkey.py",
    "integration/test_ssh_hostkey.py",
)

#: The patch the rule asks for, which the scan must find where it is.
_THE_SEAM = ("integration/conftest.py", "netcanon.api.routes.backups.get_collector")


def _text(node: ast.AST | None, strings: dict[str, str]) -> str | None:
    """The string a node stands for: a literal, or a module-level name for one."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return strings.get(node.id)
    return None


def _last(dotted: str | None) -> str | None:
    return dotted.rsplit(".", 1)[-1] if dotted else None


def _argument(call: ast.Call, position: int, keyword: str) -> ast.AST | None:
    if len(call.args) > position:
        return call.args[position]
    return next((k.value for k in call.keywords if k.arg == keyword), None)


class _Reader(ast.NodeVisitor):
    """Collects each patch a module makes, as ``(line, target)``."""

    def __init__(self, tree: ast.Module) -> None:
        self.patches: list[tuple[int, str]] = []
        self.assigned: list[tuple[int, str]] = []
        self.patch_names = {"patch"}
        self.strings: dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                if isinstance(node.value.value, str):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            self.strings[target.id] = node.value.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                text = _text(node.value, {})
                if text is not None:
                    self.strings[node.target.id] = text
        self.visit(tree)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module in _PATCH_MODULES:
            self.patch_names.update(a.asname or a.name for a in node.names if a.name == "patch")
        self.generic_visit(node)

    def _call_kind(self, func: ast.AST) -> str | None:
        if isinstance(func, ast.Name):
            if func.id in self.patch_names:
                return "patch"
            return "setattr" if func.id == "setattr" else None
        if not isinstance(func, ast.Attribute):
            return None
        if func.attr == "patch":
            return "patch"
        if func.attr == "object" and _last(_dotted(func.value)) in self.patch_names | {"patch"}:
            return "patch.object"
        if func.attr == "setattr" and _last(_dotted(func.value)) == "monkeypatch":
            return "monkeypatch.setattr"
        return None

    def visit_Call(self, node: ast.Call) -> None:
        kind = self._call_kind(node.func)
        target = None
        if kind == "patch":
            target = _text(_argument(node, 0, "target"), self.strings)
        elif kind in ("patch.object", "setattr"):
            owner = _dotted(_argument(node, 0, "target")) or "?"
            name = _text(_argument(node, 1, "attribute"), self.strings)
            target = f"{owner}.{name}" if name else None
        elif kind == "monkeypatch.setattr":
            first = _text(_argument(node, 0, "target"), self.strings)
            if first is not None and len(node.args) < 3:
                target = first
            else:
                owner = _dotted(_argument(node, 0, "target")) or "?"
                name = _text(_argument(node, 1, "name"), self.strings)
                target = f"{owner}.{name}" if name else None
        if target is not None:
            self.patches.append((node.lineno, target))
        self.generic_visit(node)

    def _assigned_to(self, targets: list[ast.AST], line: int) -> None:
        for target in targets:
            for node in ast.walk(target):
                if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                    self.assigned.append((line, f"{_dotted(node.value) or '?'}.{node.attr}"))

    def visit_Assign(self, node: ast.Assign) -> None:
        self._assigned_to(node.targets, node.lineno)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._assigned_to([node.target], node.lineno)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._assigned_to([node.target], node.lineno)
        self.generic_visit(node)


def _dotted(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return f"{head}.{node.attr}" if head else None
    return None


def read(source: str, name: str = "<text>") -> _Reader:
    return _Reader(ast.parse(source, filename=name))


def faults(source: str, name: str = "<text>") -> list[str]:
    """Each patch of a device client in *source*, as ``line: target``."""
    reader = read(source, name)
    found = reader.patches + reader.assigned
    return [f"{line}: {target}" for line, target in sorted(found) if _last(target) in CLIENTS]


def python_files(root: Path = TESTS) -> list[Path]:
    return sorted(path for path in root.rglob("*.py") if "__pycache__" not in path.parts)


def tree_faults(root: Path = TESTS) -> dict[str, list[str]]:
    found = {}
    for path in python_files(root):
        hits = faults(path.read_text(encoding="utf-8"), str(path))
        if hits:
            found[path.relative_to(root).as_posix()] = hits
    return found


class TestTheTree:
    def test_no_test_patches_a_device_client(self) -> None:
        assert tree_faults() == {}

    def test_it_reads_the_tests(self) -> None:
        read_ = {path.relative_to(TESTS).as_posix() for path in python_files()}
        assert len(read_) >= _AT_LEAST
        assert [name for name in _MUST_READ if name not in read_] == []

    def test_it_sees_the_patch_the_rule_asks_for(self) -> None:
        name, target = _THE_SEAM
        reader = read((TESTS / name).read_text(encoding="utf-8"), name)
        assert target in [found for _, found in reader.patches]


#: Each way of patching a client, as a test would write it.
_DEFECTS = {
    "patch": 'from unittest.mock import patch\npatch("netmiko.ConnectHandler")\n',
    "decorator": (
        "from unittest.mock import patch\n"
        '@patch("netcanon.collectors.netmiko_collector.ConnectHandler")\n'
        "def test_x(fake): ...\n"
    ),
    "mock.patch": 'from unittest import mock\nmock.patch("paramiko.SSHClient")\n',
    "mocker.patch": 'def test_x(mocker):\n    mocker.patch("paramiko.client.SSHClient")\n',
    "an alias": 'from unittest.mock import patch as p\np("netmiko.ConnectHandler")\n',
    "target=": 'from unittest.mock import patch\npatch(target="paramiko.SSHClient", new=object)\n',
    "a module-level name": 'from unittest.mock import patch\nT = "netmiko.ConnectHandler"\npatch(T)\n',
    "patch.object": "import paramiko\nfrom unittest.mock import patch\npatch.object(paramiko, 'SSHClient')\n",
    "mocker.patch.object": (
        "def test_x(mocker, netmiko_collector):\n"
        "    mocker.patch.object(netmiko_collector, 'ConnectHandler', new=object)\n"
    ),
    "monkeypatch.setattr": (
        "def test_x(monkeypatch, paramiko):\n    monkeypatch.setattr(paramiko, 'SSHClient', object)\n"
    ),
    "monkeypatch.setattr by path": (
        "def test_x(monkeypatch):\n    monkeypatch.setattr('paramiko.SSHClient', object)\n"
    ),
    "setattr": "import paramiko\nsetattr(paramiko, 'SSHClient', object)\n",
    "an assignment": "import paramiko\nparamiko.SSHClient = object\n",
    "a nested assignment": "from netcanon.collectors import netmiko_collector as m\nm.ConnectHandler, x = object, 1\n",
}

#: What looks like it and is not a patch of a client.
_ALLOWED = {
    "a real client": "import paramiko\nclient = paramiko.SSHClient()\n",
    "the seam": 'from unittest.mock import patch\npatch("netcanon.api.routes.backups.get_collector")\n',
    "a docstring": '"""Never patch("netmiko.ConnectHandler"); patch get_collector."""\n',
    "another attribute": "def test_x(monkeypatch, m):\n    monkeypatch.setattr(m, 'time', object)\n",
    "a longer name": 'from unittest.mock import patch\npatch("x.SSHClientFactory")\n',
    "reading the name": "import paramiko\nkind = paramiko.SSHClient\n",
}


class TestTheScanFindsWhatItIsFor:
    """Each form is handed to the scan, and has to be found."""

    @pytest.mark.parametrize("name", sorted(_DEFECTS))
    def test_each_way_of_patching(self, name: str) -> None:
        found = faults(_DEFECTS[name])
        assert len(found) == 1, found
        assert _last(found[0]) in CLIENTS

    @pytest.mark.parametrize("name", sorted(_ALLOWED))
    def test_what_is_not_a_patch(self, name: str) -> None:
        assert faults(_ALLOWED[name]) == []

    def test_the_tree_with_one_written_in(self, tmp_path: Path) -> None:
        tree = tmp_path / "tests"
        shutil.copytree(TESTS, tree, ignore=shutil.ignore_patterns("__pycache__", "fixtures"))
        target = tree / "unit" / "test_hostkey.py"
        text = target.read_text(encoding="utf-8")
        target.write_text(text + '\n\n@patch("paramiko.SSHClient")\ndef test_added(fake): ...\n', encoding="utf-8")
        found = tree_faults(tree)
        assert list(found) == ["unit/test_hostkey.py"]
        assert [hit.split(": ", 1)[1] for hit in found["unit/test_hostkey.py"]] == ["paramiko.SSHClient"]

    def test_a_file_that_does_not_parse(self, tmp_path: Path) -> None:
        (tmp_path / "test_broken.py").write_text("def test_x(:\n", encoding="utf-8")
        with pytest.raises(SyntaxError):
            tree_faults(tmp_path)
