# AGENTS.md — PP-OCRv6

基于 PaddleOCR + ONNX Runtime（默认免 GPU）的本机 HTTP OCR 服务：采用**子进程隔离**推理、空闲自动卸载模型省内存，主要服务于上游 `Mubea_Thailand-Invoice-Mailbox` 与 `Mubea_RPA-Invoice-Recognition-SAP-Posting`。架构与参数详见 [README.md](README.md)。

> **Mubea 公共基础设施对齐**：日志归档与控制台防阻塞规范已与 [Mubea/AGENTS.md](../Mubea/AGENTS.md) 统一（2026-12-15）。

## 工程与运行时约束

- **Python 版本白名单说明**：受 ONNX / Paddle 重型 AI 依赖兼容约束，本仓不强行绑定 `Mubea_Common` 默认 `3.14` 模板（见 [pyproject.toml](pyproject.toml) 的 `requires-python`）。
- **子进程隔离与连接超时**：
  - 保持父进程轻量常驻、模型推理放入子进程并按 `idle_unload_s` 空闲释放；
  - 保持 `timeout_keep_alive`（默认 `120s`）与客户端长连接超时余量，避免退回 `5s` 导致 Windows 调用方出现 `10054` 连接重置；
  - 留意 `config.json` 中 `det_limit_side_len`（生产票据小字场景设为 `1600`）变更对内存/耗时的影响。
- **日志永久归档与防 QuickEdit**：日志写 `log/` 按日 midnight 轮转、保留 7 天明文、超期 `.xz` SHA-256 校验后永久归档进 `log/archive/`（永不删除）；Windows 服务入口保持禁用 QuickEdit / Insert 模式。

## 常用命令

```bash
uv sync --extra dev
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -m integration -q    # 需要真实模型文件的集成冒烟
```

## 标准发包（mubea-release v0.1.8）

```bash
uv run --python 3.11 --group release mubea-release check
uv run --python 3.11 --group release mubea-release build --note .run/upgrade-note-v2.0.2.txt
```

`.python-version` 固定 `3.11`（PaddleOCR/ONNX Runtime 重型依赖白名单例外）；`release.toml`
声明 managed_service 生命周期（`bin/stop_service.bat` 停、Stage 4 的 `start_script`
`bin/start_and_verify.py` 起、看护任务 `PP-OCRv6_HTTP`），`config.json` 不入包不覆盖现场配置。
Stage 4 在 `ensure_running` 等 `/health` 就绪后，用随包 `samples/post_upgrade_invoice.png` 调一次
`POST /ocr` 做真实识别验证（文本需含「发票」），结果写 `log/post_upgrade_smoke.json` 并进回传。
