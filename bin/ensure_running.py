#!/usr/bin/env python
"""PP-OCRv6 幂等启动器 / 看护脚本。

用途：
- 任务计划每 5 分钟调用一次：服务在跑就什么都不做；不在跑就拉起来。
- 主程序（泰国发票邮箱）在批次前调用：OCR 不可达时尝试自愈。

退出码：0 = 已在运行或拉起成功；1 = 拉起后仍不可达；2 = 参数/配置错误。

设计约束：
- 只用标准库（这个脚本要在服务 .venv 之外也能跑）；
- 探测优先看 /health 的 ok 字段，而不是只看端口是否打开；
- 已在运行时不重复启动（避免端口冲突把好服务顶掉）；
- 每次动作都写一行日志到 log/watchdog.log，按日午夜轮转保留 7 天明文，更早压进 log/archive/*.xz。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime_logging import (  # noqa: E402
    DEFAULT_BACKUP_COUNT,
    ArchivingTimedRotatingFileHandler,
    archive_excess_rotations,
    archive_legacy_log_files,
    compress_archived_logs,
    disable_quick_edit,
    migrate_legacy_log_dir,
)

DEFAULT_CONFIG = ROOT / "config.json"
DEFAULT_LOG = ROOT / "log" / "watchdog.log"
START_TIMEOUT_S = 90

logger = logging.getLogger("pp_ocrv6.ensure_running")


def probe(endpoint: str, timeout: float = 3.0) -> bool:
    """GET /health，200 且 ok=true 才算服务可用。"""
    url = endpoint.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return bool(payload.get("ok"))


def endpoint_from_config(config_path: Path) -> str:
    try:
        payload = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"读不到配置文件 {config_path}: {error}") from error
    host = str(payload.get("host") or "127.0.0.1").strip()
    port = int(payload.get("port") or 18010)
    return f"http://{host}:{port}"


def _start_windows(root: Path) -> None:
    launcher = root / "bin" / "run_hidden.vbs"
    if not launcher.is_file():
        raise RuntimeError(f"找不到启动器: {launcher}")
    # wscript 隐藏窗口拉起；run_hidden.vbs 自己会定位 .venv python
    subprocess.run(["wscript.exe", str(launcher)], cwd=str(root), check=True, timeout=30)


def _start_posix(root: Path) -> None:
    python = root / ".venv" / "bin" / "python"
    if not python.is_file():
        python = Path(sys.executable)
    subprocess.Popen(
        [str(python), str(root / "ocr_service.py"), "http"],
        cwd=str(root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def default_starter(root: Path) -> Callable[[], None]:
    if os.name == "nt":
        return lambda: _start_windows(root)
    return lambda: _start_posix(root)


def ensure(
    endpoint: str,
    *,
    start: Callable[[], None],
    wait_s: float = START_TIMEOUT_S,
    probe_fn: Callable[[str], bool] = probe,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """已在运行返回 True；否则拉起并等待就绪，超时返回 False。"""
    if probe_fn(endpoint):
        logger.info("OCR 服务已在运行: %s", endpoint)
        return True

    logger.warning("OCR 服务不可达，尝试启动: %s", endpoint)
    try:
        start()
    except Exception:
        logger.exception("启动 OCR 服务失败: %s", endpoint)
        return False

    deadline = time.monotonic() + max(float(wait_s), 0.0)
    while time.monotonic() < deadline:
        sleep(1.0)
        if probe_fn(endpoint):
            logger.info("OCR 服务已就绪: %s", endpoint)
            return True
    logger.error("OCR 服务启动后 %.0f 秒仍不可达: %s", wait_s, endpoint)
    return False


def setup_logging(log_path: Path, *, level: int = logging.INFO) -> None:
    """按日（午夜）轮转并保留最近 7 天明文，超期自动压成 .xz 归档（绝不删除）。"""
    log_path = Path(log_path)
    log_dir = log_path.parent
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        if log_dir.name == "log":
            migrate_legacy_log_dir(log_dir.parent / "logs", log_dir, keep_days=DEFAULT_BACKUP_COUNT)
        archive_excess_rotations(log_dir, keep=DEFAULT_BACKUP_COUNT)
        archive_legacy_log_files(log_dir, keep_days=DEFAULT_BACKUP_COUNT)
        compress_archived_logs(log_dir)
    except Exception:
        pass
    handler = ArchivingTimedRotatingFileHandler(
        archive_dir=log_dir / "archive",
        filename=str(log_path),
        when="midnight",
        interval=1,
        backupCount=DEFAULT_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(level)
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="确保 PP-OCRv6 HTTP 服务在运行（幂等）")
    parser.add_argument(
        "--config", default=str(DEFAULT_CONFIG), help="config.json 路径（取 host/port）"
    )
    parser.add_argument(
        "--endpoint", default="", help="直接指定服务地址，如 http://127.0.0.1:18010"
    )
    parser.add_argument(
        "--wait", type=float, default=START_TIMEOUT_S, help="拉起后等待就绪秒数，默认 90"
    )
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="看护日志路径")
    parser.add_argument("--quiet", action="store_true", help="不写日志（仅供脚本内嵌调用）")
    return parser


def main(argv: list[str] | None = None) -> int:
    disable_quick_edit()
    args = _parser().parse_args(argv)
    if not args.quiet:
        setup_logging(Path(args.log))
    try:
        endpoint = args.endpoint.strip() or endpoint_from_config(Path(args.config))
    except ValueError as error:
        logger.error("%s", error)
        print(f"[error] {error}", file=sys.stderr)
        return 2

    ok = ensure(endpoint, start=default_starter(ROOT), wait_s=args.wait)
    if ok:
        print(f"[ok] OCR 服务可用: {endpoint}")
        return 0
    print(f"[fail] OCR 服务不可用: {endpoint}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
