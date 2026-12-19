"""Plan removal of a single code in the ordinary Qb instance."""
import json
import os
import re
import stat
import time
from pathlib import Path, PurePosixPath

from .codes import normalize_code
from .qb_client import QBClient


def exact_code_match(value, code):
    return bool(re.search(rf'(?<![A-Z0-9]){re.escape(code)}(?![A-Z0-9])', value, re.I))


def task_has_code(task, code):
    return any(exact_code_match(str(task.get(k, '')), code) for k in ('name', 'content_path'))


class RemovalError(RuntimeError):
    pass


def connect():
    from backend.config import settings
    cfg = settings()
    # Deployment explicitly identifies the ordinary QB instance. Settings
    # overrides must not redirect deletion to another instance.
    approved = os.environ.get('QB_URL', '').rstrip('/')
    url = (cfg.get('qb_url') or '').rstrip('/')
    if not approved or url != approved:
        raise RemovalError('ordinary_qb_url_required')
    try:
        client = QBClient(url)
        client.info()
    except Exception as exc:
        if getattr(exc, 'status', None) not in ('http_401', 'http_403'):
            raise RemovalError('qb_unavailable') from None
        if not cfg.get('qb_username') or not client.login(cfg['qb_username'], cfg['qb_password']):
            raise RemovalError('qb_auth_required') from None
    return client


def local_path(raw):
    path = PurePosixPath(raw)
    if not path.is_absolute() or '..' in path.parts or '\\' in str(raw) or '\x00' in str(raw):
        raise RemovalError('unsafe_path')
    media_raw = os.environ.get('QB_MEDIA_ROOT', '')
    media = PurePosixPath(media_raw)
    has_media = (media.is_absolute() and media != PurePosixPath('/')
                 and '..' not in media.parts and '\\' not in media_raw and '\x00' not in media_raw)
    if not (path.is_relative_to('/Downloads') or (has_media and path.is_relative_to(media))):
        raise RemovalError('unmapped_path')
    if (path.is_relative_to('/Downloads/R18Link')
            or (has_media and any(path.is_relative_to(media / name) for name in ('BT', 'JavLink')))):
        raise RemovalError('protected_path')
    try:
        def pairs(name):
            mapping = json.loads(os.environ.get(name, '{}'))
            result = []
            for source, target in mapping.items():
                if not isinstance(source, str) or not isinstance(target, str):
                    raise ValueError
                a, b = PurePosixPath(source), PurePosixPath(target)
                if (not a.is_absolute() or not b.is_absolute() or '..' in a.parts
                        or '..' in b.parts or '\\' in source + target or '\x00' in source + target
                        or a == PurePosixPath('/') or b == PurePosixPath('/')):
                    raise ValueError
                result.append((a, b))
            return sorted(result, key=lambda pair: len(pair[0].parts), reverse=True)
        qb_pairs = pairs('QB_PATH_MAP')
        nas_pairs = pairs('NAS_PATH_MAP')
        for source, target in qb_pairs:
            if path.is_relative_to(source):
                host = target / path.relative_to(source)
                for root, local in nas_pairs:
                    if host.is_relative_to(root):
                        return Path(str(local / host.relative_to(root)))
                break
    except (ValueError, TypeError, AttributeError):
        pass
    raise RemovalError('unmapped_path')


def identity(raw, size):
    p = local_path(raw)
    try:
        if p.resolve(strict=True) != p:
            raise RemovalError('symlink_path')
        s = p.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_size != size:
            raise RemovalError('file_changed')
        return dict(path=raw, size=size, dev=s.st_dev, ino=s.st_ino,
                    nlink=s.st_nlink, mtime_ns=s.st_mtime_ns)
    except OSError:
        raise RemovalError('file_unavailable') from None


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[0-9a-fA-F]{40}', value))


def plan(client, code):
    code = normalize_code(code)
    rows = client.info()
    tasks, blocked = [], []
    for row in rows:
        if not task_has_code(row, code):
            continue
        h = row.get('hash')
        try:
            if not _hash(h) or row.get('progress') != 1:
                raise RemovalError('任务未完成或 hash 无效')
            save = PurePosixPath(row.get('save_path', ''))
            content = PurePosixPath(row.get('content_path', ''))
            if not save.is_absolute() or not content.is_absolute() or '..' in save.parts or '..' in content.parts:
                raise RemovalError('任务路径无效')
            files = client.files(h)
            if not files:
                raise RemovalError('任务文件列表为空')
            planned = []
            for f in files:
                name, size = f.get('name'), f.get('size')
                if not isinstance(name, str) or not isinstance(size, int) or isinstance(size, bool) or size < 0 or f.get('progress') != 1:
                    raise RemovalError('任务含未完成或无效文件')
                rel = PurePosixPath(name)
                if rel.is_absolute() or '..' in rel.parts or '\\' in name or not rel.parts:
                    raise RemovalError('文件路径无效')
                raw = str(save / rel)
                if not PurePosixPath(raw).is_relative_to(content) and PurePosixPath(raw) != content:
                    raise RemovalError('文件不在任务目录')
                if not exact_code_match(name, code):
                    raise RemovalError('任务含无法归属该番号的文件')
                # Reject other complete number tokens anywhere in the task name or file path.
                tokens = re.findall(r'(?<![A-Z0-9])(?:FC2-PPV-[0-9]{5,9}|[A-Z0-9]{2,12}-[0-9]{2,7}[A-Z]?)(?![A-Z0-9])',
                                    str(row.get('name', '')).upper() + ' ' + name.upper())
                if any(token.upper() != code for token in tokens):
                    raise RemovalError('任务包含多个番号')
                for other in rows:
                    if other.get('hash', '').lower() == h.lower():
                        continue
                    other_content = PurePosixPath(other.get('content_path') or '/')
                    if other_content != PurePosixPath('/') and (PurePosixPath(raw).is_relative_to(other_content)
                            or other_content.is_relative_to(PurePosixPath(raw))):
                        raise RemovalError('源路径与其他任务共享')
                planned.append(identity(raw, size))
            if len({f['path'] for f in planned}) != len(planned):
                raise RemovalError('任务文件路径重复')
            tasks.append(dict(hash=h.upper(), code=code, name=str(row.get('name', '')), files=planned))
        except RemovalError as exc:
            blocked.append(str(exc))
    return tasks, list(dict.fromkeys(blocked))


def gone(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def delete(client, task):
    """Caller must re-plan under its deletion lock immediately before invoking."""
    h = task.get('hash')
    if not _hash(h) or not task.get('files'):
        raise RemovalError('invalid_task')
    current, blocked = plan(client, task.get('code', ''))
    matches = [t for t in current if t['hash'] == h.upper()]
    if blocked or matches != [task]:
        raise RemovalError('task_changed')
    rows = client.info(h)
    if len(rows) != 1 or rows[0].get('progress') != 1 or rows[0].get('name') != task['name']:
        raise RemovalError('task_changed')
    for f in task['files']:
        if identity(f['path'], f['size']) != f:
            raise RemovalError('file_changed')
    try:
        client.delete(h)
        for attempt in range(12):
            if not client.info(h) and all(gone(local_path(f['path'])) for f in task['files']):
                return
            time.sleep(.25)
        raise RemovalError('qb_delete_unconfirmed')
    except RemovalError:
        raise
    except Exception:
        raise RemovalError('qb_delete_unconfirmed') from None
