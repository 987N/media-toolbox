"""Offline migration. Run with the old services stopped for a consistent snapshot."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from backend.downloads import service as queue
from backend.legacy import import_telegram


def read_rows(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("任务文件必须为数组")
    return rows


def sqlite_backup(source, destination=None):
    # mode=ro also includes committed WAL transactions in SQLite's backup.
    with contextlib.closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("旧硬链接数据库校验失败")
        tables = {row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"packages","files","meta"}
        if not required <= tables:
            raise ValueError("硬链接数据库缺少必要表")
        counts = {table: src.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                  for table in sorted(required | (tables & {"target_links"}))}
        if destination:
            with contextlib.closing(sqlite3.connect(destination)) as dest:
                src.backup(dest)
                if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("备份数据库校验失败")
                for table, count in counts.items():
                    if dest.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] != count:
                        raise ValueError("备份数量不一致")
    return counts


def plan(yt, telegram, hardlinks):
    counts = {}
    if yt:
        rows = read_rows(yt)
        ids = set()
        for row in rows:
            if not isinstance(row, dict) or not row.get("id") or not row.get("url"):
                raise ValueError("视频任务缺少 ID 或链接")
            queue.clean_url(row["url"])
            if row["id"] in ids:
                raise ValueError("视频任务 ID 重复")
            ids.add(row["id"])
        counts["video"] = len(ids)
    if telegram:
        rows = read_rows(telegram)
        ids = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("download_type", "file") != "file":
                raise ValueError("Telegram 记录类型不支持")
            try:
                key = (int(row["user_id"]), int(row["message_id"]))
            except (KeyError, TypeError, ValueError):
                raise ValueError("Telegram 记录缺少用户或消息 ID") from None
            if min(key) <= 0 or key in ids:
                raise ValueError("Telegram ID 无效或重复")
            ids.add(key)
        counts["telegram"] = len(ids)
    if hardlinks:
        counts["hardlinks"] = sqlite_backup(hardlinks)
    return counts


def migrate(target, yt=None, telegram=None, hardlinks=None, apply=False):
    sources = [p for p in (yt, telegram, hardlinks) if p]
    if not sources:
        raise ValueError("至少指定一个源文件")
    counts = plan(yt, telegram, hardlinks)
    if not apply:
        return counts
    target = target.absolute()
    if target.is_symlink() or any(p.is_symlink() for p in target.parents):
        raise ValueError("目标不能是符号链接")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError("目标目录必须为空")
    if any(p.resolve().is_relative_to(target.resolve()) for p in sources):
        raise ValueError("源文件不能位于目标目录")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Use a private staging directory. Publish only after all checks succeed.
    with tempfile.TemporaryDirectory(prefix=".migration-", dir=target) as tmp:
        root = Path(tmp)
        dbpath = root / "downloads.sqlite3"
        with contextlib.closing(sqlite3.connect(dbpath)) as db:
            db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        original = queue.DB
        try:
            queue.DB = dbpath
            if yt:
                queue.import_legacy(yt)
            if telegram:
                import_telegram(telegram, queue)
            with queue.connect() as db:
                # Old queued/running tasks must never be replayed at startup.
                for row in db.execute("SELECT id, data FROM tasks").fetchall():
                    task = json.loads(row["data"])
                    if task["status"] in ("queued", "running", "processing"):
                        task["status"] = "cancelled"
                        task["log"] = ["已导入旧任务，可手动重试"]
                        db.execute("UPDATE tasks SET data=? WHERE id=?", (json.dumps(task), row["id"]))
                total = db.execute("SELECT count(*) FROM tasks").fetchone()[0]
                if total != counts.get("video", 0) + counts.get("telegram", 0):
                    raise ValueError("任务导入数量不一致")
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("任务数据库校验失败")
        finally:
            queue.DB = original
        dbpath.chmod(0o600)
        if hardlinks:
            (root / "hardlinks").mkdir(mode=0o700)
            dest = root / "hardlinks" / "manager.sqlite3"
            sqlite_backup(hardlinks, dest)
            dest.chmod(0o600)
        # Refuse concurrent writes to the destination.
        if any(p != root for p in target.iterdir()):
            raise ValueError("目标目录在迁移期间发生变化")
        for entry in root.iterdir():
            os.rename(entry, target / entry.name)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--yt-tasks", type=Path)
    parser.add_argument("--telegram-tasks", type=Path)
    parser.add_argument("--hardlinks-db", type=Path)
    parser.add_argument("--apply", action="store_true", help="导入空目标目录")
    args = parser.parse_args()
    try:
        result = migrate(args.target, args.yt_tasks, args.telegram_tasks, args.hardlinks_db, args.apply)
    except Exception as exc:
        # Do not print file contents or URLs from exception messages.
        parser.exit(1, f"迁移失败 ({type(exc).__name__})，请检查源格式及目标目录\n")
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", "counts": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
