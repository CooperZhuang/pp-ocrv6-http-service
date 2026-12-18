"""Mubea 标准发包契约：mubea-release 四阶段升级包与 release.toml 门禁."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

pytest.importorskip("mubea_release")

from mubea_release.builder import build_release  # noqa: E402
from mubea_release.config import load_config, resolve_version  # noqa: E402
from mubea_release.verifier import verify_package  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STAMP = "20261218_000000"


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory):
    cfg = load_config(ROOT / "release.toml", project_root=ROOT)
    return build_release(
        cfg,
        out_dir=tmp_path_factory.mktemp("dist"),
        stamp=STAMP,
        allow_version_mismatch=True,
    )


def _payload(zip_path: Path, top: str) -> set[str]:
    prefix = top + "/"
    with zipfile.ZipFile(zip_path) as archive:
        return {
            name[len(prefix) :]
            for name in archive.namelist()
            if name.startswith(prefix) and not name.endswith("/")
        }


def test_release_contract_invariants() -> None:
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.11"
    cfg = load_config(ROOT / "release.toml", project_root=ROOT)
    assert cfg.project.target_python == "3.11"
    assert cfg.project.deploy_root == r"D:\Project\PP-OCRv6"
    assert not (ROOT / "scripts" / "release" / "templates").exists()
    assert cfg.payload.config_files == ()
    assert cfg.payload.config_policy == "never"
    assert cfg.bytecode.enabled is False
    assert cfg.deploy.lifecycle == "managed_service"
    assert cfg.deploy.stop_script == "bin/stop_service.bat"
    assert cfg.deploy.start_script == "bin/start_and_verify.py"
    assert cfg.deploy.watchdog_task_pattern == "PP-OCRv6_HTTP"
    assert cfg.verify_install.enabled is True
    assert (ROOT / "samples" / "post_upgrade_invoice.png").is_file()


def test_standard_package_layout(built) -> None:
    cfg = load_config(ROOT / "release.toml", project_root=ROOT)
    version = resolve_version(cfg)
    pkg_dir = built.plan.pkg_dir
    assert pkg_dir.name == f"PP-OCRv6_pkg_v{version}_{STAMP}"
    assert verify_package(pkg_dir, cfg=cfg) == []
    for fname in (
        "先读我.txt",
        "1-一键升级.bat",
        "2-只升级代码.bat",
        "3-只读自检与收集日志.bat",
        "4-启动程序.bat",
        "5-回滚到上一版.bat",
        "deploy_overwrite.ps1",
        "start_app.ps1",
        "deploy_config.json",
        "SHA256.txt",
    ):
        assert (pkg_dir / fname).is_file(), fname
    assert built.plan.zip_paths["full"].is_file()
    assert built.plan.zip_paths["replace"].is_file()


def test_payload_whitelist_has_standard_runtime(built) -> None:
    cfg = load_config(ROOT / "release.toml", project_root=ROOT)
    for zip_path in built.plan.zip_paths.values():
        rels = _payload(zip_path, cfg.project.name)
        for required in (
            "ocr_service.py",
            "runtime_logging.py",
            "bin/start_and_verify.py",
            "bin/ensure_running.py",
            "bin/ensure_running.bat",
            "bin/stop_service.bat",
            "bin/start_http.bat",
            "bin/run_hidden.vbs",
            "bin/run_watchdog.vbs",
            "bin/install_scheduled_task.bat",
            "bin/install_scheduled_task.ps1",
            "verify_install.py",
            "verify_install_config.json",
            "launch_app.py",
            "launch_config.json",
            "samples/post_upgrade_invoice.png",
        ):
            assert required in rels, required
        assert "MANIFEST.sha256" in rels
        assert "config.json" not in rels
        for prefix in ("tests/", "dist/", "models/", ".venv/", "log/", "logs/", ".git/", ".run/"):
            assert not any(rel.startswith(prefix) for rel in rels), prefix
        assert not any("__pycache__" in rel for rel in rels)
        with zipfile.ZipFile(zip_path) as archive:
            assert (
                archive.read(f"{cfg.project.name}/samples/post_upgrade_invoice.png")
                == (ROOT / "tests" / "fixtures" / "sample_invoice.png").read_bytes()
            )
