import asyncio
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend import config, telegram
from backend.downloads import service
from backend.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    for key in ('TOOLBOX_PASSWORD', 'LEGACY_YTDLP_TASKS', 'TG_PROXY_HOST', 'TELEGRAM_PROXY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('TELEGRAM_ENABLED', 'false')
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('TG_DOWNLOAD_DIR', str(tmp_path / 'tg'))
    monkeypatch.setattr(service, 'YTDLP', str(Path(os.sys.executable).with_name('yt-dlp')))
    monkeypatch.setattr(service, 'DB', tmp_path / 'tasks.sqlite3')
    monkeypatch.setattr(service, 'ROOT', tmp_path / 'manual')
    with TestClient(app) as api:
        yield api


def test_credentials_and_access(client, monkeypatch, tmp_path):
    assert client.get('/api/tasks').json() == {'tasks': []}
    assert client.get('/api/nope').status_code == 404
    assert client.get('/api/settings', headers={'Host': 'untrusted.invalid'}).status_code == 403
    assert client.put('/api/settings', json={}, headers={'origin': 'https://untrusted.invalid'}).status_code == 403
    changes = dict(bot_token='placeholder', download_proxy='http://localhost:7890', concurrency=3)
    res = client.put('/api/settings', json=changes)
    assert res.status_code == 200 and 'placeholder' not in res.text
    assert res.json()['bot_token_configured'] is True
    assert (tmp_path / 'settings.json').stat().st_mode & 0o777 == 0o600
    assert client.put('/api/settings', json=res.json()).is_success
    assert config.settings()['bot_token'] == 'placeholder'
    assert client.put('/api/settings', json={'concurrency': 0}).status_code == 422
    assert client.put('/api/settings', json={'cookie_file': '/etc/passwd'}).status_code == 422
    assert client.put('/api/settings', json={'bot_token': None}).is_success
    monkeypatch.setenv('TOOLBOX_PASSWORD', 'local-test')
    assert client.get('/api/settings').status_code == 401
    assert client.get('/api/settings', auth=('admin','local-test')).is_success
    assert client.get('/healthz').is_success


def wait_done(client):
    for _ in range(200):
        result = client.get('/api/tasks').json()['tasks'][0]
        if result['status'] in ('failed', 'completed'):
            assert result['status'] == 'completed', result
            return result
        time.sleep(0.1)
    pytest.fail('task timed out')


def test_real_local_download(client, monkeypatch):
    # A synthetic HTTP response exercises the real yt-dlp binary, without external traffic.
    content = b'local fixture' * 4096
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/sample.mp4'
            assert client.post('/api/parse', json={'url':url}).is_success
            response = client.post('/api/tasks', json={'urls':[url, url]})
            assert len(response.json()['created']) == 1
            task = wait_done(client)
            assert (service.ROOT / task['filename']).read_bytes() == content
            assert client.get('/api/files').json()['files'][0]['name'] == task['filename']
            assert client.delete('/api/tasks/' + task['id']).is_success
            assert (service.ROOT / task['filename']).exists()
        finally:
            server.shutdown()
            thread.join()


def test_authorized_telegram_queue(client, monkeypatch, tmp_path):
    monkeypatch.setenv('TG_AUTHORIZED_USER_ID', '42')
    monkeypatch.delenv('AUTHORIZED_USER_ID', raising=False)
    msg = Obj(id=5, file=Obj(name='../sample.mp4', size=3), document=Obj(id=4), media='file')
    async def pieces(*args, **kwargs):
        yield b'abc'
    bot = Obj(get_messages=AsyncMock(return_value=msg), iter_download=pieces)
    monkeypatch.setattr(telegram, '_client', bot)
    event = Obj(is_private=True, sender_id=42, chat_id=42, raw_text='', message=msg, reply=AsyncMock())
    client.portal.call(telegram.receive, event, {99})
    assert not client.get('/api/tasks').json()['tasks']
    client.portal.call(telegram.receive, event, {42})
    result = wait_done(client)
    assert result['source'] == 'Telegram'
    assert (tmp_path / 'tg' / result['filename']).read_bytes() == b'abc'
    assert '/' not in result['filename']
    assert telegram.proxy_options('socks5://localhost:7891')['rdns']


def test_telegram_migration(client, tmp_path):
    import json
    from backend.legacy import import_telegram
    path = tmp_path / 'download-files.json'
    path.write_text(json.dumps([dict(user_id=42,message_id=7,status='completed',filename='test.mp4'),
                                dict(user_id=42,message_id=8,status='downloading')]))
    import_telegram(path, service)
    import_telegram(path, service)
    assert len(service.all_tasks()) == 2
    assert service.get_task('tg-42-7')['status'] == 'completed'
    assert service.get_task('tg-42-8')['status'] == 'cancelled'


def test_ffmpeg_merge(client, tmp_path):
    import functools
    import shutil
    import subprocess
    from http.server import SimpleHTTPRequestHandler
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg & ffprobe required")
    clips = tmp_path / "clips"
    clips.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=blue:size=160x90:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "1", "-map", "0:v", "-map", "1:a",
                    "-c:v", "libx264", "-c:a", "aac", "-f", "dash", str(clips / "sample.mpd")], check=True)
    handler = functools.partial(SimpleHTTPRequestHandler, directory=clips)
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/sample.mpd'
            assert client.post('/api/tasks',json={'urls':[url]}).is_success
            task = wait_done(client)
            result = subprocess.check_output(["ffprobe", "-loglevel","error","-show_entries","stream=codec_type",
                "-of","csv=p=0",str(service.ROOT / task['filename'])],text=True)
            assert set(result.split()) == {"video", "audio"}
        finally:
            server.shutdown()
            thread.join()


def test_scheduler_simultaneous_wake_shutdown(tmp_path, monkeypatch):
    monkeypatch.setattr(service, 'DB', tmp_path / 'stop.sqlite3')
    async def race():
        for _ in range(30):
            await service.start()
            await asyncio.sleep(0)
            service._wake.set()
            async with asyncio.timeout(2):
                await service.stop()
            assert service._scheduler is None
    asyncio.run(race())


def test_proxy_default_and_error_redaction(client, monkeypatch):
    monkeypatch.setenv('DOWNLOAD_PROXY','http://127.0.0.1:7890')
    async def fake_download(task, options):
        assert ('--config-locations' in options) == task['proxy']
        task.update(status='completed')
        service.save(task)
    monkeypatch.setattr(service,'run_video',fake_download)
    for i, opts in enumerate(({}, {'proxy':False})):
        row = client.post('/api/tasks',json=dict(url=f'https://example.org/{i}', **opts)).json()['created'][0]
        assert row['proxy'] is (i == 0)
    msg = service.extraction_error('ERROR: unable to extract title https://example.org/?token=private')
    assert '年龄验证' in msg and 'private' not in msg
