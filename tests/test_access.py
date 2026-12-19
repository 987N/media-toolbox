import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.downloads import service


@pytest.fixture(autouse=True)
def isolated_data(monkeypatch, tmp_path):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setattr(service, 'DB', tmp_path / 'downloads.sqlite3')
    monkeypatch.delenv('LEGACY_YTDLP_TASKS', raising=False)
    monkeypatch.delenv('LEGACY_TELEGRAM_TASKS', raising=False)
    monkeypatch.setenv('TELEGRAM_ENABLED', 'false')


@pytest.fixture
def lan(monkeypatch, tmp_path):
    monkeypatch.setenv('TOOLBOX_LAN_NO_AUTH', 'true')
    monkeypatch.setenv('TOOLBOX_LAN_NETWORKS', '192.0.2.0/24')
    monkeypatch.setenv('TOOLBOX_LAN_HOSTS', '192.0.2.4:18040,127.0.0.1:18040,localhost:18040,[::1]:18040')
    monkeypatch.delenv('TOOLBOX_PASSWORD', raising=False)
    monkeypatch.setenv('TELEGRAM_ENABLED', 'false')
    monkeypatch.setenv('DATA_DIR', str(tmp_path))


@pytest.mark.parametrize('peer', ['192.0.2.23', '127.0.0.1', '::1'])
def test_lan_peers(lan, peer):
    with TestClient(app, base_url='http://192.0.2.4:18040', client=(peer, 1234)) as client:
        assert client.get('/api/settings').status_code == 200
        assert client.put('/api/settings', json={}, headers={'origin': 'http://192.0.2.4:18040'}).status_code == 200


@pytest.mark.parametrize('peer', ['203.0.113.2', '198.51.100.2', '203.0.113.9', 'testclient'])
def test_untrusted_peer(lan, peer):
    with TestClient(app, base_url='http://192.0.2.4:18040', client=(peer, 1234)) as client:
        assert client.get('/api/settings').status_code == 403


@pytest.mark.parametrize('headers', [
    {'host': 'rebind.example:18040'},
    {'forwarded': 'for=192.0.2.23'},
    {'x-forwarded-for': '192.0.2.23'},
    {'x-real-ip': '192.0.2.23'},
    {'origin': 'http://evil.example'},
    {'origin': 'https://192.0.2.4:18040'},
    {'origin': 'null'},
    {'sec-fetch-site': 'cross-site'},
])
def test_lan_rejects_untrusted_headers(lan, headers):
    with TestClient(app, base_url='http://192.0.2.4:18040', client=('192.0.2.23', 1234)) as client:
        assert client.put('/api/settings', json={}, headers=headers).status_code == 403


def test_default_requires_password(monkeypatch, tmp_path):
    monkeypatch.delenv('TOOLBOX_LAN_NO_AUTH', raising=False)
    monkeypatch.setenv('TOOLBOX_PASSWORD', 'test-only')
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('TELEGRAM_ENABLED', 'false')
    with TestClient(app, base_url='http://192.0.2.4:18040', client=('192.0.2.23', 1234)) as client:
        assert client.get('/api/settings').status_code == 401
        assert client.get('/api/settings', auth=('admin', 'test-only')).status_code == 200


@pytest.mark.parametrize('missing', ['TOOLBOX_LAN_NETWORKS', 'TOOLBOX_LAN_HOSTS'])
def test_lan_requires_explicit_allowlists(lan, monkeypatch, missing):
    monkeypatch.delenv(missing)
    with TestClient(app, base_url='http://192.0.2.4:18040', client=('192.0.2.23', 1234)) as client:
        assert client.get('/api/settings').status_code == 403


def test_lan_invalid_network_denied(lan, monkeypatch):
    monkeypatch.setenv('TOOLBOX_LAN_NETWORKS', '192.0.2.0/24,invalid')
    with TestClient(app, base_url='http://192.0.2.4:18040', client=('192.0.2.23', 1234)) as client:
        assert client.get('/api/settings').status_code == 403
