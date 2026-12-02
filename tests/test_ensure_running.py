"""ensure_running 幂等启动器的单元测试（不启动真实服务）。"""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("ensure_running", ROOT / "bin" / "ensure_running.py")
assert _SPEC and _SPEC.loader
ensure_running = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ensure_running)


def test_already_running_does_not_start():
    started = []

    def probe(_endpoint):
        return True

    ok = ensure_running.ensure(
        "http://127.0.0.1:18010",
        start=lambda: started.append(1),
        probe_fn=probe,
        wait_s=1,
        sleep=lambda _s: None,
    )
    assert ok is True
    assert started == []


def test_starts_when_down_and_waits_until_ready():
    started = []
    responses = iter([False, False, True])

    def probe(_endpoint):
        return next(responses)

    ok = ensure_running.ensure(
        "http://127.0.0.1:18010",
        start=lambda: started.append(1),
        probe_fn=probe,
        wait_s=10,
        sleep=lambda _s: None,
    )
    assert ok is True
    assert started == [1]


def test_start_failure_returns_false():
    ok = ensure_running.ensure(
        "http://127.0.0.1:18010",
        start=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        probe_fn=lambda _endpoint: False,
        wait_s=1,
        sleep=lambda _s: None,
    )
    assert ok is False


def test_still_down_after_timeout_returns_false():
    ok = ensure_running.ensure(
        "http://127.0.0.1:18010",
        start=lambda: None,
        probe_fn=lambda _endpoint: False,
        wait_s=0,
        sleep=lambda _s: None,
    )
    assert ok is False


def test_endpoint_from_config(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"host": "127.0.0.1", "port": 18011}), encoding="utf-8")
    assert ensure_running.endpoint_from_config(config) == "http://127.0.0.1:18011"


def test_endpoint_from_config_defaults_and_errors(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({}), encoding="utf-8")
    assert ensure_running.endpoint_from_config(config) == "http://127.0.0.1:18010"

    with pytest.raises(ValueError):
        ensure_running.endpoint_from_config(tmp_path / "missing.json")
