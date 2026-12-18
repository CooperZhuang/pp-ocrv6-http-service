# PP-OCRv6 HTTP OCR Service

基于 **PaddleOCR 3.7.0 + PP-OCRv6_medium** 的通用 OCR 服务，通过 HTTP 接口上传图片/PDF
即可识别，支持单文件与多文件列表。

- 默认引擎 **ONNX Runtime**：**无需 paddlepaddle / CUDA**，任何 Windows 机器可跑（CPU 单张约 1.9s）。
- 可选 **Paddle** 引擎配合 GPU（单张约 0.64s）。
- HTTP 服务推理走 **[子进程隔离]**：父进程常驻约 50MB，模型放进子进程，空闲自动杀掉子进程，
  模型内存全部归还系统——极省内存（适合 8GB 机器）。
- 提供结构化的配置（`config.json`）、结构化日志（轮转）、无窗口后台运行、任务计划自启脚本。

## 功能

- HTTP 上传识别：`POST /ocr`（multipart，字段 `files`，单/多文件），`GET /health` 就绪探测。
- 模型懒加载 + 空闲自动卸载（子进程隔离）。
- 引擎/设备自适应：ONNX（免 GPU）或 Paddle（GPU 加速）。
- 配置化（`config.json`）+ 结构化日志 + 无窗口后台 + 开机自启。
- 自动化测试（单元 + 真实模型冒烟）、lint/format/type check、CI。

## 目录结构

```
.
├── ocr_service.py            # 核心模块 + CLI + HTTP 服务
├── config.json               # 服务配置 (host/port/engine/device/idle_unload_s/det_limit_side_len/timeout_keep_alive/log_level)
├── requirements.txt          # 运行依赖
├── requirements-dev.txt      # 开发/测试依赖
├── pyproject.toml            # 项目元数据 + pytest/mypy/coverage/ruff 配置
├── API.md                    # HTTP 服务调用方接口文档
├── models/                   # 模型缓存 (PaddleX, 首次运行自动下载; 已 gitignore)
├── log/                      # 运行日志 (ocr_service.log/watchdog.log，7 天明文 + archive/*.xz；已 gitignore)
├── samples/
│   └── post_upgrade_invoice.png  # 升级后真实 OCR 冒烟用合成电子发票样本
├── bin/
│   ├── deploy_env.bat        # ① 一键部署环境 (uv + CPython 3.11 + 依赖 + 自检)
│   ├── selftest_ocr.bat      # ② 一键自检 (环境/模型/真实识别/HTTP 端到端)
│   ├── selftest_ocr.py       #    自检实现, 被 selftest_ocr.bat 调用
│   ├── start_http.bat        # ③ 一键运行: 无窗口启动 HTTP 服务 (读 config.json)
│   ├── stop_service.bat      # 按端口停止服务进程
│   ├── run_hidden.vbs        # 隐藏(无窗口)启动器
│   ├── ensure_running.bat/.py      # 幂等启动/看护 (健康就不动, 挂了拉起来)
│   ├── start_and_verify.py   # Stage 4：ensure_running + 用发票样本调 /ocr 验证
│   ├── run_watchdog.vbs      # 看护入口(无窗口跑 ensure_running)
│   ├── install_scheduled_task.bat  # 薄封装: 只负责调下面的 .ps1
│   └── install_scheduled_task.ps1  # 注册/卸载"登录自启 + 每 5 分钟看护"任务
└── tests/                    # 单元测试 + 真实模型冒烟 (@integration)
```

## 配置 (config.json)

服务启动时读取 `config.json`（CLI 参数优先于配置文件）：

```json
{
  "host": "127.0.0.1",
  "port": 18010,
  "engine": "onnxruntime",
  "device": "auto",
  "idle_unload_s": 60,
  "det_limit_side_len": 960,
  "timeout_keep_alive": 120,
  "log_level": "info"
}
```

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `host` | `127.0.0.1` | 监听地址（仅本机） |
| `port` | `18010` | 监听端口 |
| `engine` | `onnxruntime` | 推理引擎：`onnxruntime`（免GPU）/ `paddle`（GPU更快） |
| `device` | `auto` | 设备：`auto`/`cpu`/`gpu:0` |
| `idle_unload_s` | `60` | 空闲多少秒后杀掉推理子进程；`0`=不杀 |
| `timeout_keep_alive` | `120` | keep-alive 连接空闲超时（秒，必须为正数；非法值退回 120）。**不再用 uvicorn 默认的 5s**，原因见「keep-alive 连接超时」一节 |
| `det_limit_side_len` | `960` | 文本检测输入长边上限（PaddleOCR 的 `text_det_limit_side_len`）。整页送识别时检测阶段会先把长边缩到该值，**票据上的小字/手写会因此变糊**；调到 `1280`/`1600` 可改善检出，代价是单页 CPU 耗时上升（见下节实测表）。**本仓库 `config.json` 现设为 `1600`**（2026-09-11，票据小字场景），代码默认值仍是 960 |
| `log_level` | `info` | 日志级别：`debug`/`info`/`warning`/`error` |

## keep-alive 连接超时（`timeout_keep_alive`）

uvicorn 自己的默认值是 **5s**：一条 keep-alive 连接空闲超过 5s，服务端就发 FIN 关掉它。
调用方（`票据AI识别`）**每线程复用一条 keep-alive 连接**，于是存在这样的毫秒级竞态：

1. 连接空闲 >5s，服务端已经发了 FIN，客户端还没处理到；
2. 客户端此时正好发 `POST /ocr`；
3. 请求撞上一条已经关闭的连接 → Windows 客户端收到 **10054（连接被重置）**。

2026-10-24 00:31:11 生产环境出现过一次这种 POST 收到 RST（约占当天请求的 0.34%）；
服务端日志里没有任何记录，因为连接在请求体/响应阶段就被重置了。因此本服务默认把
`timeout_keep_alive` 放宽到 **120s**（`config.json` 可改，CLI `--timeout-keep-alive`
优先于配置），远超调用方的空闲间隔，同一条连接可以安全复用。代价只是服务端多留最多
120s 的空闲 socket（每条约几十字节），对内存无实际影响。

```bash
.venv\Scripts\python.exe ocr_service.py http --timeout-keep-alive 120   # 默认值
```

> 120s 不是"越大越好"的魔法值：它要**大于调用方两次请求之间的最大空闲时间**。
> 若调用方把空闲间隔拉得更长，这个值也应一起改大。

配套的可观测性（详见 [`API.md`](API.md)「就绪探测」）：`GET /health` 返回
`requests_total` / `requests_failed` / `last_request_ts`；客户端断开或处理异常会
同时记一条 warning（带异常类型）。下次再遇到 10054 时，能先分清「请求根本没到服务端」
还是「到了但连接被重置」。`log\ocr_service.log` 里 uvicorn 访问行照常记录每个完成
的请求；请求体传输中被重置时没有响应可记，由那条 warning 补上（`log_level` 需为
`info`；请求进入/单文件大小的细粒度日志需设为 `debug`）。

## 识别精度与耗时调参（`det_limit_side_len`）

PaddleOCR 的检测阶段会先把输入图的长边缩到 `det_limit_side_len`（默认 **960**）：一张
2340×1654 的票据送进来，检测时只剩 **0.41×**，备注栏那种小字手写容易漏笔画/漏末位。
调大它能让检测阶段保留更多细节（识别阶段本来就从原图裁框取像素，两者叠加）。

实测（同一台 CPU 机器、onnxruntime、8 张真实住宿票，客户已裁定的难例）：

| `det_limit_side_len` | 两字段全对 | 单页中位耗时 | 最慢 |
| --- | --- | --- | --- |
| **960（默认）** | 3/8 | **1.4s** | 1.6s |
| 1280 | 3/8 | 1.5s | 1.8s |
| **1600** | **4/8** | 1.8s | 2.2s |
| 2000 | 3/8 | 2.2s | 2.4s |

结论与用法：

- **本仓库 `config.json` 已设为 `1600`**（2026-09-11，住宿票手写/小字场景，调用方
  `票据AI识别` 反馈）：4/8 对、单页中位 1.8s；代码默认与不带配置时仍是 960。
- 2000 反而更差（+噪声）与更慢，不建议。
- 与"裁剪复读"是两条独立的路：抬分辨率对**每一张**都生效但每张都多花 CPU；裁剪复读
  （调用方 `票据AI识别` 侧实现）只在失败/可疑时才走，只对那一张多花时间。
- ✅ **同配置下重复识别是稳定的**（2026-09-11 受控实测：3 张票各重复 4 次，服务路径
  `/ocr` 与进程内直调，逐行文本与分数完全一致；两条路径结果也一致）。所以不同分辨率/参数之间
  的 A/B 对比是可信的，不需要额外"稳定化"。
- ⚠️ 提高分辨率**不能**解决所有小字问题：实测两张"成本中心漏末位"的票在 960/1280/1600/2000
  下都读不出最后一位——那类要靠调用方的裁剪复读或多遍读法。
- 若哪天真遇到同配置不一致（目前无证据），ONNX 后端支持 `intra_op_num_threads` 与
  `execution_mode=sequential`（paddlex 的 ONNX runner 配置项），本服务尚未暴露成参数；
  需要时可照 `det_limit_side_len` 的方式加。

## 安装（一键）

```bash
bin\deploy_env.bat             # 推荐: 检查 uv → 建 CPython 3.11 venv → 装依赖 → 自检
bin\deploy_env.bat --recreate  # 删掉 .venv 重建 (依赖装坏时用; 重建后 GPU 版 paddle 需按下文重装)
bin\deploy_env.bat --pip       # 强制走 pip 回退 (机器上没有 uv 时)
bin\deploy_env.bat --no-pause  # 供脚本调用时不暂停
```

- 目标机只需要 **uv** + **互联网**：uv 会自动下载 **CPython 3.11**（本项目验证版本），
  **不必预装 Python**。没有 uv 时脚本会直接报错并给出安装命令。
- **没有 uv 的机器会自动回退**到系统 `python` + pip（也可用 `--pip` 强制）：要求系统已有
  Python 3.11~3.13，其中 3.12/3.13 会告警（仅 3.11 验证过），低于 3.11 或高于 3.13 直接拒绝
  并提示改装 uv。
- 默认引擎是 `onnxruntime`，**不需要** paddlepaddle / CUDA；磁盘约需 venv ~0.6GB（实测全新安装 534MB；装了 GPU 版 paddle 才会到 3GB+）+ 模型 ~146MB。

首次运行（或首次自检）自动下载 ONNX 模型到仓库 `models/` 目录（联网一次，之后离线复用）。
完整的跨机器部署流程（哪些目录不用拷、内网离线怎么办）见下文「部署到其他设备」。

### 可选：GPU 加速（`--engine paddle`）

需装 GPU 版 paddle（Paddle 官方源，cu126，自带 CUDA/cuDNN）：

```bash
uv pip install --python <venv-python> --index-url https://www.paddlepaddle.org.cn/packages/stable/cu126/ paddlepaddle-gpu==3.3.1
```

装 GPU 版后 `--engine paddle --device auto` 自动用 `gpu:0`；装的是 CPU 版则自动走 CPU。

## 使用

### 命令行识别

```bash
.venv\Scripts\python.exe ocr_service.py <图片或PDF路径>... [选项]
# --engine onnxruntime|paddle  (默认 onnxruntime)
# --device auto|cpu|gpu:0
# --json-output 等
```

### HTTP 服务

```bash
.venv\Scripts\python.exe ocr_service.py http            # 读取 config.json
curl -s http://127.0.0.1:18010/health                   # 含 model_loaded 与 requests_total/requests_failed/last_request_ts 计数
curl -s -X POST http://127.0.0.1:18010/ocr -F "files=@a.png" -F "files=@b.png"
```

完整接口契约见 [`API.md`](API.md)；交互式文档 `GET /docs` / `GET /redoc` / `GET /openapi.json`。

### 作为模块使用

```python
import sys

sys.path.insert(0, r"C:\<repo>\PP-OCRv6")
import ocr_service

engine = ocr_service.ocr()  # 默认 engine='onnxruntime', 懒加载
pages = engine.process("C:/票据/发票.png")
```

## 引擎与设备

| 场景 | 命令 | 单张耗时（口径见下） |
| --- | --- | --- |
| 任意 Windows 机器（无 GPU） | 默认（`onnxruntime` + `cpu`） | ~1.9s（A4 300dpi 整页） |
| GPU（更快） | `--engine paddle --device gpu:0` | ~0.64s |
| 纯 CPU 备用 | `--engine paddle --device cpu` | ~19.6s |

- **耗时口径**：上表按 A4 300dpi 整页发票（2480×3508）量级。开发机实测 900×600 小图为
  **0.33s**、2480×3508 整页为 **2.59s**；文本行数越多 rec 越慢，请按自己的票据实测。
- **该负载基本是单核瓶颈**：`OMP_NUM_THREADS` 从 1 调到 16 几乎不改变耗时（整页 2.56s → 2.44s）。
  所以目标机核数多不会更快，4 vCPU 只是按单核性能线性变慢；好处是 OCR 只占约 1 个核，
  不会压垮同机其他服务。
- ONNX Runtime：无需 paddlepaddle/CUDA，任何 Windows 机器可跑。
- Paddle：GPU 时最快；需装对应 paddle 版本。

## 子进程隔离与懒加载（省内存）

HTTP 服务把推理放进**子进程**，父进程只跑 fastapi/uvicorn（实测 51MB）。

| 时刻 | 父进程 | 推理子进程 | `model_loaded` |
| --- | --- | --- | --- |
| 启动/空闲 | ~51MB（实测） | 不存在 | `false` |
| 首请求 | ~51MB | 常驻 ~0.9GB / 提交 ~1.6GB（实测） | `true` |
| 空闲 `idle_unload_s` 秒后 | ~51MB | **被杀掉，内存全部归还系统** | `false` |
| 下次请求 | ~51MB | 重新冷启动（实测 2.4s） | `true` |

适合「长期空闲、偶尔批量」的场景；首次请求冷启动实测 2.4s（开发机，目标机按单核性能更慢）。

## 自启与看护（任务计划程序，无需管理员）

`bin\` 下的运维脚本：

| 脚本 | 用途 |
| --- | --- |
| `bin\deploy_env.bat` | 一键部署环境（uv + CPython 3.11 + 依赖 + 自检） |
| `bin\selftest_ocr.bat` | 一键自检：依赖 / 模型 / 真实识别 / HTTP 端到端 |
| `bin\ensure_running.bat` / `bin\ensure_running.py` | **幂等启动**：服务健康就什么都不做，不在跑就拉起并等就绪；退出码 0/1/2 |
| `bin\run_watchdog.vbs` | 看护入口（无窗口跑 `ensure_running.bat 90`），任务计划每 5 分钟调一次 |
| `bin\install_scheduled_task.bat` | 注册「登录时自启 + 每 5 分钟看护」任务（`\PP-OCRv6\PP-OCRv6_HTTP`）；`--remove` 卸载 |
| `bin\install_scheduled_task.ps1` | 上面 bat 的实际实现；注册/卸载逻辑与引号都在这里，避免 cmd 解析问题 |
| `bin\start_http.bat` | 无窗口启动 HTTP 服务（读 config.json） |
| `bin\stop_service.bat` | 按端口停止服务进程（默认 18010） |

```bash
bin\install_scheduled_task.bat            # 注册(登录自启 + 每 5 分钟看护, 无需管理员) 并立即跑一次
bin\install_scheduled_task.bat --remove   # 卸载
bin\ensure_running.bat 90                 # 手动确认/拉起（幂等，可随时跑）
bin\stop_service.bat / bin\start_http.bat # 手动停止/启动
```

看护语义：`ensure_running.py` 先 `GET /health`（200 且 `ok:true` 才算可用），可用即返回；
不可达时用 `bin\run_hidden.vbs` 拉起，再每秒探测一次直到就绪或超时（默认 90 秒）。
**已在运行的服务不会被重复启动**，所以每 5 分钟调用也不会顶掉正在处理的请求。
进程崩溃、被手动关闭、开机后没登录时，最多 5 分钟内自愈；反过来说，最长 5 分钟的空窗需要调用方
（例如发票程序）自己做批次前探活兜底。

日志：`log\ocr_service.log`（按日午夜轮转保留 7 天明文，超期压成 `.xz` 归档进 `log\archive\`），记录启动、推理子进程启停、每次识别结果与错误；
`log\watchdog.log` 记录每次看护动作（已在运行 / 拉起 / 超时失败），同样按 7 天 `.xz` 归档；
客户端在 `/ocr` 处理中断开连接时额外记一条 warning（见「keep-alive 连接超时」）。

## 部署到其他设备

目标机需要：**Windows x64 + uv + 互联网**。无需 GPU、无需预装 Python。

| 目录/文件 | 是否要拷 | 说明 |
| --- | --- | --- |
| `ocr_service.py` `config.json` `requirements.txt` `pyproject.toml` | **要** | 运行必需 |
| `bin\` | **要** | 三个一键脚本 + 启动/停止/自启脚本 |
| `README.md` `API.md` | 建议 | 交接文档 |
| `tests\`（34KB） | 可选 | 自检默认用 `tests\fixtures\sample_invoice.png`；不拷则用 `bin\selftest_ocr.bat <你的图>` |
| `.venv\` | **不要** | 不可移植：`pyvenv.cfg` 的 `home` 指向本机 uv 托管的 CPython；目标机用 `bin\deploy_env.bat` 重建 |
| `models\` | **不要**（有网） | 首次识别自动下载 ~146MB；内网/离线才拷 `models\official_models\*_onnx`（可省 176MB） |
| `log\` | **不要** | 运行期日志，目标机自动创建 |
| `__pycache__\` `.pytest_cache\` `.mypy_cache\` `.ruff_cache\` `.coverage` | **不要** | 缓存与产物 |
| `.git\` | 可选 | 目标机若要 `git pull` 更新则带，否则不带 |
| `.github\` `requirements-dev.txt` | **不要** | CI 配置与开发依赖，运行无关 |

```bash
# 1) 按上表拷项目到目标机, 例如 C:\PP-OCRv6
# 2) 一键部署环境
bin\deploy_env.bat
# 3) 一键自检 (首次会下载模型 ~146MB)
bin\selftest_ocr.bat
# 4) 一键运行 + 登录自启/每 5 分钟看护 (install 会立即跑一次看护)
bin\install_scheduled_task.bat
#    只想手动起一次、不装任务: bin\ensure_running.bat 90
```

> 换机器或换目录后**必须重跑** `install_scheduled_task.bat`：任务计划里写的是绝对路径。
>
> 网络不好的场景：paddlex 默认从 huggingface 取模型，可改用 `PADDLE_PDX_MODEL_SOURCE=modelscope`
> （或 `bos`）后再启动。

### 标准发包（mubea-release v0.1.8）

已有的现场部署统一用 `mubea-release` 出升级包（配置见 `release.toml`，版本号来自 `pyproject.toml`）：

```bash
uv run --python 3.11 --group release mubea-release check
uv run --python 3.11 --group release mubea-release build --note .run/upgrade-note-v2.0.2.txt
uv run --python 3.11 --group release mubea-release verify --pkg-dir dist/PP-OCRv6_pkg_v2.0.2_<stamp> --config release.toml
```

产物是 `dist/PP-OCRv6_pkg_v2.0.2_<stamp>/`：现场解压后双击 `1-一键升级.bat`，脚本按
「停服务/禁看护 → 备份+覆盖+自检 → 收集回传包 → 启动并恢复看护」四阶段执行。
`release.toml` 用 `managed_service`：`bin\stop_service.bat` 停服务；Stage 4 的 `start_script`
是 `bin\start_and_verify.py`，内部先调 `ensure_running` 拉起并等 `/health` 就绪，再用随包
`samples\post_upgrade_invoice.png` 调 `POST /ocr` 做真实识别验证——HTTP 200、`results[0].ok`
为 true 且识别文本含「发票」才退出 0。结果打印进 `stage4-start.log.txt` / transcript，并写
`log\post_upgrade_smoke.json`；冒烟失败则 Stage 4 非 0、升级标 FAILED。看护任务
`PP-OCRv6_HTTP` 由脚本临时禁用，Stage 4 验证通过后启用。

`config.json` 不入包（`config_policy = "never"`），沿用现场配置；依赖未变更时不重跑
`bin\deploy_env.bat`。空目录首次部署仍按上一节：先准备 `config.json`、跑 `deploy_env.bat`、
`selftest_ocr.bat`、`install_scheduled_task.bat`。

## 验证状态

本轮实测环境：Windows 11 x64 / uv 0.12.1 / CPython 3.11.13 / AMD Ryzen 7 9700X（开发机）。

| 项目 | 状态 |
| --- | --- |
| `bin\deploy_env.bat` 一键部署 | ✅ 真实执行通过（复用/新建 venv、装依赖、版本自检 exit 0） |
| `bin\selftest_ocr.bat` 自检 | ✅ 4/4 PASS，含 HTTP 端到端（临时端口 18011 起的实例） |
| `bin\start_http.bat` / `stop_service.bat` | ✅ 真实启动+停止通过；父进程实测 51MB |
| 真实发票识别（ONNX CPU） | ✅ 900×600 = 0.33s；2480×3508 = 2.59s |
| 推理子进程内存 | ✅ 实测常驻 905MB / 提交 1.63GB |
| 线程扩展性 | ✅ 实测 `OMP_NUM_THREADS` 1→16 无变化（单核瓶颈） |
| 任务计划自启 | ✅ 任务 `\PP-OCRv6\PP-OCRv6_HTTP` 存在、上次登录运行 `LastTaskResult=0`，服务在跑 |
| 单请求多文件 / 并发请求串行 | ⚠️ 仅代码审读：同一请求内文件顺序处理，`_OCR_LOCK` 全局串行 |
| PDF/OFD 多页与旋转票据 | ⚠️ 本轮未实测（依赖 paddlex 渲染） |
| 目标 8GB VM 的绝对耗时 | ⚠️ 未实测：按单核瓶颈推算 A4 整页约 6~9s，落地后用 `bin\selftest_ocr.bat` 现场确认 |
| 无 paddlepaddle 环境跑 ONNX 引擎 | ✅ 屏蔽 `paddle` 模块后真实推理仍通过 |
| `--engine paddle` 的 0.64s / 19.6s | ⚠️ 本轮未复测（只跑了 `onnxruntime` 引擎，GPU 数值沿用原文档） |
| 无 uv 的 pip 回退路径 | ✅ 端到端实测（无 uv + CPython 3.11）：建 venv → 装 78 个包 → 自检 `ocr_service import OK`，exit 0，6 分钟，venv 534MB；3.14 上版本门禁实测会拒绝并自动删除刚建的 venv；3.12/3.13 只验证到依赖可解析 |

## 开发 / 测试

```bash
pip install -r requirements.txt -r requirements-dev.txt
ruff check . && ruff format --check . && mypy ocr_service.py
pytest                                  # 单元测试 (默认不跑集成)
pytest -m integration                   # 真实模型冒烟 (首次联网下载模型)
```

GitHub Actions CI（`.github/workflows/ci.yml`）：`lint-test`（ruff/format/mypy/单测）与
`integration`（真实 ONNX 冒烟）两道门禁。

## 模型缓存

模型缓存到**仓库目录 `models/`**（`PADDLE_PDX_CACHE_HOME` 指向 `<repo>/models`），
随项目走、不散落在用户主目录；`models/` 与 `log/` 已被 `.gitignore` 排除，不会提交。
首次运行联网下载一次，之后离线复用。缓存里 `*_onnx` 目录才是默认引擎需要的 4 个（det/rec/
textline_ori/doc_ori，共约 **146MB**）；同名非 `_onnx` 目录（Paddle 格式）和 `UVDoc_onnx`
只有切 `--engine paddle`、开 `use_doc_unwarping` 时才用，离线拷贝可省掉（清单见「部署到其他设备」）。

## 贡献者须知

改完代码请至少跑一遍 `bin\selftest_ocr.bat`，它覆盖了「真实模型 + HTTP 端到端」这条
最容易出问题、单测又覆盖不到的路径。

改 `bin\*.bat` 时务必保持 **CRLF** 行尾（`.gitattributes` 已用 `*.bat text eol=crlf` 钉死）：
LF-only 的批处理文件在文件变大后会被 `cmd.exe` 按错位块解析，把注释和 echo 当成命令执行
（8KB 的 `deploy_env.bat` 踩过这个坑，小脚本只是侥幸没事）。

## License

MIT
