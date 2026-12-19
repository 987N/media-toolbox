import json
from pathlib import Path
import pytest
from backend.resources import removal_qb as r


class Client:
    def __init__(self, root):
        self.root = root
        self.rows = [dict(hash='A'*40, name='ABC-123', progress=1,
                          save_path='/Downloads', content_path='/Downloads/ABC-123')]
        self.deleted = []

    def info(self, h=None):
        return self.rows if h is None else [x for x in self.rows if x['hash'] == h]

    def files(self, h):
        return [dict(name='ABC-123/video.mp4', size=4, progress=1)]

    def delete(self, h):
        self.deleted.append(h)
        (self.root/'ABC-123/video.mp4').unlink()
        self.rows = []


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('NAS_PATH_MAP', json.dumps({'/example/downloads':str(tmp_path)}))
    monkeypatch.setenv('QB_PATH_MAP', json.dumps({'/Downloads': '/example/downloads'}))
    monkeypatch.setenv('QB_MEDIA_ROOT', '/Media')
    (tmp_path/'ABC-123').mkdir()
    (tmp_path/'ABC-123/video.mp4').write_bytes(b'test')
    return Client(tmp_path)


def test_delete_replans(client):
    tasks, blocked = r.plan(client, 'ABC-123')
    assert not blocked and len(tasks) == 1
    r.delete(client, tasks[0])
    assert client.deleted == ['A'*40]


def test_changed_file_rejected(client):
    tasks, _ = r.plan(client, 'ABC-123')
    (client.root/'ABC-123/video.mp4').write_bytes(b'changed')
    with pytest.raises(r.RemovalError):
        r.delete(client, tasks[0])
    assert not client.deleted


def test_mixed_and_shared(client):
    client.rows[0]['name'] = 'ABC-123 DEF-456'
    assert r.plan(client, 'ABC-123')[1]
    client.rows[0]['name'] = 'ABC-123'
    client.rows.append(dict(hash='B'*40, name='other', content_path='/Downloads/ABC-123'))
    assert r.plan(client, 'ABC-123')[1]


def test_protected_and_symlink(client):
    for path in ('/Media/BT/test', '/Media/JavLink/test', '/Downloads/../test'):
        with pytest.raises(r.RemovalError):
            r.local_path(path)
    p = client.root/'ABC-123/video.mp4'
    p.unlink()
    p.symlink_to(client.root/'other')
    assert r.plan(client, 'ABC-123')[1]


def test_mapping_missing_or_unsafe_fails_closed(client, monkeypatch):
    monkeypatch.delenv('QB_PATH_MAP')
    with pytest.raises(r.RemovalError):
        r.local_path('/Downloads/ABC-123/video.mp4')
    monkeypatch.setenv('QB_PATH_MAP', json.dumps({'/Downloads': '/example/../downloads'}))
    with pytest.raises(r.RemovalError):
        r.local_path('/Downloads/ABC-123/video.mp4')


def test_media_root_and_protected_paths(client, monkeypatch, tmp_path):
    monkeypatch.setenv('QB_PATH_MAP', json.dumps({'/Media': '/example/media'}))
    monkeypatch.setenv('NAS_PATH_MAP', json.dumps({'/example/media': str(tmp_path)}))
    assert r.local_path('/Media/example.mp4') == tmp_path / 'example.mp4'
    for path in ('/Media/BT/test', '/Media/JavLink/test'):
        with pytest.raises(r.RemovalError, match='protected_path'):
            r.local_path(path)
    monkeypatch.delenv('QB_MEDIA_ROOT')
    with pytest.raises(r.RemovalError):
        r.local_path('/Media/example.mp4')


def test_qb_connection_requires_deployment_url(monkeypatch):
    from unittest.mock import Mock
    from backend import config
    monkeypatch.delenv('QB_URL', raising=False)
    monkeypatch.setattr(config, 'settings', lambda: {'qb_url': 'https://other.example'})
    factory = Mock()
    monkeypatch.setattr(r, 'QBClient', factory)
    with pytest.raises(r.RemovalError, match='ordinary_qb_url_required'):
        r.connect()
    monkeypatch.setenv('QB_URL', 'https://ordinary.example')
    with pytest.raises(r.RemovalError, match='ordinary_qb_url_required'):
        r.connect()
    factory.assert_not_called()
    monkeypatch.setattr(config, 'settings', lambda: {'qb_url': 'https://ordinary.example/'})
    r.connect()
    factory.assert_called_once_with('https://ordinary.example')


@pytest.mark.parametrize('url', ['https://user:password@example.org', 'file:///tmp/file',
                                  'https://example.org/path', 'https://example.org/?x=1'])
def test_qb_client_rejects_unsafe_url(url):
    from backend.resources.qb_client import QBClient
    with pytest.raises(ValueError):
        QBClient(url)
