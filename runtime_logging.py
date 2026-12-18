"""Pure-stdlib runtime helpers for PP-OCRv6 (prefers mubea_runtime if installed).

- Win32 console QuickEdit/Insert disable (`0x0040 | 0x0020`) to prevent stdout pauses;
- Daily midnight log rotation keeping 7 days plaintext and compressing older files to `.xz`
  in `log/archive/` with SHA-256 verification (never deleting logs);
- Idempotent migration from legacy `logs/` directory into `log/`.
"""

from __future__ import annotations

import hashlib
import logging
import logging.handlers
import lzma
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

try:
    from mubea_runtime.console import disable_quick_edit
    from mubea_runtime.log_archive import (
        ARCHIVE_SUFFIX,
        DEFAULT_BACKUP_COUNT,
        ArchivingTimedRotatingFileHandler,
        archive_excess_rotations,
        archive_legacy_log_files,
        compress_archived_logs,
        compress_to_archive,
        migrate_legacy_log_dir,
        read_archived_log,
    )
except ImportError:
    ARCHIVE_SUFFIX = ".xz"
    DEFAULT_BACKUP_COUNT = 7
    _TMP_INFIX = ".tmp."
    _ROTATED_RE = re.compile(r"^(?P<base>.+?\.log)\.(?P<date>\d{4}-\d{2}-\d{2})(?:_(?P<seq>\d+))?$")
    _LEGACY_DATE_RE = re.compile(r"(?<!\d)(\d{4})[-_]?(\d{2})[-_]?(\d{2})(?!\d)")

    def disable_quick_edit() -> bool:
        """Disable Windows Console QuickEdit (0x0040) and Insert (0x0020) modes; no-op elsewhere."""
        if sys.platform != "win32":
            return False
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
            if not handle or handle == ctypes.c_void_p(-1).value:
                return False
            mode = ctypes.c_uint32()
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                return False
            # ENABLE_EXTENDED_FLAGS (0x0080) required when clearing QuickEdit (0x0040) / Insert (0x0020)
            new_mode = (mode.value & ~0x0060) | 0x0080
            if new_mode == mode.value:
                return True
            return bool(kernel32.SetConsoleMode(handle, new_mode))
        except Exception:
            return False

    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _sha256_xz(path: Path) -> str:
        digest = hashlib.sha256()
        with lzma.open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def compress_to_archive(
        source: Path, dest_dir: Path, *, verify: bool = True, target_name: str | None = None
    ) -> Path:
        source = Path(source)
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = target_name or source.name
        target = dest_dir / f"{name}{ARCHIVE_SUFFIX}"
        idx = 1
        while target.exists():
            stem = name[:-4] if name.endswith(".log") else name
            suffix = ".log" if name.endswith(".log") else ""
            target = dest_dir / f"{stem}_{idx}{suffix}{ARCHIVE_SUFFIX}"
            idx += 1
        tmp = target.with_name(f"{target.name}{_TMP_INFIX}{os.getpid()}")
        try:
            with source.open("rb") as src, lzma.open(tmp, "wb", preset=6) as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            os.replace(tmp, target)
            if verify and _sha256_xz(target) != _sha256_file(source):
                target.unlink(missing_ok=True)
                raise OSError(f"SHA-256 verification failed after xz compression: {source}")
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        source.unlink()
        return target

    def archive_excess_rotations(
        log_dir: str | Path = "log",
        *,
        keep: int = DEFAULT_BACKUP_COUNT,
        archive_dir: str | Path | None = None,
        dry_run: bool = False,
    ) -> list[Path]:
        log_root = Path(log_dir)
        if not log_root.is_dir():
            return []
        arch_root = Path(archive_dir) if archive_dir else log_root / "archive"
        grouped: dict[str, list[tuple[str, Path]]] = {}
        for p in sorted(log_root.iterdir()):
            if not p.is_file():
                continue
            m = _ROTATED_RE.match(p.name)
            if m:
                grouped.setdefault(m.group("base"), []).append((m.group("date"), p))
        out: list[Path] = []
        for items in grouped.values():
            items.sort(key=lambda x: x[0])
            if len(items) <= max(keep, 0):
                continue
            for _, src in items[: len(items) - max(keep, 0)]:
                out.append(src if dry_run else compress_to_archive(src, arch_root))
        return out

    def _file_day(path: Path) -> datetime:
        m = _LEGACY_DATE_RE.search(path.name)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass
        return datetime.fromtimestamp(path.stat().st_mtime)

    def archive_legacy_log_files(
        log_dir: str | Path = "log",
        *,
        keep_days: int = DEFAULT_BACKUP_COUNT,
        archive_dir: str | Path | None = None,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> list[Path]:
        log_root = Path(log_dir)
        if not log_root.is_dir():
            return []
        arch_root = Path(archive_dir) if archive_dir else log_root / "archive"
        cutoff = (now or datetime.now()) - timedelta(days=max(keep_days, 0))
        out: list[Path] = []
        for p in sorted(log_root.iterdir()):
            if not p.is_file() or p.name.endswith((ARCHIVE_SUFFIX, ".gz")) or _TMP_INFIX in p.name:
                continue
            if _ROTATED_RE.match(p.name):
                continue
            if (p.name.endswith(".log") or ".log." in p.name) and _file_day(p) < cutoff:
                out.append(p if dry_run else compress_to_archive(p, arch_root))
        return out

    def compress_archived_logs(log_dir: str | Path = "log") -> list[Path]:
        arch_root = Path(log_dir) / "archive"
        if not arch_root.is_dir():
            return []
        out: list[Path] = []
        for p in sorted(arch_root.rglob("*")):
            if (
                p.is_file()
                and not p.name.endswith((ARCHIVE_SUFFIX, ".gz"))
                and _TMP_INFIX not in p.name
            ):
                out.append(compress_to_archive(p, p.parent))
        return out

    def migrate_legacy_log_dir(
        legacy_dir: str | Path,
        target_log_dir: str | Path = "log",
        *,
        keep_days: int = DEFAULT_BACKUP_COUNT,
        dry_run: bool = False,
    ) -> int:
        legacy = Path(legacy_dir)
        target = Path(target_log_dir)
        if not legacy.is_dir() or legacy.resolve() == target.resolve():
            return 0
        moved = 0
        cutoff = datetime.now() - timedelta(days=max(keep_days, 0))
        for p in sorted(legacy.iterdir()):
            if not p.is_file():
                continue
            if not (p.name.endswith((".log", ".xz", ".gz")) or ".log." in p.name):
                continue
            if not dry_run:
                target.mkdir(parents=True, exist_ok=True)
                if p.name.endswith((ARCHIVE_SUFFIX, ".gz")):
                    arch = target / "archive"
                    arch.mkdir(parents=True, exist_ok=True)
                    dest = arch / p.name
                    if not dest.exists():
                        shutil.move(str(p), str(dest))
                elif _file_day(p) < cutoff:
                    compress_to_archive(p, target / "archive")
                else:
                    dest = target / p.name
                    if not dest.exists():
                        shutil.move(str(p), str(dest))
            moved += 1
        return moved

    def read_archived_log(path: str | Path) -> str:
        p = Path(path)
        if p.name.endswith(ARCHIVE_SUFFIX):
            with lzma.open(p, "rt", encoding="utf-8", errors="replace") as handle:
                return handle.read()
        return p.read_text(encoding="utf-8", errors="replace")

    class ArchivingTimedRotatingFileHandler(  # type: ignore[no-redef]
        logging.handlers.TimedRotatingFileHandler
    ):
        def __init__(self, archive_dir: str | Path, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.archive_dir = Path(archive_dir)

        def getFilesToDelete(self):
            return []

        def doRollover(self) -> None:
            super().doRollover()
            self._archive_excess()

        def _archive_excess(self) -> None:
            if self.backupCount <= 0:
                return
            dir_name, base_name = os.path.split(self.baseFilename)
            prefix = base_name + "."
            rolls = sorted(
                os.path.join(dir_name, n)
                for n in os.listdir(dir_name or ".")
                if n.startswith(prefix) and self.extMatch.match(n[len(prefix) :])
            )
            if len(rolls) > self.backupCount:
                for src in rolls[: len(rolls) - self.backupCount]:
                    try:
                        compress_to_archive(Path(src), self.archive_dir)
                    except OSError:
                        logging.getLogger(__name__).warning("Log archival failed: %s", src)


__all__ = [
    "ARCHIVE_SUFFIX",
    "DEFAULT_BACKUP_COUNT",
    "ArchivingTimedRotatingFileHandler",
    "archive_excess_rotations",
    "archive_legacy_log_files",
    "compress_archived_logs",
    "compress_to_archive",
    "disable_quick_edit",
    "migrate_legacy_log_dir",
    "read_archived_log",
]
