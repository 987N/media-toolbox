import json
import os
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.resources import removal_qb as qb

API = '/api/removal/'
CODE = 'ABC-123'


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    src = root / 'Downloads'
    jav = root / 'JavLink'
    r18 = root / 'R18Link'
    r18.mkdir()
    src.mkdir()
    for k,v in dict(JAVLINK_ROOT=jav, HARDLINK_TARGET=r18, DATA_DIR=root,
                    NAS_PATH_MAP=json.dumps({'/example/downloads': str(src)}),
                    QB_PATH_MAP=json.dumps({'/Downloads': '/example/downloads'}),
                    QB_MEDIA_ROOT='/Media',
                    REMOVAL_ENABLED='true').items():
        monkeypatch.setenv(k,str(v))
    for k in ['TOOLBOX_LAN_NO_AUTH','TOOLBOX_PASSWORD']:
        monkeypatch.delenv(k, raising=False)
    client = Mock()
    tasks = {}
    folder = jav / 'studio' / CODE
    for i,code in enumerate([CODE, CODE, CODE+'4']):
        h = str(i+1)*40
        name = f'{code}-v{i}.mp4'
        (src/name).write_bytes(b'video')
        target = jav / 'studio' / code
        target.mkdir(parents=True,exist_ok=True)
        os.link(src/name, target/name)
        tasks[h] = dict(name=name, hash=h, save_path='/Downloads', progress=1,
                        content_path='/Downloads/'+name)
    (folder/'extrafanart').mkdir()
    (folder/'extrafanart'/'1.jpg').write_bytes(b'poster')
    (folder/'video.nfo').write_bytes(b'metadata')
    (folder/'trailer.mp4').write_bytes(b'preview')
    client.info.side_effect = lambda h=None: [v for k,v in tasks.items() if h is None or k==h]
    client.files.side_effect = lambda h:[dict(name=tasks[h]['name'],size=5,progress=1)]
    client.delete.side_effect = lambda h:(src/tasks.pop(h)['name']).unlink()
    monkeypatch.setattr(qb, 'connect', lambda:client)
    return TestClient(app), folder, client


def inspect(api):
    result=api.post(API+'preview',json={'code':'abc_123'})
    assert result.status_code==200
    return result.json()


def confirm(api,plan,code=CODE):
    return api.post(API+'execute', json=dict(code=plan['code'],confirm_code=code,review_hash=plan['review_hash']))


def test_remove_entire_directory_only_after_confirmation(library):
    api,folder,client=library
    plan=inspect(api)
    assert not plan['blocked'] and len(plan['tasks'])==2
    assert plan['directories']==[str(folder)]
    assert confirm(api,plan,'ABC-1234').status_code==409
    client.delete.assert_not_called()
    assert confirm(api,plan).json()==dict(status='completed',tasks=2,links=2,metadata=3)
    assert not folder.exists()
    assert (folder.parent/'ABC-1234'/'ABC-1234-v2.mp4').read_bytes()==b'video'
    assert confirm(api,plan).status_code==409
    assert client.delete.call_count==2


@pytest.mark.parametrize('case',['metadata','symlink','extra_link','mixed','new_file','duplicate_dir'])
def test_changed_or_unsafe_scope(library,case):
    api,folder,client=library
    before=inspect(api)
    if case=='metadata':
        (folder/'video.nfo').write_bytes(b'changed')
    if case=='symlink':
        (folder/'escape').symlink_to(folder.parent)
    if case=='extra_link':
        os.link(folder/'ABC-123-v0.mp4',folder.parent/'unexpected')
    if case=='mixed':
        (folder/'ABC-1234.mp4').write_bytes(b'other')
    if case=='new_file':
        (folder/'unknown').touch()
    if case=='duplicate_dir':
        (folder.parent.parent/CODE).mkdir()
    assert confirm(api,before).status_code==409
    if case not in ('metadata','new_file'):
        assert inspect(api)['blocked']
    client.delete.assert_not_called()


def test_disable_and_retire_routes(library,monkeypatch):
    api,folder,client=library
    monkeypatch.delenv('REMOVAL_ENABLED')
    before=inspect(api)
    assert not before['enabled']
    assert confirm(api,before).status_code==403
    client.delete.assert_not_called()
    assert api.get('/api/wash/batches').status_code==404
    for path in ('wash/submit','wash/cleanup','versions/batch','versions/preview'):
        assert api.post('/api/'+path,json={}).status_code in (404,405)


def test_unconfirmed_delete_stops_without_removing_library(library):
    api,folder,client=library
    plan=inspect(api)
    client.delete.side_effect=TimeoutError()
    assert confirm(api,plan).status_code==409
    assert confirm(api,plan).status_code==409
    assert client.delete.call_count==1
    assert (folder/'video.nfo').exists()


def test_surprise_after_qb_stops_before_unlink(library):
    api,folder,client=library
    plan=inspect(api)
    delete=client.delete.side_effect
    def change(h):
        delete(h)
        (folder/'surprise.txt').touch()
    client.delete.side_effect=change
    assert confirm(api,plan).status_code==409
    assert (folder/'ABC-123-v0.mp4').exists() and (folder/'surprise.txt').exists()
