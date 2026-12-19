import asyncio
import contextlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import tempfile
import sqlite3
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from backend.config import settings
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api")
DB = Path(os.getenv("DOWNLOAD_DB", str(Path(os.getenv("DATA_DIR", "/data")) / "downloads.sqlite3")))
ROOT = Path(os.getenv("DOWNLOAD_DIR", "/downloads"))
YTDLP = os.getenv("YTDLP_BIN", "yt-dlp")
LIMIT = max(1, int(os.getenv("MAX_CONCURRENT", "2")))
DEFAULT_FORMAT = "bestvideo+bestaudio/best"
DEFAULT_TEMPLATE = "%(title).200B [%(id)s].%(ext)s"
_workers = {}
_processes = {}
_scheduler = None
_wake = None
_update_lock = asyncio.Lock()
_revision = 0


@contextlib.contextmanager
def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        db.execute("UPDATE tasks SET data=json_set(data,'$.status','queued') WHERE json_extract(data,'$.status') IN ('running','processing')")
    legacy = os.getenv("LEGACY_YTDLP_TASKS")
    if legacy:
        import_legacy(Path(legacy))
    telegram = os.getenv("LEGACY_TELEGRAM_TASKS")
    if telegram:
        from backend.legacy import import_telegram
        import_telegram(Path(telegram), sys.modules[__name__])


def import_legacy(path):
    """Import a read-only copy of the old tasks.json. Existing IDs are preserved."""
    if not path.is_file():
        return
    entries = json.loads(path.read_text())
    if not isinstance(entries, list):
        raise ValueError("旧任务文件必须是数组")
    for old in entries:
        if not isinstance(old, dict) or not old.get("id") or not old.get("url"):
            continue
        with connect() as db:
            if db.execute("SELECT 1 FROM tasks WHERE id=?", (old["id"],)).fetchone():
                continue
        try:
            url = clean_url(old["url"])
        except HTTPException:
            continue
        status = old.get("status", "failed")
        if status in ("queued", "running", "processing"):
            status = "cancelled"
        if status == "canceled":
            status = "cancelled"
        if status not in ("queued", "completed", "failed", "cancelled"):
            status = "failed"
        template = old.get("outputTemplate") or DEFAULT_TEMPLATE
        if "/" in template or "\\" in template or template in (".", ".."):
            template = DEFAULT_TEMPLATE
        task = {"id": old["id"], "url": url, "status": status, "source": source_for(url),
                "format": old.get("format") or DEFAULT_FORMAT, "outputTemplate": template,
                "createdAt": old.get("createdAt") or now(), "startedAt": old.get("startedAt"),
                "finishedAt": old.get("finishedAt"), "filename": Path(old.get("filename") or "").name,
                "progress": old.get("progress") or 0, "speed": "", "eta": "",
                "error": None, "log": [], "retryCount": old.get("retryCount") or 0}
        save(task)


def all_tasks():
    with connect() as db:
        return sorted((json.loads(row[0]) for row in db.execute("SELECT data FROM tasks")),
                      key=lambda t: t.get("createdAt", ""), reverse=True)


def get_task(task_id):
    with connect() as db:
        row = db.execute("SELECT data FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(404, "任务不存在")
    return json.loads(row[0])


def save(task):
    global _revision
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO tasks VALUES (?,?)", (task["id"], json.dumps(task, ensure_ascii=False)))
    _revision += 1


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def clean_url(value):
    try:
        u = urlsplit(value.strip())
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            raise ValueError()
        return urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))
    except ValueError:
        raise HTTPException(400, "仅支持不含凭据的 HTTP 或 HTTPS 链接")


@contextlib.contextmanager
def engine_args(proxy_enabled=False, cookies_enabled=False):
    # yt-dlp writes back cookies on exit. Keep mounted originals read-only.
    config = settings()
    with tempfile.TemporaryDirectory(prefix="media-toolbox-") as directory:
        args = ["--no-playlist", "--no-color", "--ignore-config"]
        proxy = config.get("download_proxy") if proxy_enabled is not False else None
        cookie = config.get("cookie_file") if cookies_enabled else None
        private_args = []
        if (proxy_enabled and not proxy) or (cookies_enabled and not cookie):
            raise HTTPException(400, "请先配置所选代理或 Cookie")
        if proxy:
            private_args += ["--proxy", proxy]
        if cookie:
            copied = Path(directory) / "cookies.txt"
            shutil.copyfile(cookie, copied)
            copied.chmod(0o600)
            private_args += ["--cookies", str(copied)]
        if private_args:
            config_file = Path(directory) / "yt-dlp.conf"
            config_file.write_text(shlex.join(private_args))
            config_file.chmod(0o600)
            args += ["--config-locations", str(config_file)]
        args += shlex.split(os.getenv("YTDLP_EXTRA_ARGS", "--impersonate chrome"))
        yield args


def source_for(url):
    host = (urlsplit(url).hostname or "").lower()
    return "Pornhub" if host == "pornhub.com" or host.endswith(".pornhub.com") else "Video"


class CreateTasks(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=100)
    url: str | None = None
    format: str = DEFAULT_FORMAT
    outputTemplate: str = DEFAULT_TEMPLATE
    proxy: bool | None = None
    cookies: bool = False


class ParseRequest(BaseModel):
    url: str
    proxy: bool | None = None
    cookies: bool = False


def human_size(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}"
        n /= 1024


def public(task):
    directory = os.getenv("TG_DOWNLOAD_DIR", "/download") if "chat_id" in task else str(ROOT)
    return {**task, "directory": directory, "title": task.get("title") or task.get("filename") or task["url"],
            "created_at": task.get("createdAt"), "size": task.get("size", "")}


@router.get("/tasks")
def list_tasks():
    return {"tasks": [public(t) for t in all_tasks()]}


@router.post("/tasks")
async def create_tasks(body: CreateTasks):
    urls = [part.strip() for value in ([body.url] if body.url else []) + body.urls
            for part in value.splitlines() if part.strip()]
    if len(urls) > 100:
        raise HTTPException(400, "一次最多 100 条链接")
    if not urls:
        raise HTTPException(400, "请输入下载链接")
    urls = [clean_url(url) for url in urls]
    cfg = settings()
    if body.proxy is None:
        body.proxy = bool(cfg.get("download_proxy"))
    if (body.proxy and not cfg.get("download_proxy")) or (body.cookies and not cfg.get("cookie_file")):
        raise HTTPException(400, "请先配置所选代理或 Cookie")
    if not body.format.strip() or not body.outputTemplate.strip():
        raise HTTPException(400, "格式和输出模板不能为空")
    # Output templates must stay within the configured download directory.
    template = body.outputTemplate
    if "/" in template or "\\" in template or template in (".", ".."):
        raise HTTPException(400, "输出模板不能包含目录")
    existing = {t["url"]: t for t in all_tasks() if t["status"] not in ("failed", "cancelled")}
    created, skipped = [], []
    for url in urls:
        if url in existing:
            skipped.append({"url": url, "reason": "already_exists", "taskId": existing[url]["id"]})
            continue
        task = {"id": str(uuid4()), "url": url, "format": body.format,
                "outputTemplate": template, "status": "queued", "progress": 0,
                "speed": "", "eta": "", "filename": "", "error": None,
                "log": [], "createdAt": now(), "startedAt": None, "finishedAt": None,
                "retryCount": 0, "source": source_for(url), "proxy": body.proxy, "cookies": body.cookies}
        save(task)
        existing[url] = task
        created.append(task)
    if _wake:
        _wake.set()
    return {"created": created, "skipped": skipped}


@router.get("/tasks/{task_id}")
def task_detail(task_id: str):
    return get_task(task_id)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    task = get_task(task_id)
    if task["status"] not in ("queued", "running", "processing"):
        raise HTTPException(409, "任务已结束")
    task.update(status="cancelled", finishedAt=now())
    save(task)
    proc = _processes.get(task_id)
    if proc and proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
    elif task_id in _workers:
        _workers[task_id].cancel()
    return task


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: str):
    task = get_task(task_id)
    if task["status"] not in ("failed", "cancelled") or task_id in _workers:
        raise HTTPException(409, "任务无法重试")
    task.update(status="queued", error=None, finishedAt=None, retryCount=0, retryAt=0)
    save(task)
    if _wake:
        _wake.set()
    return task


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str):
    global _revision
    task = get_task(task_id)
    if task["status"] in ("queued", "running", "processing") or task_id in _workers:
        raise HTTPException(409, "请先取消任务")
    with connect() as db:
        db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    _revision += 1
    return {"ok": True}


def log_line(task, line):
    # Avoid persisting URLs, cookies, proxy credentials or arbitrary tool output.
    line = re.sub(r"https?://\S+", "[url]", line)
    line = re.sub(r"(?i)(password|token|cookie|authorization|proxy)\s*[:=]\s*\S+", r"\1=[redacted]", line)
    task["log"] = (task.get("log", []) + [line[:1000]])[-100:]


async def run_task(task):
    task_id = task["id"]
    if get_task(task_id)["status"] != "queued":
        return
    task.update(status="running", startedAt=task.get("startedAt") or now(), error=None)
    save(task)
    try:
        if task.get("source") == "Telegram" and "chat_id" in task:
            from backend.telegram import download_media
            def progress(received, total):
                task["size"] = human_size(total) if total else ""
                task["progress"] = round(received * 100 / total, 1) if total else 0
                save(task)
            path = await download_media(task["chat_id"], task["message_id"], progress)
            if get_task(task_id)["status"] != "cancelled":
                task.update(status="completed", progress=100, filename=Path(path).name, finishedAt=now())
                save(task)
            return
        ROOT.mkdir(parents=True, exist_ok=True)
        with engine_args(task.get("proxy"), task.get("cookies")) as options:
            await run_video(task, options)
    except asyncio.CancelledError:
        proc = _processes.get(task_id)
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            await proc.wait()
        # Leave interrupted work queued for resumption on next startup.
        if get_task(task_id)["status"] != "cancelled":
            task["status"] = "queued"
            save(task)
        raise
    except Exception as exc:
        if get_task(task_id)["status"] != "cancelled":
            task.update(status="failed", error=type(exc).__name__, finishedAt=now())
            save(task)
    finally:
        _processes.pop(task_id, None)


def extraction_error(message):
    # Never pass through extractor output, which can include signed URLs or cookies.
    text = message.lower()
    if "age verification" in text or "verify your age" in text:
        return "站点要求完成年龄验证，当前无法获取视频。"
    if "unable to extract title" in text or "unable to extract video title" in text:
        return "未能读取视频标题，请检查站点是否要求年龄验证、登录，或页面结构是否变化。"
    if "login required" in text or "sign in to confirm" in text:
        return "站点要求登录，请检查授权状态。"
    if "requested format is not available" in text:
        return "所选画质不可用，请重新解析或选用最佳画质。"
    if "unsupported url" in text:
        return "此链接不受当前下载引擎支持。"
    return None


async def run_video(task, options):
    task_id = task["id"]
    args = [YTDLP, *options, "--newline", "--progress", "--continue",
            "--no-simulate", "--print", "after_move:FINAL:%(filepath)s",
            "--print", "before_dl:TITLE:%(title)s", "--no-overwrites",
            "--merge-output-format", "mp4", "-f", task["format"],
            "-o", str(ROOT / task["outputTemplate"]), "--", task["url"]]
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                               stderr=asyncio.subprocess.STDOUT)
    _processes[task_id] = proc
    if get_task(task_id)["status"] == "cancelled":
        proc.terminate()
    failure = None
    while line := await proc.stdout.readline():
        line = line.decode(errors="replace").strip()
        if not line:
            continue
        if get_task(task_id)["status"] == "cancelled":
            break
        if line.startswith("FINAL:"):
            task["filename"] = Path(line[6:]).name
            final = ROOT / task["filename"]
            if final.is_file() and not final.is_symlink():
                task["size"] = human_size(final.stat().st_size)
            continue
        if line.startswith("TITLE:"):
            task["title"] = line[6:]
            continue
        if line.startswith("ERROR:"):
            failure = extraction_error(line) or failure
        log_line(task, line)
        match = re.search(r"\[download\]\s+([\d.]+)%", line)
        if match:
            task["progress"] = float(match.group(1))
            size = re.search(r" of +~? *([0-9.]+[a-zA-Z]+)", line)
            if size:
                task["size"] = size.group(1)
            speed = re.search(r"\bat\s+(\S+)", line)
            eta = re.search(r"\bETA\s+(\S+)", line)
            task["speed"] = speed.group(1) if speed else ""
            task["eta"] = eta.group(1) if eta else ""
        dest = re.search(r"\[download\] Destination: (.+)", line)
        if dest:
            task["filename"] = Path(dest.group(1)).name
        if "[Merger]" in line:
            task["status"] = "processing"
        save(task)
    code = await proc.wait()
    if get_task(task_id)["status"] != "cancelled":
        if code == 0:
            task.update(status="completed", progress=100, speed="", eta="", finishedAt=now())
        elif failure:
            task.update(status="failed", error=failure, finishedAt=now())
        else:
            retries = task.get("retryCount", 0)
            if retries < 3:
                task.update(status="queued", error=f"yt-dlp 退出码 {code}",
                            retryCount=retries + 1, retryAt=time.time() + 3)
            else:
                task.update(status="failed", error=f"yt-dlp 退出码 {code}", finishedAt=now())
        save(task)


async def schedule():
    while not asyncio.current_task().cancelling():
        if _wake:
            _wake.clear()
        for task in reversed(all_tasks()):
            if len(_workers) >= max(1, int(settings().get("concurrency", LIMIT))):
                break
            if (task["status"] != "queued" or task["id"] in _workers
                    or task.get("retryAt", 0) > time.time()):
                continue
            task_id = task["id"]
            worker = asyncio.create_task(run_task(task))
            _workers[task_id] = worker
            def done(future, key=task_id):
                _workers.pop(key, None)
                if not future.cancelled():
                    future.exception()
                if _wake:
                    _wake.set()
            worker.add_done_callback(done)
        try:
            async with asyncio.timeout(1):
                await _wake.wait()
        except asyncio.TimeoutError:
            pass


async def start():
    global _scheduler, _wake
    if _scheduler:
        return
    initialize()
    _wake = asyncio.Event()
    _scheduler = asyncio.create_task(schedule())


async def stop():
    global _scheduler, _wake
    if _scheduler:
        _scheduler.cancel()
        await asyncio.gather(_scheduler, return_exceptions=True)
    workers = list(_workers.values())
    for worker in workers:
        worker.cancel()
    await asyncio.gather(*workers, return_exceptions=True)
    _workers.clear()
    _scheduler = _wake = None


@router.get("/events")
async def events():
    async def stream():
        previous = None
        while True:
            payload = _revision
            if payload != previous:
                yield "data: updated\n\n"
                previous = payload
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/files")
def files():
    result = []
    for root, source in ((ROOT, "Video"), (Path(os.getenv("TG_DOWNLOAD_DIR", "/download")), "Telegram")):
        if not root.is_dir():
            continue
        for path in root.iterdir():
            if path.name.startswith(".") or path.suffix in {".part", ".ytdl", ".temp"}:
                continue
            if path.is_file() and not path.is_symlink():
                with contextlib.suppress(FileNotFoundError):
                    stat = path.stat()
                    result.append({"name": path.name, "size": human_size(stat.st_size), "source": source,
                                   "mtime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))})
    return {"files": sorted(result, key=lambda f: f["mtime"], reverse=True)}


async def command_output(args, timeout=60):
    try:
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.PIPE)
    except OSError:
        raise HTTPException(503, "yt-dlp 未安装")
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise HTTPException(504, "命令超时")
    if proc.returncode:
        raise HTTPException(502, extraction_error(err.decode(errors="replace")) or "yt-dlp 执行失败")
    return out.decode(errors="replace")


@router.post("/parse")
async def parse(body: ParseRequest):
    url = clean_url(body.url)
    with engine_args(body.proxy, body.cookies) as options:
        out = await command_output([YTDLP, *options, "--dump-single-json", "--skip-download", "--", url], 120)
    try:
        info = json.loads(out)
    except ValueError:
        raise HTTPException(502, "视频信息解析失败")
    formats = []
    for f in info.get("formats", []):
        ident = f.get("format_id")
        if not ident or f.get("vcodec") == "none":
            continue
        # Video-only formats need an audio stream for the final file.
        selector = f"{ident}+bestaudio/{ident}" if f.get("acodec") == "none" else ident
        label = " · ".join(str(v) for v in
                (f.get("format_note") or f.get("resolution"), f.get("ext"), ident) if v)
        formats.append({"id": selector, "label": label})
    thumbnail = info.get("thumbnail") or ""
    return {"title": info.get("title"), "formats": formats,
            "thumbnail": thumbnail if thumbnail.startswith("https://") else ""}


@router.get("/ytdlp/version")
async def version():
    return {"version": (await command_output([YTDLP, "--version"], 10)).strip()}


@router.post("/ytdlp/update")
async def update():
    if os.getenv("YTDLP_ALLOW_UPDATE") != "1":
        raise HTTPException(409, "请通过更新容器镜像升级 yt-dlp")
    async with _update_lock:
        tools = Path(os.getenv("DATA_DIR", "/data")) / "tools"
        releases = tools / "releases"
        releases.mkdir(parents=True, exist_ok=True)
        release = releases / str(uuid4())
        release.mkdir()
        env = os.environ.copy()
        proxy = settings().get("update_proxy")
        if proxy:
            env.update(HTTPS_PROXY=proxy, HTTP_PROXY=proxy, https_proxy=proxy, http_proxy=proxy)
        async def execute(*args):
            try:
                proc = await asyncio.create_subprocess_exec(*args, env=env,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                out, _ = await asyncio.wait_for(proc.communicate(), 300)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise HTTPException(504, "工具更新超时")
            except OSError:
                raise HTTPException(503, "无法启动更新程序")
            if proc.returncode:
                raise HTTPException(502, "工具更新失败，已保留原版本")
            return out.decode(errors="replace").strip()
        link = tools / (".current-" + str(uuid4()))
        try:
            await execute(sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                          "--no-deps", "--target", str(release), "yt-dlp")
            env["PYTHONPATH"] = str(release) + os.pathsep + env.get("PYTHONPATH", "")
            version_string = await execute(sys.executable, "-m", "yt_dlp", "--version")
            if not re.fullmatch(r"[0-9][0-9A-Za-z.+_-]*", version_string):
                raise HTTPException(502, "新版本校验失败")
            link.symlink_to(release.resolve(), target_is_directory=True)
            os.replace(link, tools / "current")
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                link.unlink()
            shutil.rmtree(release, ignore_errors=True)
            raise
        return {"version": version_string}


def enqueue(url, source="Telegram"):
    url = clean_url(url)
    for task in all_tasks():
        if task["url"] == url and task["status"] not in ("failed", "cancelled"):
            return task["id"]
    task = {"id": str(uuid4()), "url": url, "format": DEFAULT_FORMAT, "proxy": bool(settings().get("download_proxy")),
            "outputTemplate": DEFAULT_TEMPLATE, "status": "queued", "progress": 0,
            "speed": "", "eta": "", "filename": "", "error": None, "log": [],
            "createdAt": now(), "startedAt": None, "finishedAt": None,
            "retryCount": 0, "source": source_for(url) if source == "Video" else source}
    save(task)
    if _wake:
        _wake.set()
    return task["id"]


def enqueue_media(chat_id, message_id, title):
    for task in all_tasks():
        if (task.get("chat_id"), task.get("message_id")) == (chat_id, message_id) and task["status"] not in ("failed", "cancelled"):
            return task["id"]
    task = {"id": str(uuid4()), "url": "", "title": title, "chat_id": chat_id,
            "message_id": message_id, "source": "Telegram", "format": "",
            "status": "queued", "progress": 0, "speed": "", "eta": "",
            "filename": "", "error": None, "log": [], "createdAt": now(),
            "startedAt": None, "finishedAt": None, "retryCount": 0}
    save(task)
    if _wake:
        _wake.set()
    return task["id"]
