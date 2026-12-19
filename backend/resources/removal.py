"""Exact-code removal. Never recursively delete an unreviewed tree."""
import hashlib
import json
import os
import re
import secrets
import stat
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..config import data_dir
from . import removal_qb as qb
from .codes import normalize_code
from .router import operation_lock

router = APIRouter(prefix='/api/removal')
TOKEN = re.compile(r'(?<![A-Z0-9])(?:FC2-PPV-[0-9]{5,9}|[A-Z][A-Z0-9]{1,11}-[0-9]{2,7}[A-Z]?)(?![A-Z0-9])', re.I)


class Preview(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    code: str = Field(min_length=1, max_length=32)


class Execute(Preview):
    confirm_code: str
    review_hash: str = Field(pattern='^[0-9a-f]{64}$')


def enabled():
    return os.getenv('REMOVAL_ENABLED', '').lower() == 'true'


def roots():
    return (Path(os.getenv('JAVLINK_ROOT', '/media/JavLink')),
            Path(os.getenv('HARDLINK_TARGET', '/library/R18Link')))


def fail(message):
    raise HTTPException(409, message)


def walk_error(error):
    raise error


def scan(code, tasks):
    sources = {(f['dev'], f['ino']): f for t in tasks for f in t['files']}
    blocked, links, metadata, directories, nodes = [], [], [], [], []
    if len(sources) != sum(len(t['files']) for t in tasks):
        blocked.append('多个源文件共用同一 inode')
    counts = Counter()
    for root in roots():
        if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
            fail('媒体库挂载异常')
        for parent, dirs, files in os.walk(root, onerror=walk_error):
            base = Path(parent)
            parts = base.relative_to(root).parts
            matched = any(part.upper().replace('_', '-') == code for part in parts)
            if not matched:
                for name in dirs + files:
                    if name.upper().replace('_', '-') == code and (base / name).is_symlink():
                        blocked.append('同名目录是符号链接')
                continue
            folder = next(i for i, part in enumerate(parts) if part.upper().replace('_', '-') == code)
            if folder == len(parts)-1:
                directories.append(str(base))
            if enabled() and any(not os.access(folder_path, os.W_OK | os.X_OK)
                                 for folder_path in (base, base.parent)):
                blocked.append('番号目录或父目录不可写，请核对挂载和权限')
            for name in dirs:
                sub = base / name
                if sub.is_symlink() or sub.is_mount():
                    blocked.append('目录含符号链接或嵌套挂载')
            info = base.lstat()
            if not stat.S_ISDIR(info.st_mode) or base.is_mount():
                fail('目录类型异常')
            nodes.append(dict(path=str(base), dev=info.st_dev, ino=info.st_ino, mtime_ns=info.st_mtime_ns))
            for name in files:
                path = base / name
                s = path.lstat()
                if not stat.S_ISREG(s.st_mode) or s.st_dev != info.st_dev:
                    blocked.append('目录含非普通文件')
                    continue
                item = dict(path=str(path), size=s.st_size, dev=s.st_dev, ino=s.st_ino,
                            nlink=s.st_nlink, mtime_ns=s.st_mtime_ns)
                key = s.st_dev, s.st_ino
                if key in sources:
                    links.append(item)
                    counts[key] += 1
                else:
                    metadata.append(item)
                    if s.st_nlink > 1:
                        blocked.append('目录含未关联到本次 QB 任务的硬链接')
            for name in dirs + files:
                if any(token.upper() != code for token in TOKEN.findall(name)):
                    blocked.append('目录内存在其他番号，请人工检查')
    if len(directories) > 1:
        blocked.append('多个目录同名，请先核对目录归属')
    if any(f['nlink'] != counts[key] + 1 for key, f in sources.items()):
        blocked.append('存在指定目录外的硬链接，不能确认完整范围')
    if directories and not tasks:
        blocked.append('没有匹配的普通 QB 任务，无法核实目录归属')
    if directories and tasks and not links:
        blocked.append('同名目录与 QB 源文件的硬链接关系不匹配')
    if not tasks and not directories:
        blocked.append('没有匹配的 QB 任务或同名目录')
    for items in (links, metadata, nodes):
        items.sort(key=lambda f: f['path'])
    return dict(directories=sorted(directories), links=links, metadata=metadata,
                nodes=nodes, blocked=sorted(set(blocked)))


def plan(code):
    try:
        code = normalize_code(code)
    except ValueError:
        raise HTTPException(422, '请填写单个完整番号') from None
    try:
        client = qb.connect()
        tasks, errors = qb.plan(client, code)
        tasks.sort(key=lambda t: t['hash'])
        result = scan(code, tasks)
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(503, '无法核对普通 QB 或媒体库，请检查连接和挂载') from None
    result['blocked'].extend(errors)
    result.update(code=code, tasks=tasks, enabled=enabled())
    digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    result['review_hash'] = digest
    return client, result


@contextmanager
def parent_fd(path):
    # Walk every ancestor without following symlinks, including after QB returns.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open('/', flags)
    try:
        for part in Path(path).parent.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def remove_entry(item, directory=False, removed=0):
    path = Path(item['path'])
    with parent_fd(path) as fd:
        s = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if (s.st_dev, s.st_ino) != (item['dev'], item['ino']):
            fail('文件身份变化，已停止，请检查操作记录')
        if directory and stat.S_ISDIR(s.st_mode):
            os.rmdir(path.name, dir_fd=fd)
        elif (not directory and stat.S_ISREG(s.st_mode) and s.st_size == item['size']
              and s.st_mtime_ns == item['mtime_ns'] and s.st_nlink == item['nlink'] - removed):
            os.unlink(path.name, dir_fd=fd)
        else:
            fail('文件状态变化，已停止，请检查操作记录')


@router.post('/preview')
def preview(body: Preview):
    with operation_lock:
        result = plan(body.code)[1]
        result.pop('nodes')
        return result


@router.post('/execute')
def execute(body: Execute):
    if not enabled():
        raise HTTPException(403, '服务端未启用番号删除')
    if body.confirm_code != body.code or not re.fullmatch('[A-Z0-9-]+', body.code):
        fail('请重新输入预览中的完整番号')
    with operation_lock:
        client, result = plan(body.code)
        if result['blocked'] or not secrets.compare_digest(body.review_hash, result['review_hash']):
            fail('清单已变化或存在阻断项，请重新预览')
        directory = data_dir() / 'removals'
        directory.mkdir(exist_ok=True, mode=0o700)
        journal = directory / (body.review_hash + '.jsonl')
        try:
            with journal.open('x') as out:
                os.fchmod(out.fileno(), 0o600)
                def record(row):
                    out.write(json.dumps(row, ensure_ascii=False) + '\n')
                    out.flush()
                    os.fsync(out.fileno())
                record(result)
                for task in result['tasks']:
                    record({'deleting': task['hash']})
                    qb.delete(client, task)
                    record({'removed': task['hash']})
                # QB has removed one source name per verified inode. Only that
                # link-count change is expected before touching the library.
                current = scan(body.code, result['tasks'])
                expected = [{**f, 'nlink': f['nlink'] - 1} for f in result['links']]
                if (current['blocked'] or current['links'] != expected or current['metadata'] != result['metadata']
                        or current['nodes'] != result['nodes'] or current['directories'] != result['directories']):
                    fail('QB 已处理，但媒体目录发生变化，已停止，请人工核查')
                removed = Counter()
                for item in result['links']:
                    key = item['dev'], item['ino']
                    remove_entry(item, removed=1 + removed[key])
                    removed[key] += 1
                for item in result['metadata']:
                    remove_entry(item)
                for node in reversed(result['nodes']):
                    remove_entry(node, directory=True)
                record({'status': 'completed'})
        except FileExistsError:
            fail('已有执行记录，请人工核对')
        except (OSError, RuntimeError, ValueError):
            fail('操作已停止，可能已部分执行，请核对 QB、文件和操作记录，勿重复提交')
        return dict(status='completed', **{k:len(result[k]) for k in ('tasks','links','metadata')})
