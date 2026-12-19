"""Private bot adapter. Downloads are scheduled exclusively by the shared queue."""
import asyncio
import logging
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException
from python_socks import ProxyType
from telethon import TelegramClient, events

from .config import data_dir, settings, users, validate

log = logging.getLogger(__name__)
_client = None
_supervisor = None


def proxy_options(url):
    if not url:
        return None
    parts = urlsplit(url)
    return dict(proxy_type=ProxyType[parts.scheme.upper()], addr=parts.hostname,
                port=parts.port, rdns=os.getenv('TG_PROXY_RDNS', 'true').lower() == 'true',
                username=unquote(parts.username or '') or None,
                password=unquote(parts.password or '') or None)


def safe_name(message):
    name = message.file.name or f'telegram-{message.id}{message.file.ext or ""}'
    name = re.sub(r'[\x00-\x1f/\\:]', '_', name).strip('. ')
    return name.encode()[:190].decode(errors='ignore') or f'file-{message.id}'


async def receive(event, allowed):
    from .downloads import enqueue, enqueue_media
    if not event.is_private or event.sender_id not in allowed:
        return
    text = (event.raw_text or '').strip()
    if event.message.file and not getattr(event.message, 'web_preview', None):
        task = enqueue_media(event.chat_id, event.message.id, safe_name(event.message))
    elif re.fullmatch(r'https?://\S+', text):
        try:
            task = enqueue(text, source='Telegram')
        except (HTTPException, ValueError):
            await event.reply('链接无效')
            return
    else:
        await event.reply('请发送文件或单个 HTTP/HTTPS 视频链接。任务进度可在下载中心查看。')
        return
    await event.reply(f'已加入下载队列 · {task}')


async def connect(cfg):
    global _client
    session = Path(os.getenv('TG_SESSION_DIR', data_dir() / 'telegram'))
    session.mkdir(parents=True, exist_ok=True, mode=0o700)
    allowed = users(cfg['telegram_users'])
    while True:
        bot = None
        try:
            bot = TelegramClient(str(session / 'bot'), int(cfg['api_id']), cfg['api_hash'],
                                 proxy=proxy_options(cfg['telegram_proxy']))
            @bot.on(events.NewMessage(incoming=True))
            async def incoming(event):
                if _client is bot:
                    await receive(event, allowed)

            await bot.start(bot_token=cfg['bot_token'])
            me = await bot.get_me()
            if not me.bot or str(me.id) != cfg['bot_token'].split(':')[0]:
                raise RuntimeError('Bot identity mismatch')
            _client = bot
            await bot.run_until_disconnected()
        except Exception as exc:
            log.warning('Telegram offline (%s); retrying in 30s', type(exc).__name__)
        finally:
            _client = None
            if bot:
                await bot.disconnect()
        await asyncio.sleep(30)


async def start():
    global _supervisor
    cfg = settings()
    if cfg['telegram_enabled']:
        validate(cfg)
        _supervisor = asyncio.create_task(connect(cfg))


async def stop():
    global _supervisor
    if _supervisor:
        _supervisor.cancel()
        await asyncio.gather(_supervisor, return_exceptions=True)
        _supervisor = None


async def download_media(chat_id, message_id, progress):
    if int(chat_id) not in users(settings()['telegram_users']):
        raise ValueError('Telegram 用户未授权')
    for _ in range(60):
        if _client or not _supervisor:
            break
        await asyncio.sleep(1)
    bot = _client
    if not bot:
        raise RuntimeError('Telegram 未连接')
    msg = await bot.get_messages(int(chat_id), ids=int(message_id))
    if not msg or not msg.file:
        raise ValueError('Telegram 原消息不可用')
    root = Path(os.getenv('TG_DOWNLOAD_DIR', '/download'))
    root.mkdir(parents=True, exist_ok=True)
    total = msg.file.size or 0
    identity = f'{int(chat_id)}-{int(message_id)}-{getattr(msg.document or msg.photo, "id", 0)}'
    partial = root / f'.{identity}.part'
    chunk = 512 * 1024
    with os.fdopen(os.open(partial, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'r+b') as out:
        length = out.seek(0, os.SEEK_END)
        offset = length // chunk * chunk if total and length <= total else 0
        out.seek(offset)
        out.truncate()
        async for piece in bot.iter_download(msg.media, offset=offset, request_size=chunk):
            out.write(piece)
            progress(out.tell(), total)
        if not out.tell() or (total and out.tell() != total):
            raise IOError('Telegram 下载不完整')
    name = safe_name(msg)
    for index in range(1000):
        dest = root / (name if not index else f'{index}-{name}')
        try:
            os.link(partial, dest)
        except FileExistsError:
            continue
        partial.unlink()
        return dest
    raise FileExistsError('同名文件过多')
