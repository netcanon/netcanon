"""``POST /api/v1/configs/``: a translation's output kept as a stored config.

It is filed under the device type of the platform it was rendered for and
the host given, listed beside that device's backups, comparable with one,
and marked with the adapter it was translated from.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

_BODY = {
    "raw_text": "hostname new-sw\n",
    "target": "cisco_iosxe_cli",
    "source": "aruba_aoss",
    "host": "10.0.0.9",
}


def _save(client, **changes):
    return client.post("/api/v1/configs/", json={**_BODY, **changes})


def _listed(client) -> dict[str, dict]:
    return {c["filename"]: c for c in client.get("/api/v1/configs/").json()}


def _backup(client, host: str = "10.0.0.9") -> str:
    """A config as a backup of *host* stores it, an hour ago."""
    return client.app.state.storage.save(
        "Cisco", host, datetime.now(UTC) - timedelta(hours=1), "cfg", "hostname old-sw\n",
    ).filename


class TestSaveATranslation:
    def test_it_is_stored_listed_and_marked(self, client) -> None:
        resp = _save(client)
        assert resp.status_code == 200, resp.text
        record = resp.json()
        assert (
            record["device_type"], record["host"], record["file_extension"], record["translated_from"],
        ) == ("Cisco", "10.0.0.9", "cfg", "aruba_aoss")
        assert record["schedule_id"] is None and record["device_profile_id"] is None
        assert client.get(f"/api/v1/configs/{record['filename']}").text == "hostname new-sw\n"
        assert _listed(client)[record["filename"]]["translated_from"] == "aruba_aoss"

    def test_it_is_written_under_its_device_type_and_host(self, client, test_settings) -> None:
        """The file is on disk where the store files that device's configs,
        and the list holds it and nothing else
        (moved from the desktop tier, which served the same app)."""
        resp = _save(client, target="aruba_aoscx", source="cisco_iosxe_cli", host="sw1")
        assert resp.status_code == 200, resp.text
        record = resp.json()
        assert (record["device_type"], record["host"], record["translated_from"]) == (
            "ArubaCX", "sw1", "cisco_iosxe_cli",
        )
        written = Path(test_settings.configs_dir) / "ArubaCX" / "sw1" / record["filename"]
        assert written.read_text(encoding="utf-8") == "hostname new-sw\n"
        listed = client.get("/api/v1/configs/")
        assert listed.status_code == 200
        assert [(c["filename"], c["translated_from"]) for c in listed.json()] == [
            (record["filename"], "cisco_iosxe_cli"),
        ]

    def test_a_backup_is_not_marked(self, client) -> None:
        backup = _backup(client)
        assert _listed(client)[backup]["translated_from"] is None

    def test_it_is_compared_with_a_backup_of_the_device(self, client) -> None:
        backup = _backup(client)
        saved = _save(client).json()["filename"]
        resp = client.post("/api/v1/configs/diff", json={"left": backup, "right": saved})
        assert resp.status_code == 200, resp.text

    @pytest.mark.parametrize(("target", "stored_as"), [
        ("mikrotik_routeros", ("MikroTik", "rsc")),
        # Downloaded as .conf; a FortiGate backup is .cfg, and a diff takes one extension.
        ("fortigate_cli", ("Fortigate", "cfg")),
    ])
    def test_each_platform_is_stored_as_its_backups_are(self, client, target, stored_as) -> None:
        record = _save(client, target=target).json()
        assert (record["device_type"], record["file_extension"]) == stored_as

    def test_two_saves_in_one_second_are_two_configs(self, client) -> None:
        first = _save(client).json()["filename"]
        second = _save(client, raw_text="hostname other\n").json()["filename"]
        assert first != second
        assert client.get(f"/api/v1/configs/{first}").text == "hostname new-sw\n"

    def test_the_configs_page_marks_it_and_only_it(self, client) -> None:
        _backup(client)
        _save(client)
        page = client.get("/configs").text
        assert page.count('data-testid="config-translated-badge"') == 1
        assert "Translated from aruba_aoss" in page

    @pytest.mark.parametrize(("field", "value"), [
        ("target", "no_such_adapter"),
        ("source", "no_such_adapter"),
        ("target", "mock"),
        ("host", ""),
        ("host", "a/b"),
        ("host", "..\\x"),
        ("host", "-x"),
        ("host", ".x"),
        ("host", "a_b"),
        ("host", "a b"),
        ("host", "a" * 254),
        ("raw_text", ""),
    ])
    def test_it_is_refused(self, client, field: str, value: str) -> None:
        before = _listed(client)
        resp = _save(client, **{field: value})
        assert resp.status_code == 422, resp.text
        assert _listed(client) == before

    @pytest.mark.parametrize("target", ["cisco_iosxe", "dell_os10"])
    def test_output_with_no_device_type_is_refused_in_words(self, client, target: str) -> None:
        resp = _save(client, target=target)
        assert resp.status_code == 422
        assert "has no device type to be stored under" in resp.json()["detail"]
        assert _listed(client) == {}

    def test_a_failed_write_is_said(self, client, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(*args, **kwargs):
            raise OSError("no space left")

        monkeypatch.setattr(client.app.state.storage, "save", refuse)
        resp = _save(client)
        assert resp.status_code == 500
        assert resp.json() == {"detail": "Failed to write the config to disk."}
