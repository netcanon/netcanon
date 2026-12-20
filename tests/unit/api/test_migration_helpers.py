"""Unit tests for :mod:`netcanon.api.routes._migration_helpers`.

Helpers were extracted out of ``migration.py`` during the
``refactor/god-file-cleanup`` branch.  Previously they were exercised
only indirectly through ``tests/integration/test_migration_api.py``
via TestClient.  These tests cover the helpers directly so failures
land closer to the cause and so refactoring inside the helpers
doesn't require spinning up the FastAPI app.

One test class per public helper.  No TestClient — the helpers are
pure functions (or near-pure: ``get_target_profiles`` reads
``request.app.state``).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from netcanon.api.routes import _migration_helpers
from netcanon.api.routes._migration_helpers import (
    build_codec_info_list,
    get_target_profiles,
    request_has_overrides_or_profile,
    resolve_adapter_or_422,
    resolve_input_text,
    run_translation,
)
from netcanon.migration import limits
from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.models.backup import ConfigRecord
from netcanon.models.migration import MigrationPlanRequest
from netcanon.storage.base import BaseConfigStore

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Storage stubs
# ---------------------------------------------------------------------------


class _DictStore(BaseConfigStore):
    """In-memory store mapping filename -> content; rest of API stubbed."""

    def __init__(self, files: dict[str, str] | None = None) -> None:
        self._files = dict(files or {})

    def save(
        self,
        device_type: str,
        host: str,
        timestamp: datetime,
        extension: str,
        content: str,
        device_profile_id: str | None = None,
        schedule_id: str | None = None,
    ) -> ConfigRecord:  # pragma: no cover - unused
        raise NotImplementedError

    def list_configs(self) -> list[ConfigRecord]:  # pragma: no cover - unused
        raise NotImplementedError

    def get_content(self, filename: str) -> str:
        try:
            return self._files[filename]
        except KeyError as e:
            raise FileNotFoundError(filename) from e

    def delete(self, filename: str) -> None:  # pragma: no cover - unused
        raise NotImplementedError

    def resolve_path(self, filename: str) -> Path:  # pragma: no cover - unused
        raise NotImplementedError


# ---------------------------------------------------------------------------
# resolve_adapter_or_422
# ---------------------------------------------------------------------------


class TestResolveAdapterOr422:
    def test_returns_codec_when_name_known(self):
        codec = resolve_adapter_or_422("mock", side="source")
        assert codec is not None
        assert codec.capabilities.adapter == "mock"

    def test_raises_422_when_name_unknown(self):
        with pytest.raises(HTTPException) as exc_info:
            resolve_adapter_or_422("does_not_exist", side="source")
        assert exc_info.value.status_code == 422

    def test_error_detail_carries_side_label(self):
        """Source vs target side is the user-visible cue for which field
        in the body needs fixing."""
        with pytest.raises(HTTPException) as exc_info:
            resolve_adapter_or_422("does_not_exist", side="target")
        assert "target" in exc_info.value.detail


# ---------------------------------------------------------------------------
# resolve_input_text
# ---------------------------------------------------------------------------


class TestResolveInputText:
    def test_returns_raw_text_when_set(self):
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="hello")
        store = _DictStore()
        assert resolve_input_text(body, store) == "hello"

    def test_returns_stored_content_when_filename_set(self):
        body = MigrationPlanRequest(
            source="mock", target="mock", source_filename="cfg.txt"
        )
        store = _DictStore({"cfg.txt": "stored content"})
        assert resolve_input_text(body, store) == "stored content"

    def test_raises_422_when_neither_set(self):
        body = MigrationPlanRequest(source="mock", target="mock")
        with pytest.raises(HTTPException) as exc_info:
            resolve_input_text(body, _DictStore())
        assert exc_info.value.status_code == 422

    def test_raises_422_when_both_set(self):
        body = MigrationPlanRequest(
            source="mock",
            target="mock",
            raw_text="x",
            source_filename="y",
        )
        with pytest.raises(HTTPException) as exc_info:
            resolve_input_text(body, _DictStore())
        assert exc_info.value.status_code == 422

    def test_raises_404_when_filename_missing(self):
        body = MigrationPlanRequest(
            source="mock", target="mock", source_filename="missing.txt"
        )
        with pytest.raises(HTTPException) as exc_info:
            resolve_input_text(body, _DictStore())
        assert exc_info.value.status_code == 404
        assert "missing.txt" in exc_info.value.detail

    def test_empty_raw_text_returns_empty_string(self):
        """``raw_text=""`` is a valid (empty) input — distinct from ``None``."""
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="")
        # Pydantic treats empty string as "set" → has_text True, has_file False.
        # The helper returns body.raw_text or "" → "".
        assert resolve_input_text(body, _DictStore()) == ""

    def test_raw_text_over_cap_is_rejected(self):
        """Defence-in-depth body cap (review #20): a ``raw_text`` far
        past any real single-device config is rejected at the model
        boundary rather than flowing into the parsers."""
        from pydantic import ValidationError

        too_big = "x" * (10_000_000 + 1)
        with pytest.raises(ValidationError):
            MigrationPlanRequest(
                source="mock", target="mock", raw_text=too_big
            )


# ---------------------------------------------------------------------------
# get_target_profiles
# ---------------------------------------------------------------------------


class TestGetTargetProfiles:
    def test_returns_attribute_when_present(self):
        profile = object()  # opaque sentinel — we only care about identity
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(target_profiles={"k": profile}))
        )
        result = get_target_profiles(request)
        assert result == {"k": profile}

    def test_returns_empty_dict_when_attribute_missing(self):
        """Bare-app fixtures don't run the lifespan loader; helper must
        not raise AttributeError in that case."""
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
        assert get_target_profiles(request) == {}


# ---------------------------------------------------------------------------
# build_codec_info_list
# ---------------------------------------------------------------------------


class TestBuildCodecInfoList:
    def test_returns_one_entry_per_public_codec(self):
        result = build_codec_info_list(vendors={})
        names = [info.name for info in result]
        # Real codecs registered by the import side-effects:
        assert any(n.startswith("cisco") for n in names)
        # The internal ``mock`` reference codec is hidden from the
        # user-facing codec list (run3 mock-codec-exposed-prod) — it is
        # still registered (``list_codecs`` sees it) but build_codec_info_list
        # consumes ``list_public_codecs``, which filters ``hidden`` adapters.
        assert "mock" not in names

    def test_vendor_display_name_resolved_when_vendor_present(self):
        """When the vendors map contains the codec's vendor_id, its
        display_name surfaces on the CodecInfo entry."""
        # Build a fake vendor record exposing display_name.
        fake_vendor = SimpleNamespace(display_name="Fake Vendor Inc.")
        # Use any registered codec — find its vendor_id then plumb the fake.
        result_no_vendors = build_codec_info_list(vendors={})
        first = result_no_vendors[0]
        result_with = build_codec_info_list(
            vendors={first.vendor_id: fake_vendor}
        )
        match = next(i for i in result_with if i.name == first.name)
        assert match.vendor_display_name == "Fake Vendor Inc."

    def test_vendor_display_name_blank_when_vendor_missing(self):
        """Missing vendor entry → empty display_name; never KeyError."""
        result = build_codec_info_list(vendors={})
        assert all(info.vendor_display_name == "" for info in result)

    def test_supported_lossy_unsupported_counts_present(self):
        result = build_codec_info_list(vendors={})
        for info in result:
            assert info.supported_count >= 0
            assert info.lossy_count >= 0
            assert info.unsupported_count >= 0


# ---------------------------------------------------------------------------
# request_has_overrides_or_profile
# ---------------------------------------------------------------------------


class TestRequestHasOverridesOrProfile:
    def test_returns_false_for_plain_body(self):
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="x")
        assert request_has_overrides_or_profile(body) is False

    def test_true_when_port_rename_map_set(self):
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x", port_rename_map={}
        )
        assert request_has_overrides_or_profile(body) is True

    def test_true_when_vlan_rename_map_set(self):
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x", vlan_rename_map={}
        )
        assert request_has_overrides_or_profile(body) is True

    def test_true_when_local_user_rename_map_set(self):
        body = MigrationPlanRequest(
            source="mock",
            target="mock",
            raw_text="x",
            local_user_rename_map={},
        )
        assert request_has_overrides_or_profile(body) is True

    def test_true_when_snmp_community_rename_map_set(self):
        body = MigrationPlanRequest(
            source="mock",
            target="mock",
            raw_text="x",
            snmp_community_rename_map={},
        )
        assert request_has_overrides_or_profile(body) is True

    def test_true_when_snmpv3_user_rename_map_set(self):
        body = MigrationPlanRequest(
            source="mock",
            target="mock",
            raw_text="x",
            snmpv3_user_rename_map={},
        )
        assert request_has_overrides_or_profile(body) is True

    def test_true_when_target_profile_set_alone(self):
        """Target-profile alone (no override map) still routes to the
        rename-aware pipeline so the auto-heuristic runs and the UI
        gets back its diagnostics."""
        body = MigrationPlanRequest(
            source="mock",
            target="mock",
            raw_text="x",
            target_profile="aruba_aoss/2930F-48G-PoEP",
        )
        assert request_has_overrides_or_profile(body) is True

    def test_empty_map_still_counts_as_present(self):
        """An empty ``{}`` is distinct from ``None`` — empty means
        "auto-heuristic only, please" and must still engage the
        rename-aware path."""
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x", port_rename_map={}
        )
        assert request_has_overrides_or_profile(body) is True


# ---------------------------------------------------------------------------
# run_translation
# ---------------------------------------------------------------------------


def _request(config_limits: str | None = None) -> SimpleNamespace:
    """A request made up for a test: an application whose settings
    name *config_limits* (none: the standard ones), and no answer
    kept for it."""
    settings = SimpleNamespace(config_limits=config_limits)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))


class _NoServerPanes:
    """What :func:`server_rename_overrides` returns, with nothing in
    it: the tests of which entry a request reaches leave the server
    panes out, and the panes have a test of their own
    (``test_the_server_panes_run_first_and_are_put_on_the_job``)."""

    transforms: list = []

    @staticmethod
    def attach(job):
        return job


def _no_server_panes(monkeypatch) -> None:
    monkeypatch.setattr(
        _migration_helpers, "server_rename_overrides", lambda *args, **keywords: _NoServerPanes(),
    )


class TestRunTranslation:
    """Which pipeline entry a request reaches, with which port map,
    and under whose limits.  What the entries then do is tested
    with the pipeline; what a handler gets back, in the integration
    tier."""

    @staticmethod
    def _spies(monkeypatch) -> dict[str, list]:
        calls: dict[str, list] = {"checked": [], "models": []}
        _no_server_panes(monkeypatch)

        def checked(source, target, raw_text, **keywords):
            assert keywords.pop("transforms") == []
            calls["checked"].append(keywords)
            return "a job"

        def models(source, target, raw_text, source_inventory, target_inventory, **keywords):
            assert keywords.pop("transforms") == []
            calls["models"].append(keywords)
            return "a paired job"

        monkeypatch.setattr(_migration_helpers, "run_plan_with_checked_names", checked)
        monkeypatch.setattr(_migration_helpers, "run_plan_with_models", models)
        # The codecs here are stand-ins with no vendor; which vendors
        # have a device is asked of the registries in the
        # integration tier.
        monkeypatch.setattr(
            _migration_helpers, "a_device_is_described", lambda request, codec: True,
        )
        return calls

    def test_no_devices_reach_the_checked_entry(self, monkeypatch):
        """Not ``run_plan_with_overrides`` itself, whose status says
        nothing of what the port translator did."""
        calls = self._spies(monkeypatch)
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="x")
        job = run_translation(
            _request(), body, object(), object(), "x",
            vlan_rename_map={1: 2}, force=True,
        )
        assert job == "a job"
        assert calls["checked"] == [
            {
                "port_rename_map": {}, "vlan_rename_map": {1: 2}, "force": True,
                "devices_known": True,
            },
        ]
        assert calls["models"] == []
        assert not hasattr(_migration_helpers, "run_plan_with_overrides")

    def test_one_device_is_checked_too(self, monkeypatch):
        """A target profile on its own is advice for the page: the
        browser sends it on every Apply once one is chosen, nothing
        is paired, and the run is one made by name shape.  It is
        checked like any other such run -- the commonest request the
        page makes must not be the one whose status says less."""
        calls = self._spies(monkeypatch)
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x",
            target_profile="aruba_aoss/2930F-48G-PoEP", target_module="JL083A",
        )
        job = run_translation(_request(), body, object(), object(), "x", force=False)
        assert job == "a job"
        assert calls["checked"] == [
            {"port_rename_map": {}, "force": False, "devices_known": True},
        ]
        assert calls["models"] == []

    def test_the_port_map_is_the_bodys(self, monkeypatch):
        """Whatever a handler passes: a pane that set the body's map
        aside returned a job that no entry could settle there."""
        calls = self._spies(monkeypatch)
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x",
            port_rename_map={"mgmt0": None, "1/A1": "Ethernet49"},
        )
        run_translation(
            _request(), body, object(), object(), "x", port_rename_map={},
        )
        assert calls["checked"] == [
            {"port_rename_map": {"mgmt0": None, "1/A1": "Ethernet49"}, "devices_known": True},
        ]
        # A copy: the pipeline is not handed the request's own dict.
        assert calls["checked"][0]["port_rename_map"] is not body.port_rename_map

    def test_declared_devices_reach_the_pairing(self, monkeypatch):
        calls = self._spies(monkeypatch)
        monkeypatch.setattr(
            _migration_helpers, "resolve_port_inventories",
            lambda request, body, source, target: ("the source", "the target"),
        )
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x", port_rename_map={"49": None},
        )
        job = run_translation(_request(), body, object(), object(), "x", force=False)
        assert job == "a paired job"
        assert calls["models"] == [{"port_rename_map": {"49": None}, "force": False}]
        assert calls["checked"] == []

    @pytest.mark.parametrize(
        ("source", "target", "known"),
        [
            ("described", "described", True),
            ("described", "none", False),
            ("none", "described", False),
            ("none", "none", False),
        ],
    )
    def test_devices_are_offered_where_both_can_be_declared(
        self, monkeypatch, source, target, known,
    ):
        """The sentence of a job with no devices offers the pairing
        only where a device can be declared of each side's vendor:
        an offer needs something to choose."""
        calls = self._spies(monkeypatch)
        asked: list[str] = []

        def described(request, codec):
            asked.append(codec)
            return codec == "described"

        monkeypatch.setattr(_migration_helpers, "a_device_is_described", described)
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="x")
        run_translation(_request(), body, source, target, "x")
        assert calls["checked"] == [{"port_rename_map": {}, "devices_known": known}]
        assert asked[0] == source

    def test_either_entry_runs_in_the_servers_scope(self, monkeypatch):
        """The limits this server is set to and the request's one
        deadline are opened here, round whichever entry the request
        reaches: the entry for a request with no devices is no
        less a parse of a pasted config than the pairing is."""
        under: list[str | None] = []
        _no_server_panes(monkeypatch)

        def entry(*args, **keywords):
            scope = limits._SCOPE.get()
            under.append(scope.limits.name if scope is not None else None)
            return "a job"

        monkeypatch.setattr(_migration_helpers, "run_plan_with_checked_names", entry)
        monkeypatch.setattr(_migration_helpers, "run_plan_with_models", entry)
        monkeypatch.setattr(
            _migration_helpers, "a_device_is_described", lambda request, codec: True,
        )
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="x")
        run_translation(_request("large"), body, object(), object(), "x")
        monkeypatch.setattr(
            _migration_helpers, "resolve_port_inventories",
            lambda request, body, source, target: ("the source", "the target"),
        )
        run_translation(_request("large"), body, object(), object(), "x")
        run_translation(_request(), body, object(), object(), "x")
        assert under == ["large", "large", "standard"]
        assert limits._SCOPE.get() is None

    def test_the_server_panes_run_first_and_are_put_on_the_job(self, monkeypatch):
        """The server panes' transforms go ahead of the caller's own,
        on either entry, and what they did is put on the job the entry
        returns."""
        seen: list[list[str]] = []

        def the_callers(tree):
            seen.append(list(tree.ntp_servers))
            return tree

        def entry(*args, **keywords):
            tree = CanonicalIntent(ntp_servers=["192.0.2.1", "192.0.2.2"])
            for fn in keywords["transforms"]:
                tree = fn(tree)
            return SimpleNamespace(warnings=[])

        monkeypatch.setattr(_migration_helpers, "run_plan_with_checked_names", entry)
        monkeypatch.setattr(_migration_helpers, "run_plan_with_models", entry)
        monkeypatch.setattr(
            _migration_helpers, "a_device_is_described", lambda request, codec: True,
        )
        body = MigrationPlanRequest(source="mock", target="mock", raw_text="x")
        jobs = [run_translation(
            _request(), body, object(), object(), "x",
            ntp_server_rename_map={"192.0.2.1": "ntp.example.net"}, transforms=[the_callers],
        )]
        monkeypatch.setattr(
            _migration_helpers, "resolve_port_inventories",
            lambda request, body, source, target: ("the source", "the target"),
        )
        jobs.append(run_translation(
            _request(), body, object(), object(), "x",
            ntp_server_rename_map={"192.0.2.1": "ntp.example.net"}, transforms=[the_callers],
        ))
        assert seen == [["ntp.example.net", "192.0.2.2"]] * 2
        for job in jobs:
            assert job.source_ntp_servers == ["192.0.2.1", "192.0.2.2"]
            assert job.ntp_server_renames == {"192.0.2.1": "ntp.example.net"}
            assert job.source_dns_servers == []

    @pytest.mark.parametrize("declared", [False, True])
    def test_no_turn_is_a_refused_job_either_way(self, monkeypatch, declared):
        """A request that did not get its turn was refused where the
        scope is opened, before either entry: a ``failed`` job with
        ``refusal`` set, as a refusal inside a stage is."""
        calls = self._spies(monkeypatch)
        if declared:
            monkeypatch.setattr(
                _migration_helpers, "resolve_port_inventories",
                lambda request, body, source, target: ("the source", "the target"),
            )

        @contextmanager
        def no_turn(*args, **keywords):
            raise limits._busy(limits.SMALL, 4, None)
            yield

        monkeypatch.setattr(_migration_helpers, "server_scope", no_turn)
        body = MigrationPlanRequest(
            source="mock", target="mock", raw_text="x", port_rename_map={"49": None},
        )
        codec = SimpleNamespace(name="mock")
        job = run_translation(_request("small"), body, codec, codec, "x")
        assert calls == {"checked": [], "models": []}
        assert job.status.value == "failed" and job.rendered is None
        assert job.refusal is not None and job.refusal.limit == "at_once"
        assert job.error.startswith("refused: the server works on one config at a time")
        # Nothing was asked about the port names of a job that never ran.
        assert (job.fused_ports, job.unresolved_ports, job.untranslated_ports) == ({}, [], [])
