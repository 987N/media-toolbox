"""Single-process configuration. Never send credential values back to the UI."""
import json
import os
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException

router = APIRouter()
_lock = threading.RLock()
SECRET = {'bot_token', 'api_hash', 'api_id', 'qb_username', 'qb_password',
          'telegram_proxy', 'download_proxy', 'update_proxy', 'cookie_file'}


def data_dir():
    return Path(os.getenv('DATA_DIR', '/data'))


def defaults():
    env = os.getenv
    proxy = env('TELEGRAM_PROXY', '')
    if not proxy and env('TG_PROXY_HOST'):
        auth = ''
        if env('TG_PROXY_USERNAME'):
            auth = quote(env('TG_PROXY_USERNAME'), safe='') + ':' + quote(env('TG_PROXY_PASSWORD', ''), safe='') + '@'
        proxy = f"{env('TG_PROXY_TYPE', 'http')}://{auth}{env('TG_PROXY_HOST')}:{env('TG_PROXY_PORT', '')}"
    return dict(concurrency=int(env('MAX_CONCURRENT', '2')),
                telegram_enabled=env('TELEGRAM_ENABLED', '').lower() in ('1', 'true'),
                telegram_users=env('AUTHORIZED_USER_ID') or env('TG_AUTHORIZED_USER_ID', ''),
                telegram_proxy=proxy, download_proxy=env('DOWNLOAD_PROXY', ''),
                update_proxy=env('YT_WEBUI_PROXY', ''), cookie_file=env('COOKIE_FILE', ''),
                bot_token=env('BOT_TOKEN') or env('TG_BOT_TOKEN', ''),
                api_id=env('API_ID') or env('TG_API_ID', ''),
                api_hash=env('API_HASH') or env('TG_API_HASH', ''),
                qb_url=env('QB_URL', ''), qb_username=env('QBT_USERNAME', ''),
                qb_password=env('QBT_PASSWORD', ''))


def _read():
    file = data_dir() / 'settings.json'
    return json.loads(file.read_text()) if file.exists() else {}


def settings():
    with _lock:
        return defaults() | _read()


def users(value):
    return {int(x.strip()) for x in value.split(',') if x.strip()}


def validate(cfg):
    if not 1 <= cfg['concurrency'] <= 16:
        raise ValueError('并发数应在 1 至 16 之间')
    for key in ('download_proxy', 'update_proxy', 'telegram_proxy', 'qb_url'):
        if not cfg[key]:
            continue
        u = urlsplit(cfg[key])
        schemes = {'http', 'https'} if key == 'qb_url' else {'http', 'socks4', 'socks5'}
        if key in ('download_proxy', 'update_proxy'):
            schemes |= {'https', 'socks5h'}
        if (u.scheme not in schemes or not u.hostname or u.query or u.fragment
                or (key == 'qb_url' and u.username is not None)
                or (key != 'qb_url' and not u.port)):
            raise ValueError('地址格式无效')
    if cfg['telegram_enabled']:
        if (not cfg['api_id'].isdigit() or not cfg['bot_token'] or not cfg['api_hash']
                or not users(cfg['telegram_users']) or min(users(cfg['telegram_users'])) <= 0):
            raise ValueError('请填写 Telegram 凭据和授权用户 ID')


@router.get('/api/settings')
def public_settings():
    cfg = settings()
    for field in SECRET:
        cfg[field + '_configured'] = bool(cfg[field])
        cfg[field] = ''
    return cfg


@router.put('/api/settings')
def update(changes: dict):
    with _lock:
        saved = _read()
        base = defaults()
        for key, value in changes.items():
            if key.endswith('_configured'):
                continue
            if key not in base:
                raise HTTPException(422, '未知配置项')
            if os.getenv('TOOLBOX_LAN_NO_AUTH', '').lower() == 'true' and key != 'concurrency':
                if value == saved.get(key, base[key]) or (key in SECRET and value == ''):
                    continue
                raise HTTPException(403, '免登录模式下请通过部署配置修改集成设置')
            if value is None:
                saved.pop(key, None)
                continue
            if key == 'api_id' and type(value) is int:
                value = str(value)
            if type(value) is not type(base[key]):
                raise HTTPException(422, '配置类型错误')
            if key in SECRET and not value:
                continue
            if key == 'cookie_file' and value:
                path = Path(value)
                root = Path(os.getenv('COOKIE_DIR', '/cookies')).resolve()
                if not path.is_absolute() or not path.resolve().is_relative_to(root) or not path.is_file():
                    raise HTTPException(422, '请选择 Cookie 挂载目录中的文件')
            saved[key] = value
        try:
            validate(base | saved)
        except ValueError:
            raise HTTPException(422, '请检查并发数、代理地址、QB 地址或 Telegram 授权配置') from None
        root = data_dir()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=root, mode='w', delete=False) as f:
            json.dump(saved, f)
        os.replace(f.name, root / 'settings.json')
        return public_settings()
