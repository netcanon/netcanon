"""The Preferences dialog, built from real Qt widgets.

Every other test of the desktop shell puts mocks in place of PySide6,
so none of them sees a widget laid out, a key typed into a field or a
button clicked: the dialog could fail to build, lose a typed value or
save on Cancel, and they would pass.  Here the real dialog is built
under Qt's offscreen platform, in a process of its own
(``_real_qt_preferences.py``: the mocks live in ``sys.modules``, and a
``QApplication`` is one per process), and driven the way an operator
drives it -- key events into the fields, mouse clicks on the buttons.
The test reads what the widgets showed and what the preferences file
held afterwards.

What it does not reach: the frozen (MSI) build, the main window and its
web view, and the tray.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.desktop

_ROOT = Path(__file__).resolve().parents[2]
_DRIVER = Path(__file__).with_name("_real_qt_preferences.py")

#: Every widget name the dialog gives, typed by hand: the desktop's
#: equivalent of a ``data-testid`` (``pref-dialog-<field>-<action>``).
_NAMES = {
    "pref-dialog",
    "pref-dialog-configs-edit",
    "pref-dialog-configs-browse",
    "pref-dialog-definitions-edit",
    "pref-dialog-definitions-browse",
    "pref-dialog-data-edit",
    "pref-dialog-data-browse",
    "pref-dialog-port-spinner",
    "pref-dialog-config-limits-select",
    "pref-dialog-max-disk-jobs-spinner",
    "pref-dialog-open-in-editor-toggle",
    "pref-dialog-open-browser-on-start-toggle",
    "pref-dialog-open-configs-folder",
    "pref-dialog-button-box",
    "pref-dialog-save",
    "pref-dialog-cancel",
}

#: What the size-limit list shows an operator, typed by hand.
_STANDARD = "Standard"
_LARGE = "Large (four times Standard)"
_UNLIMITED = "Unlimited (no limit and no time limit)"
_SMALL = "Small (the public demo's: one config at a time)"


@pytest.fixture(scope="module")
def driven(tmp_path_factory) -> dict:
    """Run the driver once and return what it recorded."""
    if importlib.util.find_spec("PySide6") is None:
        pytest.skip("PySide6 is not installed (the desktop extra)")
    work = tmp_path_factory.mktemp("real-qt")
    out = work / "record.json"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    done = subprocess.run(
        [sys.executable, str(_DRIVER), str(_ROOT), str(work), str(out)],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, (
        f"the driver failed ({done.returncode}):\n{done.stdout}\n{done.stderr}"
    )
    return json.loads(out.read_text(encoding="utf-8"))


def _ran(driven: dict, scenario: str) -> dict:
    """What the driver recorded for *scenario*, which must have run."""
    seen = driven[scenario]
    assert "error" not in seen, f"{scenario}: {seen['error']}"
    return seen


def test_every_named_widget_is_built_shown_and_inside_the_dialog(driven):
    names = _ran(driven, "built")["names"]
    assert set(names) == _NAMES
    for name, seen in names.items():
        assert seen["visible"], f"{name} is not shown"
        assert seen["width"] > 0 and seen["height"] > 0, f"{name} has no size"
        assert seen["inside"], f"{name} lies outside the dialog"


def test_the_dialog_paints(driven):
    painted = _ran(driven, "built")["painted"]
    assert not painted["null"]
    assert painted["width"] > 100 and painted["height"] > 100
    # A frame, fields, text and buttons are many colours; a dialog that
    # painted nothing is one.
    assert painted["colours"] >= 4, painted


def test_what_an_operator_types_and_clicks_is_what_is_saved(driven):
    edited = _ran(driven, "edited")
    assert edited["combo_before"] == [[_STANDARD, _LARGE, _UNLIMITED], _STANDARD]
    assert edited["result"] == 1, "Save did not accept the dialog"
    assert edited["said"] == [["information", "Preferences saved"]]
    saved = edited["file"]
    assert Path(saved["configs_dir"]) == Path(edited["typed_dir"])
    assert saved["port"] == 9123
    assert saved["max_disk_jobs"] == 25
    assert saved["config_limits"] == "large"
    assert saved["open_in_editor"] is False
    assert saved["open_browser_on_start"] is False
    assert saved["definitions_dir"] is None
    assert saved["data_dir"] is None


def test_the_demos_limit_is_listed_and_kept_when_saved_as_it_is(driven):
    small = _ran(driven, "small")
    texts, current = small["combo"]
    assert texts == [_SMALL, _STANDARD, _LARGE, _UNLIMITED]
    assert current == _SMALL
    assert small["result"] == 1
    assert small["file"]["config_limits"] == "small"
    assert small["file"]["port"] == 8765


def test_cancel_writes_nothing(driven):
    cancelled = _ran(driven, "cancelled")
    assert cancelled["result"] == 0, "Cancel did not reject the dialog"
    assert cancelled["said"] == []
    assert cancelled["file"] == cancelled["stored"]
