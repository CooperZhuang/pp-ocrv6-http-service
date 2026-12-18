"""升级后发票样本验证：multipart 请求、响应判定与主流程（stub HTTP，不依赖真实模型）。"""

from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "post_upgrade_invoice.png"

_SPEC = importlib.util.spec_from_file_location(
    "start_and_verify", ROOT / "bin" / "start_and_verify.py"
)
assert _SPEC and _SPEC.loader
start_and_verify = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(start_and_verify)


def _stub_server(payload: dict):
    captured: dict[str, object] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            captured["path"] = self.path
            captured["headers"] = dict(self.headers.items())
            captured["body"] = body
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):  # noqa: A002, ARG002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, captured


def test_build_multipart_contains_file_field_and_file_bytes():
    body, content_type = start_and_verify.build_multipart("files", "a.png", b"\x89PNG-test")
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=", 1)[1]
    assert body.startswith(f"--{boundary}\r\n".encode())
    assert b'name="files"; filename="a.png"' in body
    assert b"Content-Type: image/png" in body
    assert b"\x89PNG-test" in body
    assert body.endswith(f"\r\n--{boundary}--\r\n".encode())


def test_validate_ocr_payload_accepts_real_invoice_text_and_rejects_bad_shapes():
    good = {"results": [{"ok": True, "pages": [{"texts": ["电子发票", "发票号码：123"]}]}]}
    ok, detail, texts = start_and_verify.validate_ocr_payload(good)
    assert ok is True
    assert "lines=2" in detail
    assert texts == ["电子发票", "发票号码：123"]

    for bad in (
        None,
        {},
        {"results": []},
        {"results": [{"ok": False, "error": "boom"}]},
        {"results": [{"ok": True, "pages": []}]},
        {"results": [{"ok": True, "pages": [{"texts": ["hello"]}]}]},
    ):
        assert start_and_verify.validate_ocr_payload(bad)[0] is False, bad


def test_main_posts_invoice_sample_as_files_multipart_and_writes_result(tmp_path, capsys):
    payload = {
        "results": [{"ok": True, "pages": [{"texts": ["电子发票", "购买方名称：示例科技"]}]}]
    }
    server, thread, captured = _stub_server(payload)
    try:
        config = tmp_path / "config.json"
        config.write_text(
            json.dumps({"host": "127.0.0.1", "port": server.server_address[1]}), encoding="utf-8"
        )
        result_path = tmp_path / "smoke.json"
        rc = start_and_verify.main(
            [
                "--skip-start",
                "--config",
                str(config),
                "--sample",
                str(SAMPLE),
                "--result",
                str(result_path),
                "--timeout",
                "10",
            ]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert rc == 0
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["ok"] is True
    assert result["line_count"] == 2
    assert "发票" in result["recognized"]
    assert (
        result["sample_sha256"] == start_and_verify.hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    )
    assert captured["path"] == "/ocr"
    assert captured["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
    body = captured["body"]
    assert isinstance(body, bytes)
    assert b'name="files"; filename="post_upgrade_invoice.png"' in body
    assert SAMPLE.read_bytes() in body
    assert "[ok] OCR 样本识别通过" in capsys.readouterr().out


def test_main_returns_nonzero_and_writes_reason_when_ocr_fails(tmp_path):
    payload = {"results": [{"ok": False, "error": "boom"}]}
    server, thread, _ = _stub_server(payload)
    try:
        config = tmp_path / "config.json"
        config.write_text(
            json.dumps({"host": "127.0.0.1", "port": server.server_address[1]}), encoding="utf-8"
        )
        result_path = tmp_path / "smoke.json"
        rc = start_and_verify.main(
            [
                "--skip-start",
                "--config",
                str(config),
                "--sample",
                str(SAMPLE),
                "--result",
                str(result_path),
                "--timeout",
                "10",
            ]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert rc == 1
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["ok"] is False
    assert "boom" in result["error"]


def test_main_ensures_service_before_calling_ocr(tmp_path, monkeypatch):
    calls: list[object] = []

    def fake_ensure(argv):
        calls.append(["ensure", *argv])
        return 0

    def fake_post(endpoint, sample_path, *, timeout):
        calls.append(["ocr", endpoint, Path(sample_path).name, timeout])
        return {"results": [{"ok": True, "pages": [{"texts": ["电子发票"]}]}]}

    monkeypatch.setattr(start_and_verify.ensure_running, "main", fake_ensure)
    monkeypatch.setattr(start_and_verify, "post_ocr", fake_post)

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"host": "127.0.0.1", "port": 18099}), encoding="utf-8")
    result_path = tmp_path / "smoke.json"
    rc = start_and_verify.main(
        [
            "--config",
            str(config),
            "--sample",
            str(SAMPLE),
            "--result",
            str(result_path),
            "--wait",
            "3",
            "--timeout",
            "12",
        ]
    )

    assert rc == 0
    assert calls[0][:3] == ["ensure", "--config", str(config)]
    assert calls[0][-2:] == ["--wait", "3.0"]
    assert calls[1] == ["ocr", "http://127.0.0.1:18099", SAMPLE.name, 12.0]


def test_main_stops_when_service_cannot_start(tmp_path, monkeypatch):
    monkeypatch.setattr(start_and_verify.ensure_running, "main", lambda argv: 1)
    monkeypatch.setattr(
        start_and_verify,
        "post_ocr",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no ocr")),
    )

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"host": "127.0.0.1", "port": 18099}), encoding="utf-8")
    result_path = tmp_path / "smoke.json"
    rc = start_and_verify.main(
        [
            "--config",
            str(config),
            "--sample",
            str(SAMPLE),
            "--result",
            str(result_path),
            "--wait",
            "0",
        ]
    )

    assert rc == 1
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["ok"] is False
    assert "ensure_running exit 1" in result["error"]
