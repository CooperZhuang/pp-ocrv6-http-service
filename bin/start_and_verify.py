#!/usr/bin/env python
"""启动后验收：先确保 OCR 服务在运行，再用随包发票样本调用 /ocr 做一次真实识别。

Stage 4（start_app.ps1 → launch_app.py）把本脚本当作 start_script 调用：
  1. 调 ensure_running.main()（幂等：已在跑就不动，没跑就拉起并等 /health 就绪）；
  2. 用 samples/post_upgrade_invoice.png 作为 multipart 字段 `files` 调 POST /ocr；
  3. HTTP 200、results[0].ok=true 且识别文本含「发票」才退出 0，否则退出 1。

只用标准库；结果打印到 stdout（进 stage4-start.log.txt / 回传 transcript），
并写 log/post_upgrade_smoke.json 便于回传件核对。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
for _entry in (ROOT, BIN_DIR):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import ensure_running  # noqa: E402

DEFAULT_CONFIG = ROOT / "config.json"
DEFAULT_SAMPLE = ROOT / "samples" / "post_upgrade_invoice.png"
DEFAULT_RESULT = ROOT / "log" / "post_upgrade_smoke.json"
DEFAULT_WAIT_S = 90.0
DEFAULT_TIMEOUT_S = 240.0


def build_multipart(field_name: str, filename: str, content: bytes) -> tuple[bytes, str]:
    """构造单个文件字段的 multipart/form-data body，返回 (body, Content-Type)。"""
    boundary = f"----PPOCRv6Smoke{uuid.uuid4().hex}"
    safe_name = Path(filename).name.replace('"', "_")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode("ascii")
    return head + content + tail, f"multipart/form-data; boundary={boundary}"


def post_ocr(
    endpoint: str,
    sample_path: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> dict:
    """把样本作为 files 字段 POST 到 <endpoint>/ocr，返回解析后的 JSON。"""
    sample = Path(sample_path)
    body, content_type = build_multipart("files", sample.name, sample.read_bytes())
    request = urllib.request.Request(
        endpoint.rstrip("/") + "/ocr",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 0))
            raw = response.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read()[:500]
        finally:
            exc.close()
        raise RuntimeError(f"/ocr HTTP {exc.code}: {detail!r}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"/ocr 请求失败: {exc}") from exc
    if status != 200:
        raise RuntimeError(f"/ocr 返回 HTTP {status}: {raw[:300]!r}")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError(f"/ocr 响应不是合法 JSON: {raw[:300]!r}") from exc


def validate_ocr_payload(payload: object) -> tuple[bool, str, list[str]]:
    """检查 /ocr 响应：results[0].ok 为真、有 pages、识别文本非空且含「发票」。"""
    if not isinstance(payload, dict):
        return False, "响应不是 JSON 对象", []
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return False, "响应缺少 results", []
    first = results[0]
    if not isinstance(first, dict):
        return False, "results[0] 不是对象", []
    if first.get("ok") is not True:
        return False, f"results[0].ok 不为 true: {first.get('error')!r}", []
    pages = first.get("pages")
    if not isinstance(pages, list) or not pages:
        return False, "results[0].pages 为空", []
    texts: list[str] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        for text in page.get("texts") or []:
            if isinstance(text, str):
                texts.append(text)
    if not texts:
        return False, "识别文本为空", []
    joined = "".join(texts)
    if "发票" not in joined:
        return False, f"识别结果不含『发票』: {json.dumps(texts[:5], ensure_ascii=False)}", texts
    return True, f"pages={len(pages)} lines={len(texts)}", texts


def write_smoke_result(path: Path, result: dict) -> None:
    """原子写入验证结果 JSON（.tmp -> os.replace）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PP-OCRv6 升级后真实 OCR 冒烟（发票样本）")
    parser.add_argument(
        "--config", default=str(DEFAULT_CONFIG), help="config.json 路径（取 host/port）"
    )
    parser.add_argument("--sample", default=str(DEFAULT_SAMPLE), help="随包发票样本路径")
    parser.add_argument(
        "--wait", type=float, default=DEFAULT_WAIT_S, help="拉起服务后最多等 /health 秒数"
    )
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="/ocr 请求超时秒数"
    )
    parser.add_argument("--result", default=str(DEFAULT_RESULT), help="验证结果 JSON 输出路径")
    parser.add_argument(
        "--skip-start", action="store_true", help="只调用 /ocr 验证，不先确保服务启动"
    )
    args = parser.parse_args(argv)

    started = time.monotonic()
    sample = Path(args.sample)
    result_path = Path(args.result)
    result: dict[str, object] = {
        "ok": False,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sample": str(sample),
        "endpoint": "",
    }

    def finish(code: int, error: str = "") -> int:
        if error:
            result["error"] = error
        result["elapsed_s"] = round(time.monotonic() - started, 2)
        try:
            write_smoke_result(result_path, result)
        except OSError as exc:
            print(f"[warn] 写验证结果失败: {result_path}: {exc}", file=sys.stderr)
        return code

    try:
        endpoint = ensure_running.endpoint_from_config(Path(args.config))
    except ValueError as exc:
        print(f"[failed] {exc}", file=sys.stderr)
        return finish(2, str(exc))
    result["endpoint"] = endpoint

    if not args.skip_start:
        print(f"[smoke] 确保 OCR 服务可用: {endpoint}", flush=True)
        rc = ensure_running.main(["--config", str(args.config), "--wait", str(args.wait)])
        if rc != 0:
            print(
                f"[failed] OCR 服务未能就绪: {endpoint} (ensure_running exit {rc})", file=sys.stderr
            )
            return finish(1, f"ensure_running exit {rc}")

    if not sample.is_file():
        message = f"发票样本不存在: {sample}"
        print(f"[failed] {message}", file=sys.stderr)
        return finish(1, message)

    content = sample.read_bytes()
    result["sample_sha256"] = hashlib.sha256(content).hexdigest()
    result["sample_bytes"] = len(content)
    print(f"[smoke] POST /ocr sample={sample.name} bytes={len(content)}", flush=True)
    try:
        request_started = time.monotonic()
        payload = post_ocr(endpoint, sample, timeout=args.timeout)
        ocr_elapsed = round(time.monotonic() - request_started, 2)
    except Exception as exc:  # noqa: BLE001 - 验证脚本要把任何异常转成明确失败
        print(f"[failed] OCR 样本请求失败: {exc}", file=sys.stderr)
        return finish(1, str(exc))

    result["ocr_elapsed_s"] = ocr_elapsed
    ok, detail, texts = validate_ocr_payload(payload)
    result["detail"] = detail
    result["line_count"] = len(texts)
    result["texts"] = texts[:20]
    if not ok:
        print(f"[failed] OCR 样本识别失败: {detail}", file=sys.stderr)
        return finish(1, detail)

    result["ok"] = True
    result["recognized"] = " | ".join(texts)[:500]
    print(
        f"[ok] OCR 样本识别通过: {sample.name} ({detail}) elapsed={ocr_elapsed:.2f}s",
        flush=True,
    )
    print(f"     识别文本前5行: {json.dumps(texts[:5], ensure_ascii=False)}", flush=True)
    return finish(0)


if __name__ == "__main__":
    raise SystemExit(main())
