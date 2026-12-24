"""
Integration tests for ``/api/v1/configs/`` endpoints.

Tests cover the full config lifecycle:
list (empty) → backup creates a file → list (populated) → get content → delete.

Also covers ``POST /{filename}/open`` (open-in-editor endpoint) and
``POST /prune`` (delete what a retention rule does not keep).
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from netcanon.config import Settings

pytestmark = pytest.mark.integration


def _seed_config(client, host: str = "192.168.1.1") -> str:
    """Run a backup job and return the saved filename.

    The POST always returns ``status: pending`` (the job runs in the
    background on a dedicated executor, #27).  With the auto-waiting ``client``
    fixture the POST blocks until the job is terminal, so the config file has
    landed and the GET below reads the completed state.
    """
    post_resp = client.post(
        "/api/v1/backups",
        json={
            "devices": [
                {
                    "type_key": "Cisco",
                    "host": host,
                    "credentials": {
                        "username": "admin",
                        "password": "testpass",
                    },
                }
            ]
        },
    )
    assert post_resp.status_code == 202
    job_id = post_resp.json()["id"]
    job = client.get(f"/api/v1/backups/{job_id}").json()
    assert job["status"] == "completed", f"Expected completed, got {job['status']}"
    result = job["results"][0]
    assert result["status"] == "success"
    return result["config_record"]["filename"]


class TestListConfigs:
    def test_empty_store_returns_200(self, client):
        resp = client.get("/api/v1/configs/")
        assert resp.status_code == 200

    def test_empty_store_returns_empty_list(self, client):
        resp = client.get("/api/v1/configs/")
        assert resp.json() == []

    def test_after_backup_config_appears(self, client):
        _seed_config(client)
        resp = client.get("/api/v1/configs/")
        assert len(resp.json()) == 1

    def test_config_metadata_fields(self, client):
        _seed_config(client)
        resp = client.get("/api/v1/configs/")
        cfg = resp.json()[0]
        assert cfg["device_type"] == "Cisco"
        assert cfg["host"] == "192.168.1.1"
        assert "filename" in cfg
        assert "size_bytes" in cfg
        assert "timestamp" in cfg

    def test_multiple_backups_all_listed(self, client):
        _seed_config(client, "1.1.1.1")
        _seed_config(client, "2.2.2.2")
        resp = client.get("/api/v1/configs/")
        assert len(resp.json()) == 2

    def test_list_sorted_newest_first(self, client):
        _seed_config(client, "1.1.1.1")
        _seed_config(client, "2.2.2.2")
        resp = client.get("/api/v1/configs/")
        items = resp.json()
        ts = [item["timestamp"] for item in items]
        assert ts == sorted(ts, reverse=True)


class TestGetConfig:
    def test_get_existing_config_returns_200(self, client):
        filename = _seed_config(client)
        resp = client.get(f"/api/v1/configs/{filename}")
        assert resp.status_code == 200

    def test_get_existing_config_returns_text(self, client):
        filename = _seed_config(client)
        resp = client.get(f"/api/v1/configs/{filename}")
        # FakeCollector returns CISCO_FAKE_OUTPUT
        assert "hostname" in resp.text or "version" in resp.text

    def test_get_nonexistent_config_returns_404(self, client):
        resp = client.get("/api/v1/configs/nonexistent.cfg")
        assert resp.status_code == 404

    def test_get_404_detail_mentions_filename(self, client):
        resp = client.get("/api/v1/configs/ghost.cfg")
        assert "ghost.cfg" in resp.json()["detail"]


class TestDeleteConfig:
    def test_delete_returns_204(self, client):
        filename = _seed_config(client)
        resp = client.delete(f"/api/v1/configs/{filename}")
        assert resp.status_code == 204

    def test_delete_removes_from_list(self, client):
        filename = _seed_config(client)
        client.delete(f"/api/v1/configs/{filename}")
        resp = client.get("/api/v1/configs/")
        assert resp.json() == []

    def test_delete_nonexistent_returns_404(self, client):
        resp = client.delete("/api/v1/configs/ghost.cfg")
        assert resp.status_code == 404

    def test_delete_then_get_returns_404(self, client):
        filename = _seed_config(client)
        client.delete(f"/api/v1/configs/{filename}")
        resp = client.get(f"/api/v1/configs/{filename}")
        assert resp.status_code == 404

    def test_delete_only_removes_target(self, client):
        fn1 = _seed_config(client, "1.1.1.1")
        _seed_config(client, "2.2.2.2")
        client.delete(f"/api/v1/configs/{fn1}")
        remaining = client.get("/api/v1/configs/").json()
        assert len(remaining) == 1
        assert remaining[0]["host"] == "2.2.2.2"


def _stored(client, host: str, days_ago: int, profile: str | None = None) -> str:
    """Save a config of *host* dated *days_ago* days back; its filename."""
    record = client.app.state.storage.save(
        "Cisco", host, datetime.now(UTC) - timedelta(days=days_ago), "cfg",
        f"hostname {host}\n", device_profile_id=profile,
    )
    return record.filename


def _listed(client) -> set[str]:
    return {c["filename"] for c in client.get("/api/v1/configs/").json()}


class TestPruneConfigs:
    """Tests for ``POST /api/v1/configs/prune``."""

    def test_a_dry_run_lists_and_deletes_nothing(self, client):
        names = [_stored(client, "1.1.1.1", d) for d in (0, 1, 2)]
        resp = client.post("/api/v1/configs/prune", json={"keep_newest": 1})
        assert resp.status_code == 200
        body = resp.json()
        assert body["dry_run"] is True
        assert body["selected"] == names[1:]
        assert body["deleted"] == []
        assert body["kept"] == 1
        assert _listed(client) == set(names)

    def test_a_real_run_deletes_what_it_selected(self, client):
        names = [_stored(client, "1.1.1.1", d) for d in (0, 1, 2)]
        other = _stored(client, "2.2.2.2", 30)
        resp = client.post(
            "/api/v1/configs/prune", json={"keep_newest": 1, "dry_run": False},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["dry_run"] is False
        assert body["deleted"] == names[1:]
        assert body["missing"] == [] and body["failed"] == []
        assert _listed(client) == {names[0], other}

    def test_keep_days_and_the_newest_of_each_device(self, client):
        recent = _stored(client, "1.1.1.1", 0)
        old = _stored(client, "1.1.1.1", 20)
        only = _stored(client, "2.2.2.2", 50)
        body = client.post(
            "/api/v1/configs/prune", json={"keep_days": 7, "dry_run": False},
        ).json()
        assert body["deleted"] == [old]
        assert _listed(client) == {recent, only}

    def test_a_host_narrows_the_rule(self, client):
        a = [_stored(client, "1.1.1.1", d) for d in (0, 1)]
        b = [_stored(client, "2.2.2.2", d) for d in (0, 1)]
        body = client.post(
            "/api/v1/configs/prune",
            json={"keep_newest": 1, "host": "2.2.2.2", "dry_run": False},
        ).json()
        assert body["deleted"] == [b[1]]
        assert _listed(client) == {a[0], a[1], b[0]}

    def test_the_sidecar_goes_with_its_config(self, client, test_settings):
        keep = _stored(client, "1.1.1.1", 0, profile="11111111-1111-4111-8111-111111111111")
        gone = _stored(client, "1.1.1.1", 1, profile="11111111-1111-4111-8111-111111111111")
        client.post("/api/v1/configs/prune", json={"keep_newest": 1, "dry_run": False})
        sidecars = {p.name for p in Path(test_settings.configs_dir).rglob("*.meta.json")}
        assert sidecars == {f"{keep}.meta.json"}
        assert gone not in _listed(client)

    def test_a_rule_that_keeps_nothing_named_is_refused(self, client):
        _stored(client, "1.1.1.1", 3)
        resp = client.post("/api/v1/configs/prune", json={"dry_run": False})
        assert resp.status_code == 422
        assert "keep_newest, keep_days or both" in resp.text
        assert len(_listed(client)) == 1

    def test_out_of_range_values_are_refused(self, client):
        for body in ({"keep_newest": 0}, {"keep_days": -1}, {"keep_newest": 1, "host": ""}):
            assert client.post("/api/v1/configs/prune", json=body).status_code == 422


class TestOpenConfig:
    """Tests for ``POST /api/v1/configs/{filename}/open``."""

    @pytest.fixture()
    def open_client(self, sample_definitions_dir: Path, tmp_path: Path):
        """TestClient with ``open_in_editor=True`` and SSH mocked out."""
        from unittest.mock import patch

        from netcanon.main import create_app
        from tests.conftest import CISCO_FAKE_OUTPUT, FakeCollector

        # #27: seeding a config POSTs a backup that now runs async on a
        # dedicated executor, so use the auto-waiting client (aliased to
        # TestClient) — it blocks until the seed job finishes and the config
        # file has landed.
        from tests.conftest import AutoWaitTestClient as TestClient

        settings = Settings(
            definitions_dir=sample_definitions_dir,
            configs_dir=tmp_path / "configs",
            open_in_editor=True,
        )
        app = create_app(settings)
        fake = FakeCollector(output=CISCO_FAKE_OUTPUT)
        with patch(
            "netcanon.api.routes.backups.get_collector", return_value=fake
        ), TestClient(app, raise_server_exceptions=True) as c:
            yield c

    def test_open_returns_403_when_disabled(self, client):
        """Default ``test_settings`` has ``open_in_editor=False``."""
        filename = _seed_config(client)
        resp = client.post(f"/api/v1/configs/{filename}/open")
        assert resp.status_code == 403

    def test_open_returns_404_for_missing_file(self, open_client):
        # No patch needed — endpoint returns 404 before any platform-specific
        # open call.  os.startfile is Windows-only and would AttributeError
        # on Linux CI runners if mocked unconditionally.
        resp = open_client.post("/api/v1/configs/ghost.cfg/open")
        assert resp.status_code == 404

    @pytest.mark.skipif(
        sys.platform != "win32",
        reason="os.startfile is the Windows-only path; Linux uses xdg-open and "
               "macOS uses 'open' via subprocess.  Cross-platform coverage of "
               "the success path lives in the desktop-tier tests where the "
               "subprocess.run mock pattern is shared.",
    )
    def test_open_returns_204_on_success(self, open_client):
        filename = _seed_config(open_client)
        with patch("os.startfile") as mock_sf:
            resp = open_client.post(f"/api/v1/configs/{filename}/open")
        assert resp.status_code == 204
        mock_sf.assert_called_once()

    @pytest.mark.skipif(
        sys.platform != "win32",
        reason="Asserts os.startfile call args; Windows-specific path.",
    )
    def test_open_passes_correct_path_to_startfile(self, open_client):
        filename = _seed_config(open_client)
        with patch("os.startfile") as mock_sf:
            open_client.post(f"/api/v1/configs/{filename}/open")
        called_path = mock_sf.call_args[0][0]
        assert filename in called_path

    @pytest.mark.skipif(
        sys.platform != "win32",
        reason="Mocks os.startfile to raise; Windows-specific path.",
    )
    def test_open_returns_500_when_startfile_raises(self, open_client):
        """500 response is operator-readable + does NOT leak raw OS error text.

        Pre-Phase-3 the response detail was f"Could not open file: {exc}"
        which echoed the raw OSError string (e.g. "access denied", or
        worse, a Windows path containing the server's filesystem layout)
        to the HTTP client.  The underlying exception is now suppressed
        from the response (still logged server-side with exc_info=True);
        the operator sees a generic "check server log" message naming
        the file that failed.
        """
        filename = _seed_config(open_client)
        with patch("os.startfile", side_effect=OSError("access denied")):
            resp = open_client.post(f"/api/v1/configs/{filename}/open")
        assert resp.status_code == 500
        detail = resp.json()["detail"]
        assert filename in detail
        assert "server log" in detail.lower()
        # Privacy fix — raw exception text must NOT leak through.
        assert "access denied" not in detail

    def test_open_returns_501_when_helper_missing(self, open_client):
        """A missing OS launcher (``xdg-open`` / ``open`` / ``os.startfile``)
        is a platform capability gap, not a server fault: 501, not the generic
        500 (review #47a).  Patches both launcher paths so it runs on any host.
        """
        filename = _seed_config(open_client)
        with patch(
            "subprocess.run", side_effect=FileNotFoundError("xdg-open")
        ), patch(
            "os.startfile", create=True, side_effect=FileNotFoundError("startfile")
        ):
            resp = open_client.post(f"/api/v1/configs/{filename}/open")
        assert resp.status_code == 501

    def test_open_rejects_disallowed_extension(self, open_client):
        """Executable and other non-config extensions must return 400."""
        # No patch needed — extension whitelist rejects with 400 before
        # any platform-specific open call is made.
        resp = open_client.post("/api/v1/configs/malware.exe/open")
        assert resp.status_code == 400

    def test_open_rejects_zip_extension(self, open_client):
        # Same — 400 returned before reaching the platform branch.
        resp = open_client.post("/api/v1/configs/archive.zip/open")
        assert resp.status_code == 400


class TestPathTraversal:
    """GET and DELETE must not expose files outside the storage directory."""

    def test_get_dotdot_returns_404(self, client):
        resp = client.get("/api/v1/configs/../../etc/passwd")
        assert resp.status_code == 404

    def test_get_dotdot_cfg_returns_404(self, client):
        """Even a .cfg suffix on a traversal path must be rejected."""
        resp = client.get("/api/v1/configs/../../etc/shadow.cfg")
        assert resp.status_code == 404

    def test_delete_dotdot_returns_404(self, client):
        resp = client.delete("/api/v1/configs/../../etc/passwd")
        assert resp.status_code == 404

    def test_get_absolute_path_returns_404(self, client):
        resp = client.get("/api/v1/configs//etc/passwd")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/v1/configs/diff  (Tier 1 — textual line diff)
# ---------------------------------------------------------------------------


def _seed_config_of_type(client, type_key: str, host: str) -> str:
    """Same as ``_seed_config`` but parametrised on ``type_key``."""
    post_resp = client.post(
        "/api/v1/backups",
        json={
            "devices": [
                {
                    "type_key": type_key,
                    "host": host,
                    "credentials": {"username": "admin", "password": "pw"},
                }
            ]
        },
    )
    assert post_resp.status_code == 202
    job = client.get(f"/api/v1/backups/{post_resp.json()['id']}").json()
    assert job["status"] == "completed"
    return job["results"][0]["config_record"]["filename"]


class TestDiffCompatibility:
    """The API must refuse textually-diffing configs with different type_key
    or file_extension unless the caller explicitly passes ``force=true``."""

    def test_same_type_returns_200(self, client):
        a = _seed_config_of_type(client, "Cisco", "1.1.1.1")
        b = _seed_config_of_type(client, "Cisco", "2.2.2.2")
        resp = client.post(
            "/api/v1/configs/diff", json={"left": a, "right": b}
        )
        assert resp.status_code == 200
        report = resp.json()
        assert report["compatibility"]["severity"] == "ok"
        assert report["compatibility"]["compatible"] is True

    def test_cross_vendor_without_force_returns_422(self, client):
        cisco = _seed_config_of_type(client, "Cisco", "10.2.2.1")
        opn = _seed_config_of_type(client, "OPNsense", "10.2.2.2")
        resp = client.post(
            "/api/v1/configs/diff", json={"left": cisco, "right": opn}
        )
        assert resp.status_code == 422
        body = resp.json()
        # Fastapi nests custom dicts under "detail"; verify the reasons surfaced.
        detail = body["detail"]
        assert isinstance(detail, dict)
        reasons = detail["reasons"]
        assert any("type_key" in r for r in reasons)
        assert any("file_extension" in r for r in reasons)

    def test_cross_vendor_with_force_returns_200_with_block_banner(self, client):
        cisco = _seed_config_of_type(client, "Cisco", "10.3.3.1")
        opn = _seed_config_of_type(client, "OPNsense", "10.3.3.2")
        resp = client.post(
            "/api/v1/configs/diff",
            json={"left": cisco, "right": opn, "force": True},
        )
        assert resp.status_code == 200
        compat = resp.json()["compatibility"]
        assert compat["severity"] == "block"
        assert compat["compatible"] is False
        # Force override is remembered so the UI can show a red banner.
        assert any("force=true" in r for r in compat["reasons"])

    def test_left_missing_returns_404(self, client):
        b = _seed_config_of_type(client, "Cisco", "10.4.4.1")
        resp = client.post(
            "/api/v1/configs/diff",
            json={
                "left": "Cisco_0-0-0-0_20000101_000000.cfg",
                "right": b,
            },
        )
        assert resp.status_code == 404

    def test_right_missing_returns_404(self, client):
        a = _seed_config_of_type(client, "Cisco", "10.4.4.2")
        resp = client.post(
            "/api/v1/configs/diff",
            json={
                "left": a,
                "right": "Cisco_0-0-0-0_20000101_000000.cfg",
            },
        )
        assert resp.status_code == 404

    def test_diff_deleted_mid_read_returns_404_not_500(self, client, monkeypatch):
        """CONC-9 (2026-07-03 review): a config deleted between the
        list_configs() resolution and the get_content() read (TOCTOU) must
        surface as 404, not a raw FileNotFoundError → 500."""
        a = _seed_config_of_type(client, "Cisco", "10.9.9.1")
        b = _seed_config_of_type(client, "Cisco", "10.9.9.2")

        def _deleted(filename):
            raise FileNotFoundError(filename)

        monkeypatch.setattr(client.app.state.storage, "get_content", _deleted)
        resp = client.post(
            "/api/v1/configs/diff", json={"left": a, "right": b},
        )
        assert resp.status_code == 404


class TestDiffEfficiency:
    """blind-audit 276eaeb T0-5: a two-sided diff resolves both records from
    a SINGLE storage walk, not one ``list_configs()`` per side (the route
    used to call ``_resolve_record`` — which re-listed the store — once for
    left and once for right)."""

    def test_diff_lists_store_once(self, client):
        a = _seed_config_of_type(client, "Cisco", "10.6.6.1")
        b = _seed_config_of_type(client, "Cisco", "10.6.6.2")
        storage = client.app.state.storage
        with patch.object(
            storage, "list_configs", wraps=storage.list_configs
        ) as spy:
            resp = client.post(
                "/api/v1/configs/diff", json={"left": a, "right": b}
            )
        assert resp.status_code == 200
        assert spy.call_count == 1, (
            f"diff walked the store {spy.call_count}x; expected 1 "
            "(build the {filename: record} index once)"
        )

    def test_diff_404_also_lists_store_once(self, client):
        """The single-walk holds on the not-found path too (left resolves,
        right 404s) — the index is built before either lookup."""
        a = _seed_config_of_type(client, "Cisco", "10.6.6.3")
        storage = client.app.state.storage
        with patch.object(
            storage, "list_configs", wraps=storage.list_configs
        ) as spy:
            resp = client.post(
                "/api/v1/configs/diff",
                json={"left": a, "right": "Cisco_0-0-0-0_20000101_000000.cfg"},
            )
        assert resp.status_code == 404
        assert spy.call_count == 1


class TestDiffContextFold:
    """audit 276eaeb #18: opt-in `context` collapses cold equal runs out of
    the JSON diff payload, so two large near-identical configs don't
    serialise tens of thousands of unchanged lines.  Default (no `context`)
    is the full report, unchanged."""

    def _seed_pair(self, client):
        """Two diff-compatible Cisco configs sharing a long common block
        with a single differing line in the middle — enough cold equal
        runs to fold."""
        from datetime import UTC, datetime

        storage = client.app.state.storage
        common = "\n".join(f"line{i}" for i in range(100))
        left = f"{common}\nCHANGED-LEFT\n{common}\n"
        right = f"{common}\nCHANGED-RIGHT\n{common}\n"
        rec_l = storage.save(
            device_type="Cisco", host="10.7.7.1",
            timestamp=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
            extension="cfg", content=left, device_profile_id=None,
        )
        rec_r = storage.save(
            device_type="Cisco", host="10.7.7.2",
            timestamp=datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC),
            extension="cfg", content=right, device_profile_id=None,
        )
        return rec_l.filename, rec_r.filename

    def test_context_omitted_returns_full_report(self, client):
        left, right = self._seed_pair(client)
        report = client.post(
            "/api/v1/configs/diff", json={"left": left, "right": right}
        ).json()
        # No fold requested → no `collapsed` key, every line present.
        assert "collapsed" not in report["stats"]
        assert len(report["lines"]) > 150  # ~200 equal + the change rows

    def test_context_folds_cold_equal_runs(self, client):
        left, right = self._seed_pair(client)
        full = client.post(
            "/api/v1/configs/diff", json={"left": left, "right": right}
        ).json()
        folded = client.post(
            "/api/v1/configs/diff",
            json={"left": left, "right": right, "context": 3},
        ).json()

        assert folded["stats"]["collapsed"] > 0
        assert len(folded["lines"]) < len(full["lines"])
        # The `equal` stat still reflects the FULL diff, not the folded view.
        assert folded["stats"]["equal"] == full["stats"]["equal"]
        # Invariant: nothing is lost — visible + collapsed == full line count.
        assert (
            len(folded["lines"]) + folded["stats"]["collapsed"]
            == len(full["lines"])
        )
        # The actual change survives the fold (it is never cold).
        texts = [line["text"] for line in folded["lines"]]
        assert "CHANGED-LEFT" in texts
        assert "CHANGED-RIGHT" in texts

    def test_large_context_collapses_nothing(self, client):
        left, right = self._seed_pair(client)
        full = client.post(
            "/api/v1/configs/diff", json={"left": left, "right": right}
        ).json()
        folded = client.post(
            "/api/v1/configs/diff",
            json={"left": left, "right": right, "context": 10_000},
        ).json()
        # Context wider than the file → nothing is cold.
        assert folded["stats"]["collapsed"] == 0
        assert len(folded["lines"]) == len(full["lines"])

    def test_negative_context_rejected_422(self, client):
        left, right = self._seed_pair(client)
        resp = client.post(
            "/api/v1/configs/diff",
            json={"left": left, "right": right, "context": -1},
        )
        assert resp.status_code == 422


class TestDiffOutput:
    """Structural checks on the diff body — stats, line kinds, numbers."""

    def test_same_file_diff_has_all_equal_lines(self, client):
        a = _seed_config_of_type(client, "Cisco", "10.5.5.1")
        resp = client.post(
            "/api/v1/configs/diff", json={"left": a, "right": a}
        )
        assert resp.status_code == 200
        report = resp.json()
        assert report["stats"]["added"] == 0
        assert report["stats"]["removed"] == 0
        assert report["stats"]["equal"] > 0
        assert all(line["kind"] == "equal" for line in report["lines"])

    def test_equal_lines_have_both_line_numbers(self, client):
        a = _seed_config_of_type(client, "Cisco", "10.5.5.2")
        resp = client.post(
            "/api/v1/configs/diff", json={"left": a, "right": a}
        )
        for line in resp.json()["lines"]:
            assert line["left_no"] is not None
            assert line["right_no"] is not None

    def test_diff_line_numbers_monotonic(self, client):
        """For any add/equal line the right_no strictly increases;
        for any remove/equal line the left_no strictly increases."""
        a = _seed_config_of_type(client, "Cisco", "10.5.5.3")
        resp = client.post(
            "/api/v1/configs/diff", json={"left": a, "right": a}
        )
        lines = resp.json()["lines"]
        lefts = [L["left_no"] for L in lines if L["left_no"] is not None]
        rights = [L["right_no"] for L in lines if L["right_no"] is not None]
        assert lefts == sorted(lefts)
        assert rights == sorted(rights)
