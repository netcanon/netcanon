"""Drive the real Preferences dialog under offscreen Qt and say what happened.

Run by ``test_preferences_dialog_real_qt.py`` in a process of its own:
every other desktop test puts mocks into ``sys.modules`` in place of
PySide6, and a real ``QApplication`` is one per process, so the two do
not share one.

    python _real_qt_preferences.py <repo root> <work dir> <out.json>

Each scenario builds the dialog from a preferences file, shows it, acts
on it the way an operator does -- key events into the fields, a mouse
click on a button -- and records what the widgets showed and what the
file held afterwards.  Nothing here asserts: the test reads the record.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _named_widgets(dialog, qwidget) -> dict:
    """Every widget of the dialog whose object name begins ``pref-dialog``,
    with whether it is shown and whether it lies inside the dialog."""
    found = {}
    inside = dialog.rect()
    candidates = [dialog, *dialog.findChildren(qwidget)]
    for widget in candidates:
        name = widget.objectName()
        if not name.startswith("pref-dialog"):
            continue
        if widget is dialog:
            box = widget.rect()
        else:
            top_left = widget.mapTo(dialog, widget.rect().topLeft())
            box = widget.rect().translated(top_left)
        found[name] = {
            "visible": widget.isVisible(),
            "width": box.width(),
            "height": box.height(),
            "inside": inside.contains(box),
        }
    return found


def _painted(dialog) -> dict:
    """What the dialog paints: its size and how many colours a grid of
    its pixels holds.  A dialog that painted nothing is one colour."""
    image = dialog.grab().toImage()
    colours = set()
    if not image.isNull():
        step_x = max(1, image.width() // 60)
        step_y = max(1, image.height() // 60)
        for y in range(0, image.height(), step_y):
            for x in range(0, image.width(), step_x):
                colours.add(image.pixel(x, y))
    return {
        "null": image.isNull(),
        "width": image.width(),
        "height": image.height(),
        "colours": len(colours),
    }


def _replace_text(widget, text, qtest, qt) -> None:
    """Select what the field holds with Ctrl+A and type *text* over it."""
    widget.setFocus()
    qtest.keyClick(widget, qt.Key.Key_A, qt.KeyboardModifier.ControlModifier)
    qtest.keyClicks(widget, text)


def _click_box(box, qtest, qt) -> None:
    """Click a check box on its box.  A form row stretches the widget
    across the dialog, and Qt does not toggle it for a click on the
    empty space beside its label."""
    from PySide6.QtWidgets import QStyle, QStyleOptionButton

    option = QStyleOptionButton()
    box.initStyleOption(option)
    indicator = box.style().subElementRect(
        QStyle.SubElement.SE_CheckBoxIndicator, option, box
    )
    qtest.mouseClick(
        box, qt.MouseButton.LeftButton, qt.KeyboardModifier.NoModifier,
        indicator.center(),
    )


def main() -> int:
    root, work, out = (Path(arg) for arg in sys.argv[1:4])
    sys.path.insert(0, str(root))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

    from netcanon_desktop.preferences import DesktopPreferences
    from netcanon_desktop.preferences_dialog import PreferencesDialog

    app = QApplication.instance() or QApplication([])

    # A message box is modal: under a test it would wait for a click
    # nobody makes.  Record what the dialog says instead.
    said: list[tuple[str, str]] = []
    QMessageBox.information = staticmethod(  # type: ignore[method-assign]
        lambda _parent, title, text, *rest: said.append(("information", title))
    )
    QMessageBox.warning = staticmethod(  # type: ignore[method-assign]
        lambda _parent, title, text, *rest: said.append(("warning", title))
    )

    def open_dialog(name: str, stored: dict):
        prefs_path = work / name / "preferences.json"
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        prefs_path.write_text(json.dumps(stored), encoding="utf-8")
        prefs = DesktopPreferences.load(prefs_path)
        dialog = PreferencesDialog(prefs, prefs_path, work / name / "configs")
        dialog.create()
        dlg = dialog._dialog
        dlg.show()
        app.processEvents()
        return dlg, prefs_path

    def child(dlg, name):
        widget = dlg.findChild(QWidget, name)
        if widget is None:
            raise LookupError(f"the dialog has no widget named {name}")
        return widget

    def combo_texts(dlg):
        combo = child(dlg, "pref-dialog-config-limits-select")
        return [combo.itemText(i) for i in range(combo.count())], combo.currentText()

    def built() -> dict:
        """The dialog as it opens: its named widgets and what it paints."""
        dlg, _path = open_dialog("built", {"port": 8765, "config_limits": "standard"})
        return {"names": _named_widgets(dlg, QWidget), "painted": _painted(dlg)}

    def edited() -> dict:
        """An operator changes every kind of field and clicks Save."""
        dlg, path = open_dialog("edited", {"port": 8765, "config_limits": "standard"})
        combo_before = combo_texts(dlg)
        typed_dir = str(work / "edited" / "typed-configs")
        _replace_text(child(dlg, "pref-dialog-configs-edit"), typed_dir, QTest, Qt)
        _replace_text(child(dlg, "pref-dialog-port-spinner"), "9123", QTest, Qt)
        _replace_text(child(dlg, "pref-dialog-max-disk-jobs-spinner"), "25", QTest, Qt)
        combo = child(dlg, "pref-dialog-config-limits-select")
        combo.setFocus()
        QTest.keyClick(combo, Qt.Key.Key_Down)
        _click_box(child(dlg, "pref-dialog-open-in-editor-toggle"), QTest, Qt)
        QTest.mouseClick(child(dlg, "pref-dialog-save"), Qt.MouseButton.LeftButton)
        app.processEvents()
        return {
            "combo_before": combo_before,
            "typed_dir": typed_dir,
            "result": int(dlg.result()),
            "said": list(said),
            "file": json.loads(path.read_text(encoding="utf-8")),
        }

    def small() -> dict:
        """A file that holds the demo's limit, opened and saved as it is."""
        dlg, path = open_dialog("small", {"port": 8765, "config_limits": "small"})
        combo = combo_texts(dlg)
        QTest.mouseClick(child(dlg, "pref-dialog-save"), Qt.MouseButton.LeftButton)
        app.processEvents()
        return {
            "combo": combo,
            "result": int(dlg.result()),
            "said": list(said),
            "file": json.loads(path.read_text(encoding="utf-8")),
        }

    def cancelled() -> dict:
        """An operator types a port and clicks Cancel."""
        stored = {"port": 8765, "config_limits": "standard"}
        dlg, path = open_dialog("cancelled", stored)
        _replace_text(child(dlg, "pref-dialog-port-spinner"), "9999", QTest, Qt)
        QTest.mouseClick(child(dlg, "pref-dialog-cancel"), Qt.MouseButton.LeftButton)
        app.processEvents()
        return {
            "result": int(dlg.result()),
            "said": list(said),
            "file": json.loads(path.read_text(encoding="utf-8")),
            "stored": stored,
        }

    # Each scenario is recorded on its own, so that one the dialog
    # breaks fails its own test and leaves the others to say theirs.
    record: dict = {}
    for scenario in (built, edited, small, cancelled):
        said.clear()
        try:
            record[scenario.__name__] = scenario()
        except Exception as exc:  # recorded for the test to read
            record[scenario.__name__] = {"error": f"{type(exc).__name__}: {exc}"}

    out.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
