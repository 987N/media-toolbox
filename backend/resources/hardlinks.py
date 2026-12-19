"""Small, qBittorrent-independent hard-link manager for two sibling folders."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


SOURCE = Path(os.environ.get("SOURCE_DIR", "/data/R18"))
TARGET = Path(os.environ.get("TARGET_DIR", "/data/R18Link"))
STATE = Path(os.environ.get("STATE_DIR", "/state"))
PORT = int(os.environ.get("PORT", "8340"))
STATIC = Path(__file__).with_name("static")


class ManagerError(Exception):
    pass


class Manager:
    def __init__(self, source: Path, target: Path, state: Path):
        self.source = source
        self.target = target
        self.state = state
        self.lock = threading.RLock()
        if source.is_symlink() or target.is_symlink() or not source.is_dir() or not target.is_dir():
            raise ManagerError("源目录和目标目录必须已存在，容器不会替你创建业务目录")
        if source.resolve() == target.resolve() or source.resolve() in target.resolve().parents or target.resolve() in source.resolve().parents:
            raise ManagerError("源目录与目标目录必须相互独立")
        if source.stat().st_dev != target.stat().st_dev:
            raise ManagerError("源目录与目标目录不在同一文件系统，无法创建硬链接")
        state.mkdir(parents=True, exist_ok=True)
        self.db_path = state / "manager.sqlite3"
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS packages (
                    name TEXT PRIMARY KEY,
                    initial INTEGER NOT NULL,
                    approved_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS files (
                    path TEXT PRIMARY KEY,
                    package TEXT NOT NULL REFERENCES packages(name),
                    state TEXT NOT NULL,
                    ever_linked INTEGER NOT NULL DEFAULT 0,
                    source_present INTEGER NOT NULL DEFAULT 1,
                    size INTEGER NOT NULL DEFAULT 0,
                    source_dev INTEGER,
                    source_ino INTEGER,
                    target_dev INTEGER,
                    target_ino INTEGER,
                    error TEXT
                );
                CREATE INDEX IF NOT EXISTS files_package ON files(package);
                CREATE TABLE IF NOT EXISTS target_links (
                    source_path TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    target_dev INTEGER NOT NULL,
                    target_ino INTEGER NOT NULL,
                    PRIMARY KEY(source_path, target_path)
                );
                CREATE INDEX IF NOT EXISTS target_links_source ON target_links(source_path);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(files)")}
            if "source_dev" not in columns:
                db.execute("ALTER TABLE files ADD COLUMN source_dev INTEGER")
            if "source_ino" not in columns:
                db.execute("ALTER TABLE files ADD COLUMN source_ino INTEGER")
            if "ever_linked" not in columns:
                db.execute("ALTER TABLE files ADD COLUMN ever_linked INTEGER NOT NULL DEFAULT 0")

    @staticmethod
    def _ordered_targets(source_relative, targets):
        return sorted(targets, key=lambda target: (target != source_relative, target.casefold(), target))

    @staticmethod
    def _replace_target_links(db, source_relative, targets, target_info_by_path):
        db.execute("DELETE FROM target_links WHERE source_path=?", (source_relative,))
        for target_relative in targets:
            info = target_info_by_path[target_relative]
            db.execute(
                "INSERT INTO target_links(source_path, target_path, target_dev, target_ino) VALUES (?, ?, ?, ?)",
                (source_relative, target_relative, info.st_dev, info.st_ino),
            )

    def _target_inode_index(self):
        """Return visible target paths indexed by inode, with their lstat data."""
        found = {}
        def fail_walk(error):
            raise ManagerError(f"无法完整扫描目标目录：{error.strerror or str(error)}") from error

        for root, dirs, files in os.walk(self.target, topdown=True, followlinks=False, onerror=fail_walk):
            visible_dirs = []
            for name in dirs:
                if name.startswith("."):
                    continue
                path = Path(root) / name
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise ManagerError(f"无法读取目标目录项 {path.relative_to(self.target)}：{exc.strerror or str(exc)}") from exc
                if stat.S_ISDIR(info.st_mode):
                    visible_dirs.append(name)
            dirs[:] = visible_dirs
            for name in files:
                if name.startswith("."):
                    continue
                path = Path(root) / name
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise ManagerError(f"无法读取目标文件 {path.relative_to(self.target)}：{exc.strerror or str(exc)}") from exc
                if stat.S_ISREG(info.st_mode):
                    relative = path.relative_to(self.target).as_posix()
                    found.setdefault((info.st_dev, info.st_ino), {})[relative] = info
        return found

    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _source_files(self):
        """Return visible first-level entries and their visible files."""
        found = {}
        for entry in os.scandir(self.source):
            if entry.name.startswith("."):
                continue
            found[entry.name] = self._source_entry(entry.name)
        return found

    def _source_entry(self, name):
        """Read only one visible first-level source entry."""
        root = self.source / name
        try:
            root_info = root.lstat()
        except FileNotFoundError:
            return []
        if stat.S_ISLNK(root_info.st_mode):
            return [(name, root_info, "源路径是符号链接")]
        if stat.S_ISREG(root_info.st_mode):
            return [(name, root_info, None)]
        if not stat.S_ISDIR(root_info.st_mode):
            return [(name, root_info, "源路径不是普通文件或目录")]

        rows = []
        for root_path, dirs, files in os.walk(root, followlinks=False):
            safe_dirs = []
            for dirname in dirs:
                if dirname.startswith("."):
                    continue
                path = Path(root_path) / dirname
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode):
                    rows.append((path.relative_to(self.source).as_posix(), info, "源目录包含符号链接"))
                elif stat.S_ISDIR(info.st_mode):
                    safe_dirs.append(dirname)
            dirs[:] = safe_dirs
            for filename in files:
                if filename.startswith("."):
                    continue
                path = Path(root_path) / filename
                info = path.lstat()
                error = None if stat.S_ISREG(info.st_mode) else "源文件不是普通文件（不支持符号链接）"
                rows.append((path.relative_to(self.source).as_posix(), info, error))
        return rows

    @staticmethod
    def _visible_relative(relative: str):
        return all(not part.startswith(".") for part in Path(relative).parts)

    @staticmethod
    def _validate_relative(relative: str):
        if not isinstance(relative, str) or not relative or "\x00" in relative:
            raise ManagerError("无效文件路径")
        path = Path(relative)
        if path.is_absolute() or any(part in (".", "..", "") for part in path.parts):
            raise ManagerError("无效文件路径")
        return path

    def _target_file(self, relative: str):
        relative_path = self._validate_relative(relative)
        try:
            root_info = self.target.lstat()
        except FileNotFoundError as exc:
            raise ManagerError("目标根目录已不存在") from exc
        if not stat.S_ISDIR(root_info.st_mode):
            raise ManagerError("目标根目录不是普通目录，拒绝跟随符号链接")
        path = self.target
        for part in relative_path.parts:
            path = path / part
            if path.is_symlink():
                raise ManagerError("目标路径包含符号链接")
        return path

    def _target_info(self, relative: str):
        path = self._target_file(relative)
        try:
            return path.lstat()
        except FileNotFoundError:
            return None

    def _source_info(self, relative_path: Path):
        """lstat every source path component so a swapped symlink is rejected."""
        try:
            root_info = self.source.lstat()
        except FileNotFoundError as exc:
            raise ManagerError("源目录已不存在") from exc
        if not stat.S_ISDIR(root_info.st_mode):
            raise ManagerError("源目录不是普通目录，拒绝跟随符号链接")
        path = self.source
        for part in relative_path.parts[:-1]:
            path = path / part
            try:
                info = path.lstat()
            except FileNotFoundError as exc:
                raise ManagerError("源文件已不存在，无法建链") from exc
            if not stat.S_ISDIR(info.st_mode):
                raise ManagerError("源路径包含符号链接或非目录组件")
        path = path / relative_path.parts[-1]
        try:
            info = path.lstat()
        except FileNotFoundError as exc:
            raise ManagerError("源文件已不存在，无法恢复") from exc
        if not stat.S_ISREG(info.st_mode):
            raise ManagerError("源文件不是普通文件")
        return path, info

    def scan(self):
        with self.lock:
            found = self._source_files()
            target_index = self._target_inode_index()
            with self._db() as db:
                first = db.execute("SELECT 1 FROM meta WHERE key='initialized'").fetchone() is None
                db.execute("UPDATE files SET source_present=0")
                seen_paths = set()
                for package, entries in found.items():
                    db.execute("INSERT OR IGNORE INTO packages(name, initial) VALUES (?, ?)", (package, int(first)))
                    for relative, info, scan_error in entries:
                        seen_paths.add(relative)
                        row = db.execute("SELECT state, ever_linked FROM files WHERE path=?", (relative,)).fetchone()
                        try:
                            target_info = self._target_info(relative)
                            target_path_error = None
                        except ManagerError:
                            target_info = None
                            target_path_error = "目标路径包含符号链接"
                        regular_source = stat.S_ISREG(info.st_mode) and scan_error is None
                        inode_key = (info.st_dev, info.st_ino) if regular_source else None
                        matches = target_index.get(inode_key, {}) if inode_key else {}
                        targets = self._ordered_targets(relative, matches)
                        self._replace_target_links(db, relative, targets, matches)
                        same = bool(matches)
                        if row is None:
                            state = "conflict" if scan_error or (not same and (target_path_error or target_info)) else ("linked" if same else ("baseline" if first else "pending"))
                            preferred_info = matches[targets[0]] if targets else None
                            db.execute(
                                "INSERT INTO files(path, package, state, ever_linked, source_present, size, source_dev, source_ino, target_dev, target_ino, error) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)",
                                (relative, package, state, int(same), info.st_size, info.st_dev if regular_source else None, info.st_ino if regular_source else None, preferred_info.st_dev if preferred_info else None, preferred_info.st_ino if preferred_info else None, scan_error or (target_path_error if not same else None) or ("目标位置已有不同文件，不会覆盖" if target_info and not same else None)),
                            )
                        else:
                            old_state = row["state"]
                            if scan_error:
                                state, error = "conflict", scan_error
                            elif same:
                                state, error = "linked", None
                            elif target_path_error:
                                state, error = "conflict", target_path_error
                            elif target_info is None:
                                state = "excluded" if row["ever_linked"] else ("baseline" if old_state == "baseline" or db.execute("SELECT initial FROM packages WHERE name=?", (package,)).fetchone()[0] else "pending")
                                error = None
                            else:
                                state, error = "conflict", "目标位置已有不同文件，不会覆盖"
                            preferred_info = matches[targets[0]] if targets else None
                            db.execute("UPDATE files SET package=?, source_present=1, size=?, source_dev=?, source_ino=?, state=?, ever_linked=MAX(ever_linked, ?), error=?, target_dev=?, target_ino=? WHERE path=?",
                                (package, info.st_size, info.st_dev if regular_source else None, info.st_ino if regular_source else None, state, int(same), error, preferred_info.st_dev if preferred_info else None, preferred_info.st_ino if preferred_info else None, relative))

                # Retain vanished sources only while at least one visible target inode still matches.
                stale_rows = db.execute(
                    "SELECT path, package, source_dev, source_ino, target_dev, target_ino FROM files WHERE source_present=0"
                ).fetchall()
                for row in stale_rows:
                    if row["path"] in seen_paths:
                        continue
                    device = row["source_dev"] if row["source_dev"] is not None else row["target_dev"]
                    inode = row["source_ino"] if row["source_ino"] is not None else row["target_ino"]
                    matches = target_index.get((device, inode), {}) if device is not None and inode is not None else {}
                    targets = self._ordered_targets(row["path"], matches)
                    self._replace_target_links(db, row["path"], targets, matches)
                    if targets:
                        preferred_info = matches[targets[0]]
                        db.execute(
                            "UPDATE files SET state='linked', ever_linked=1, error=NULL, target_dev=?, target_ino=? WHERE path=?",
                            (preferred_info.st_dev, preferred_info.st_ino, row["path"]),
                        )
                    else:
                        db.execute("DELETE FROM target_links WHERE source_path=?", (row["path"],))
                        db.execute("DELETE FROM files WHERE path=?", (row["path"],))
                db.execute("DELETE FROM packages WHERE NOT EXISTS (SELECT 1 FROM files WHERE files.package=packages.name)")
                if first:
                    db.execute("INSERT INTO meta(key, value) VALUES ('initialized', '1')")

    def _target_context(self):
        target_info = self.target.lstat()
        if not stat.S_ISDIR(target_info.st_mode):
            raise ManagerError("目标根目录不是普通目录")
        return {"device": target_info.st_dev, "directories": {".": self.target}}

    def _target_parent(self, relative_path: Path, context):
        parent = self.target
        relative_parts = []
        for part in relative_path.parts[:-1]:
            relative_parts.append(part)
            key = "/".join(relative_parts)
            if key in context["directories"]:
                parent = context["directories"][key]
                continue
            parent = parent / part
            try:
                info = parent.lstat()
            except FileNotFoundError:
                try:
                    parent.mkdir()
                except FileExistsError:
                    pass
                info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise ManagerError("目标位置被文件或符号链接占用")
            if info.st_dev != context["device"]:
                raise ManagerError("源文件与目标位置不在同一文件系统，无法创建硬链接")
            context["directories"][key] = parent
        return parent

    def _link(self, db, relative: str, context=None):
        relative_path = self._validate_relative(relative)
        source, info = self._source_info(relative_path)
        context = context or self._target_context()
        if info.st_dev != context["device"]:
            raise ManagerError("源文件与目标目录不在同一文件系统，无法创建硬链接")
        target = self._target_file(relative)
        parent = self._target_parent(relative_path, context)
        existing = self._target_info(relative)
        if existing:
            if not stat.S_ISREG(existing.st_mode) or (existing.st_dev, existing.st_ino) != (info.st_dev, info.st_ino):
                raise ManagerError("目标位置已有不同文件，不会覆盖")
        else:
            if parent.stat().st_dev != info.st_dev:
                raise ManagerError("源文件与目标位置不在同一文件系统，无法创建硬链接")
            try:
                os.link(source, target, follow_symlinks=False)
            except OSError as exc:
                raise ManagerError(f"创建硬链接失败：{exc.strerror}") from exc
            existing = target.lstat()
            if not stat.S_ISREG(existing.st_mode) or (existing.st_dev, existing.st_ino) != (info.st_dev, info.st_ino):
                raise ManagerError("创建后目标内容与源文件不一致")
        db.execute(
            "INSERT OR REPLACE INTO target_links(source_path, target_path, target_dev, target_ino) VALUES (?, ?, ?, ?)",
            (relative, relative, existing.st_dev, existing.st_ino),
        )
        db.execute("UPDATE files SET state='linked', ever_linked=1, source_present=1, source_dev=?, source_ino=?, target_dev=?, target_ino=?, error=NULL WHERE path=?",
                   (info.st_dev, info.st_ino, existing.st_dev, existing.st_ino, relative))

    def _validated_links(self, db, source_path, device, inode):
        valid = []
        rows = db.execute(
            "SELECT target_path, target_dev, target_ino FROM target_links WHERE source_path=? ORDER BY target_path",
            (source_path,),
        ).fetchall()
        for row in rows:
            relative = row["target_path"]
            if not self._visible_relative(relative):
                db.execute("DELETE FROM target_links WHERE source_path=? AND target_path=?", (source_path, relative))
                continue
            try:
                target = self._target_file(relative)
                info = target.lstat()
            except (ManagerError, FileNotFoundError):
                db.execute("DELETE FROM target_links WHERE source_path=? AND target_path=?", (source_path, relative))
                continue
            if stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == (device, inode) == (row["target_dev"], row["target_ino"]):
                valid.append((relative, info))
            else:
                db.execute("DELETE FROM target_links WHERE source_path=? AND target_path=?", (source_path, relative))
        return valid

    def _refresh_package(self, db, package):
        if not isinstance(package, str) or not package or package.startswith(".") or "/" in package or "\\" in package:
            raise ManagerError("找不到这个一级条目")
        package_row = db.execute("SELECT initial FROM packages WHERE name=?", (package,)).fetchone()
        if package_row is None:
            raise ManagerError("找不到这个下载包")

        entries = self._source_entry(package)
        found_paths = {relative for relative, _, _ in entries}
        old_rows = db.execute(
            "SELECT path, state, ever_linked, source_dev, source_ino, target_dev, target_ino FROM files WHERE package=?",
            (package,),
        ).fetchall()
        for row in old_rows:
            if row["path"] in found_paths:
                continue
            db.execute("UPDATE files SET source_present=0 WHERE path=?", (row["path"],))
            device = row["source_dev"] if row["source_dev"] is not None else row["target_dev"]
            inode = row["source_ino"] if row["source_ino"] is not None else row["target_ino"]
            links = self._validated_links(db, row["path"], device, inode) if device is not None and inode is not None else []
            if links:
                preferred = next((link for link in links if link[0] == row["path"]), links[0])
                db.execute("UPDATE files SET state='linked', ever_linked=1, target_dev=?, target_ino=?, error=NULL WHERE path=?",
                           (preferred[1].st_dev, preferred[1].st_ino, row["path"]))
            else:
                db.execute("DELETE FROM files WHERE path=?", (row["path"],))

        for relative, info, scan_error in entries:
            old = db.execute("SELECT state, ever_linked FROM files WHERE path=?", (relative,)).fetchone()
            regular_source = stat.S_ISREG(info.st_mode) and scan_error is None
            device, inode = (info.st_dev, info.st_ino) if regular_source else (None, None)
            links = self._validated_links(db, relative, device, inode) if regular_source else []
            try:
                same_path = self._target_info(relative)
                target_path_error = None
            except ManagerError:
                same_path = None
                target_path_error = "目标路径包含符号链接"
            if regular_source and same_path and stat.S_ISREG(same_path.st_mode) and (same_path.st_dev, same_path.st_ino) == (device, inode):
                if not any(target_relative == relative for target_relative, _ in links):
                    db.execute("INSERT OR REPLACE INTO target_links(source_path, target_path, target_dev, target_ino) VALUES (?, ?, ?, ?)",
                               (relative, relative, same_path.st_dev, same_path.st_ino))
                    links.append((relative, same_path))
            if links:
                preferred = next((link for link in links if link[0] == relative), links[0])
                state, error = "linked", None
            elif scan_error:
                state, error = "conflict", scan_error
            elif target_path_error:
                state, error = "conflict", target_path_error
            elif same_path:
                state, error = "conflict", "目标位置已有不同文件，不会覆盖"
            elif old and old["ever_linked"]:
                state, error = "excluded", None
            else:
                state, error = (old["state"] if old and old["state"] == "baseline" else "pending"), None
            target_info = preferred[1] if links else None
            db.execute(
                "INSERT INTO files(path, package, state, ever_linked, source_present, size, source_dev, source_ino, target_dev, target_ino, error) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET package=excluded.package, state=excluded.state, ever_linked=MAX(files.ever_linked, excluded.ever_linked), source_present=1, size=excluded.size, source_dev=excluded.source_dev, source_ino=excluded.source_ino, target_dev=excluded.target_dev, target_ino=excluded.target_ino, error=excluded.error",
                (relative, package, state, int(bool(links)), info.st_size, device, inode, target_info.st_dev if target_info else None, target_info.st_ino if target_info else None, error),
            )

        has_source_entry = (self.source / package).exists() or (self.source / package).is_symlink()
        has_records = db.execute("SELECT 1 FROM files WHERE package=? LIMIT 1", (package,)).fetchone() is not None
        if not has_source_entry and not has_records:
            db.execute("DELETE FROM packages WHERE name=?", (package,))
        return has_records or has_source_entry

    def confirm(self, package: str):
        with self.lock, self._db() as db:
            if not self._refresh_package(db, package):
                raise ManagerError("找不到这个下载包")
            rows = db.execute("SELECT path FROM files WHERE package=? AND source_present=1 AND state IN ('pending', 'baseline', 'conflict') ORDER BY path", (package,)).fetchall()
            linked, errors = 0, []
            context = self._target_context()
            for row in rows:
                relative = row["path"]
                try:
                    self._link(db, relative, context)
                    linked += 1
                except ManagerError as exc:
                    db.execute("UPDATE files SET state='conflict', error=? WHERE path=?", (str(exc), relative))
                    errors.append(f"{relative}: {exc}")
            db.execute("UPDATE packages SET approved_at=? WHERE name=?", (int(time.time()), package))
            return {"linked": linked, "errors": errors}

    def remove_package(self, package: str):
        with self.lock, self._db() as db:
            if not isinstance(package, str) or not package or package.startswith(".") or "/" in package or "\\" in package:
                raise ManagerError("找不到这个一级条目")
            links = db.execute(
                "SELECT DISTINCT tl.target_path, tl.target_dev, tl.target_ino "
                "FROM target_links AS tl JOIN files AS f ON f.path=tl.source_path "
                "WHERE f.package=? ORDER BY tl.target_path",
                (package,),
            ).fetchall()
            if not links:
                raise ManagerError("这个一级条目当前没有受管理的目标链接")

            targets = []
            seen = {}
            for row in links:
                relative = row["target_path"]
                signature = (row["target_dev"], row["target_ino"])
                if not self._visible_relative(relative):
                    raise ManagerError("目标记录包含隐藏路径，本次未移除任何链接")
                if relative in seen and seen[relative] != signature:
                    raise ManagerError("目标记录不一致，本次未移除任何链接")
                seen[relative] = signature
                target = self._target_file(relative)
                try:
                    info = target.lstat()
                except FileNotFoundError:
                    info = None
                if info is None or not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != signature:
                    raise ManagerError("目标内容已改变或不存在，本次未移除任何链接")
                targets.append((relative, target))

            removed, errors = 0, []
            for relative, target in targets:
                try:
                    self._unlink_target(target)
                    removed += 1
                    affected = [row[0] for row in db.execute("SELECT source_path FROM target_links WHERE target_path=?", (relative,))]
                    db.execute("DELETE FROM target_links WHERE target_path=?", (relative,))
                    for source_path in affected:
                        remaining = db.execute("SELECT target_path, target_dev, target_ino FROM target_links WHERE source_path=? ORDER BY target_path LIMIT 1", (source_path,)).fetchone()
                        if remaining:
                            db.execute("UPDATE files SET state='linked', target_dev=?, target_ino=? WHERE path=?", (remaining["target_dev"], remaining["target_ino"], source_path))
                        else:
                            try:
                                self._source_info(self._validate_relative(source_path))
                                source_present = True
                            except ManagerError:
                                source_present = False
                            if source_present:
                                db.execute("UPDATE files SET state='excluded', source_present=1, target_dev=NULL, target_ino=NULL, error=NULL WHERE path=?", (source_path,))
                            else:
                                db.execute("DELETE FROM files WHERE path=?", (source_path,))
                    self._remove_empty_parents(target.parent)
                except OSError as exc:
                    errors.append(f"{relative}: {exc.strerror or str(exc)}")
            if errors:
                self._refresh_package(db, package)
            else:
                for row in db.execute("SELECT path FROM files WHERE package=?", (package,)).fetchall():
                    try:
                        self._source_info(self._validate_relative(row["path"]))
                        source_present = True
                    except ManagerError:
                        source_present = False
                    if source_present:
                        remaining = db.execute("SELECT target_path FROM target_links WHERE source_path=? LIMIT 1", (row["path"],)).fetchone()
                        if remaining is None:
                            db.execute("UPDATE files SET state='excluded', source_present=1, target_dev=NULL, target_ino=NULL, error=NULL WHERE path=?", (row["path"],))
                    else:
                        db.execute("DELETE FROM files WHERE path=?", (row["path"],))
                db.execute("DELETE FROM packages WHERE name=? AND NOT EXISTS (SELECT 1 FROM files WHERE package=?)", (package, package))
            return {"removed": removed, "errors": errors}

    @staticmethod
    def _unlink_target(target):
        target.unlink()

    def _remove_empty_parents(self, parent):
        while parent != self.target and self.target in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    def restore_package(self, package: str):
        with self.lock, self._db() as db:
            if not isinstance(package, str) or package.startswith("."):
                raise ManagerError("找不到这个一级条目")
            rows = db.execute(
                "SELECT path, source_present FROM files WHERE package=? AND state='excluded' ORDER BY path",
                (package,),
            ).fetchall()
            rows = [row for row in rows if self._visible_relative(row["path"])]
            if not rows:
                raise ManagerError("这个一级条目当前没有可恢复的链接")
            if any(not row["source_present"] for row in rows):
                raise ManagerError("部分源内容已不存在，无法恢复整个一级条目")
            restored, errors = 0, []
            for row in rows:
                try:
                    self._link(db, row["path"])
                    restored += 1
                except ManagerError as exc:
                    db.execute("UPDATE files SET state='conflict', error=? WHERE path=?", (str(exc), row["path"]))
                    errors.append(str(exc))
            return {"restored": restored, "errors": errors}

    def snapshot(self):
        with self.lock, self._db() as db:
            packages = []
            for package in db.execute("SELECT * FROM packages ORDER BY name COLLATE NOCASE"):
                if package["name"].startswith("."):
                    continue
                files = [dict(row) for row in db.execute("SELECT path, state, ever_linked, source_present, size, error FROM files WHERE package=? ORDER BY path COLLATE NOCASE", (package["name"],))]
                files = [row for row in files if self._visible_relative(row["path"])]
                pending = sum(row["state"] in ("pending", "baseline", "conflict") and row["source_present"] for row in files)
                linked = sum(row["state"] == "linked" for row in files)
                removed = sum(row["state"] == "excluded" for row in files)
                conflicts = sum(row["state"] == "conflict" for row in files)
                present = sum(row["source_present"] for row in files)
                status = "已建链" if linked else "未建链"
                packages.append({
                    "name": package["name"],
                    "kind": "file" if len(files) == 1 and files[0]["path"] == package["name"] else "folder",
                    "status": status,
                    "file_count": len(files),
                    "size": sum(row["size"] for row in files),
                    "pending": pending,
                    "linked": linked,
                    "removed": removed,
                    "conflicts": conflicts,
                    "source_present": bool(files) and present == len(files),
                    "approved_at": package["approved_at"],
                })
            packages.sort(key=lambda item: (item["status"] == "已建链", item["name"].casefold()))
            return {"source": str(self.source), "target": str(self.target), "packages": packages, "scanned_at": int(time.time())}
