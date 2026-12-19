# Media Toolbox

个人媒体管理中心。Vue 3、TypeScript、Pinia、TanStack Table、Tailwind CSS、Reka UI 和 Lucide 构建界面。FastAPI 单进程同时提供静态页面、SQLite 持久队列、SSE 和 Telegram Bot。请勿使用多个 Uvicorn worker 或让两份实例共用数据目录。

## 本地运行

在本目录执行。使用 Python 3.12、Node 22、FFmpeg、uv。

```sh
uv sync --frozen --python 3.12
(cd frontend && npm ci && npm run build)
source .venv/bin/activate
export DATA_DIR="$(mktemp -d)"
export DOWNLOAD_DIR="$DATA_DIR/manual" TG_DOWNLOAD_DIR="$DATA_DIR/tg"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log
```

[演示模式](http://127.0.0.1:8000/?demo=1) 只操作浏览器内存数据。[正常模式](http://127.0.0.1:8000/) 使用真实后端，提交链接会发起下载。上述临时目录用于隔离试运行，长期使用应明确指定独立的私有持久目录。

单独开发前端可在 frontend 运行 `npm run dev`，Vite 仅监听本机，代理 /api 到本机 8000。模拟模式不会阻止已启用的服务端 Bot 或后台队列运行。

## Docker

从 [.env.example](.env.example) 复制一份到 `.env`，设置独立的 `TOOLBOX_PASSWORD`。默认只监听本机端口，用户名为 `admin`。

```sh
docker compose up -d --build
curl --fail http://127.0.0.1:8040/healthz
```

访问 http://127.0.0.1:8040/ 。开发 Compose 使用全新的独立卷，不挂载真实媒体。镜像以 UID/GID 1000 运行，支持只读根文件系统，需可写的 /tmp。远程访问需可信 TLS 入口，保留 Host 并限制后端端口。不要把密码、会话、代理、下载记录或实际挂载路径写入镜像。

## 发布与更新

GitHub Actions 在 Linux 上运行 Python 测试、前端构建、桌面及移动布局测试，再构建 `linux/amd64` 镜像并离线检查健康端点、静态文件、yt-dlp 和 FFmpeg。合并请求只验证。主分支通过检查后向 `ghcr.io/987n/media-toolbox` 推送 `sha-<提交前12位>` 和 `latest`，版本标签如 `v1.0.0` 触发对应版本发布。纯文档推送跳过构建。

生产部署使用 Actions 结果中的 `ghcr.io/987n/media-toolbox@sha256:…`，保留旧镜像及数据备份，单独确认后再切换。发布不会连接生产主机。Dependabot 每周一检查 yt-dlp 更新，审核依赖变更后再合并。依赖以 `pyproject.toml` 和 `uv.lock` 为准，更新后运行 `uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt` 刷新兼容清单。

## Docker 环境变量

| 变量或路径 | 用途 |
|---|---|
| TOOLBOX_LAN_NO_AUTH | 默认为 false。设为 true 会绕过 Basic 认证，仅限受控网络，必须同时配置以下两项 |
| TOOLBOX_LAN_NETWORKS | 允许的来源 CIDR，多个值用逗号分隔。回环地址也可访问，但仍需匹配 Host |
| TOOLBOX_LAN_HOSTS | 允许的完整 Host，包含端口。反向代理需固定 Host、移除转发头并独立校验来源 |
| QB_URL | 部署时指定的普通 qBittorrent 地址，建议使用 HTTPS。未配置时禁用相关操作 |
| QB_MEDIA_ROOT | 普通 QB 内的媒体根目录，例如 /Media |
| QB_PATH_MAP、NAS_PATH_MAP | 依次把普通 QB 内目录映射到宿主机目录，再映射到工具容器。必须配合实际挂载 |
| DATA_DIR，默认 /data | downloads.sqlite3、settings.json、telegram/、hardlinks/、removals/ 和 tools/ |
| DOWNLOAD_DIR，默认 /downloads | 网页或 Bot 提交的视频链接，预期对应原 manual |
| TG_DOWNLOAD_DIR，默认 /download | Telegram 原生文件，预期对应原 tg |
| MAX_CONCURRENT | 默认 2，页面可修改为 1 至 16 |
| DOWNLOAD_PROXY、YT_WEBUI_PROXY | 分别控制视频任务和工具更新。配置 DOWNLOAD_PROXY 后新建任务默认使用代理，浏览器可显式选择直连。不要同时在 YTDLP_EXTRA_ARGS 中重复指定代理 |
| COOKIE_FILE、COOKIE_DIR | 默认从 /cookies 下选择只读 Netscape 文件，执行时使用临时副本 |
| YTDLP_EXTRA_ARGS | 默认 --impersonate chrome，仅允许管理员配置，不在此传入凭据 |
| YTDLP_ALLOW_UPDATE | 镜像中为 1，显式更新时从 pip 安装 yt-dlp 至新目录，检查版本后原子切换 tools/current，保留旧目录 |
| HARDLINK_SOURCE、HARDLINK_TARGET | 默认 /library/R18 和 /library/R18Link，必须来自同一文件系统的同一父挂载 |
| HARDLINK_STATE | 默认 DATA_DIR/hardlinks，复用 manager.sqlite3 |
| REMOVAL_ENABLED | 默认关闭资源删除功能；启用后删除不可整体回滚，需核对清单和日志 |
| TELEGRAM_ENABLED、TG_SESSION_DIR | 默认关闭，启用后使用目录中的 bot.session，默认 DATA_DIR/telegram |

Telegram 支持 API_ID、API_HASH、BOT_TOKEN、AUTHORIZED_USER_ID 和对应 TG_ 前缀别名。授权用户 ID 用逗号分隔，仅接受授权私聊中的文件及单条 HTTP(S) 链接。代理支持 TELEGRAM_PROXY 或原 TG_PROXY_HOST、PORT、TYPE、USERNAME、PASSWORD、RDNS 同前缀变量。修改 Telegram 配置后重启生效。原 Bot 的分类键盘、磁力链接、种子投递和自定义文件夹流程尚未迁入。

设置页输入的覆盖值会以权限 0600 存储在数据目录中，未加密。优先从现有私密环境注入凭据，保持整个目录私有。敏感字段 GET 只返回配置标记，PUT 留空保留，传 null 清除覆盖值并恢复环境默认值。下载历史包含原始链接，按私密数据保护。

## 番号删除

在「资源管理 → 番号删除」中输入完整番号。预览列出普通 QB 任务、源文件、硬链接、完整同名目录和其他文件。代码严格匹配，ABC-123 不会匹配 ABC-1234。仅允许普通 QB，不操作 PT QB。网页不再提供 JAV 版本检查或洗版，也不读取或清空原有洗版记录。Mac 上原独立工具可以继续使用。

- 默认仅预览。REMOVAL_ENABLED=true 才允许执行。启用前确认所有可访问免登录页面的客户端均可信。确认文字和二次弹窗用于防误操作，不能替代访问控制。
- QB 地址由环境变量 QB_URL 指定，必要时从原有私密配置提供 QBT_USERNAME、QBT_PASSWORD。NAS_PATH_MAP 使用下方宿主机和容器路径映射，保持原文件的设备号和 inode。JAVLINK_ROOT 默认 /media/JavLink，HARDLINK_TARGET 默认 /library/R18Link。执行时需要对应媒体库目录可写，源文件由 QB 自己删除。无需 Docker socket 和 SSH 私钥。
- 重输预览中的番号并再次确认后，服务重查清单，逐一删除 QB 任务和源文件，再核对硬链接关系与目录内容，最后移除整个番号目录，包括子目录、NFO、封面、预览片和其他文件。无同名目录时只处理没有其他硬链接的匹配任务。多处同名、来源不明、混合番号、链接数异常、符号链接或未完成任务会阻止执行。
- 删除不可撤销。跨 QB 和文件系统的操作无法整体回滚。中断时先检查 DATA_DIR/removals 下的私有执行日志、QB 和实际文件；应用不会自动重试。NAS 原洗版清单和事务历史可独立保留。

```json
{"/srv/downloads":"/library","/srv/media":"/media"}
```

## 迁移演练与回退

1. 先在隔离环境验证新版本，仅使用合成数据。单独取得生产切换授权后，记录旧镜像 ID、挂载、网络、端口、任务状态和写入权限。暂停入队并等待活跃任务结束。
2. 在旧服务停止写入后备份并校验旧数据目录，含 SQLite WAL/SHM、bot.session、manager.sqlite3、tasks.json 和 download-files.json。使用一致性副本演练，绝不同时打开同一 Telegram 会话。
3. LEGACY_YTDLP_TASKS 指向旧 tasks.json 只读副本，按 ID 跳过重复，历史未完成任务仅允许手动重试。LEGACY_TELEGRAM_TASKS 指向 download-files.json 只读副本，导入原生文件记录，旧未完成任务仅允许手动重试。旧独立日志和分片不迁入。核对数量后撤销两个导入变量，避免已删除记录被再次导入。
4. 保持原媒体位置不变。检查文件可见性和硬链接身份，核实历史数据库，先用测试内容验证真实下载及代理，逐项开放权限。未通过时停止新实例，确认会话释放后恢复旧服务及其独立状态。已写入的媒体及 QB 变化需要独立核对，镜像回退无法撤销文件删除。

### 离线导入

推荐单独运行迁移命令，避免长期挂载旧数据库或在新服务启动时反复导入。以下路径只用于隔离环境中已经校验的副本。不要把 NAS 的旧服务运行目录直接挂为新版数据目录。

```sh
python -m backend.migrate --target /data/new \
  --yt-tasks /legacy/yt/tasks.json \
  --telegram-tasks /legacy/tg/download-files.json \
  --hardlinks-db /legacy/links/manager.sqlite3
```

默认仅校验格式、任务标识、SQLite 完整性并输出计数。对照备份记录后，加 `--apply` 导入全新空目录。核验导入后的计数，启动时令 DATA_DIR 指向该目录，不再设置 LEGACY_*。历史未完成任务不会自动重放。工具不复制媒体、日志、Bot 会话或密钥。SQLite 源使用只读连接，含 WAL 的备份需要同时保留相应附属文件。硬链接记录包括设备号与 inode，首次挂载必须核对同一文件系统及原始文件身份。

## 验证

激活虚拟环境后执行 `python -m pytest -q`。测试使用临时目录、本地回环 HTTP 服务、真实 yt-dlp 与合成 DASH 音视频，外部服务用模拟对象替代。执行 `python tests/browser_smoke.py` 需要已构建的前端和本机 Google Chrome。镜像可用下列命令离线检查。

```sh
docker build -t media-toolbox:local .
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp --tmpfs /data:uid=1000,gid=1000 -i media-toolbox:local python - < tests/image_smoke.py
```

资源模块源自原 hardlink-manager 和 jav-version-preview，见 backend/resources/NOTICE.md。Telegram 接入使用 Telethon 库重新编写，未打包旧下载器仓库或其会话。
