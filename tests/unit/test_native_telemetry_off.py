"""FastAPI's own OpenTelemetry instrumentation is off, on every FastAPI.

Recent FastAPI releases instrument every request with OpenTelemetry
unless the app is built with ``telemetry=...`` saying otherwise, and
``opentelemetry-api`` 1.46.0 broke that instrumentation in FastAPI
0.165.1: every request of a fresh install answered 500.  Netcanon
configures no OpenTelemetry, so it turns the instrumentation off where
FastAPI has the setting (``netcanon.main.native_telemetry_off``) and
passes nothing on a FastAPI that has neither.

The lock file pins a FastAPI with no such setting, and CI installs the
newest one, so each test here holds on both: the keyword is checked
against a stand-in of each shape, and the app this package builds is
checked against whichever FastAPI is installed.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netcanon import main as netcanon_main
from netcanon.config import Settings
from netcanon.main import NO_NATIVE_TELEMETRY, create_app, native_telemetry_off

#: Written out here, not read from the module: what "off" means.
OFF = {"tracing": False, "metrics": False, "logs": False}

INSTALLED_HAS_THE_SETTING = "telemetry" in inspect.signature(FastAPI.__init__).parameters


class _WithTheSetting:
    def __init__(self, *, telemetry: dict | None = None, title: str = "") -> None:
        self.telemetry = telemetry


class _WithoutTheSetting:
    def __init__(self, *, title: str = "") -> None:
        pass


def test_the_setting_turns_every_signal_off() -> None:
    assert NO_NATIVE_TELEMETRY == OFF


def test_a_fastapi_with_the_setting_is_given_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netcanon_main, "FastAPI", _WithTheSetting)
    assert native_telemetry_off() == {"telemetry": OFF}


def test_a_fastapi_without_the_setting_is_given_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netcanon_main, "FastAPI", _WithoutTheSetting)
    assert native_telemetry_off() == {}


def test_the_keyword_is_a_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """A caller that edits what it was given does not edit the next app's.

    No test here skips: the tier's skips are pinned, and a skip that came
    and went with the installed FastAPI would move the count."""
    monkeypatch.setattr(netcanon_main, "FastAPI", _WithTheSetting)
    given = native_telemetry_off()["telemetry"]
    given["logs"] = True
    assert NO_NATIVE_TELEMETRY == OFF


@pytest.fixture()
def app(tmp_path: Path) -> FastAPI:
    (tmp_path / "configs").mkdir()
    return create_app(Settings(configs_dir=tmp_path / "configs", data_dir=tmp_path))


def test_the_app_is_built_with_the_instrumentation_off(app: FastAPI) -> None:
    """On a FastAPI that has the setting, the app holds it, and FastAPI's
    own check says the instrumentation is off; on one that has none,
    there is nothing to hold."""
    telemetry = getattr(app, "_telemetry", None)
    native = getattr(app, "_native_telemetry", None)
    if not INSTALLED_HAS_THE_SETTING:
        assert telemetry is None and native is None
        return
    assert {k: telemetry[k] for k in OFF} == OFF
    assert native.enabled() is False


def test_a_request_is_answered(app: FastAPI) -> None:
    """The defect itself: under FastAPI 0.165.1 and opentelemetry-api
    1.46.0 this answered 500."""
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
