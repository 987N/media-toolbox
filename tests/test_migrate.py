import json
import sqlite3

import pytest

from backend.migrate import migrate


def test_offline_migration(tmp_path):
    yt = tmp_path / 'yt.json'
    tg = tmp_path / 'tg.json'
    links = tmp_path / 'links.sqlite3'
    target = tmp_path / 'new'
    yt.write_text(json.dumps([{'id':'v1', 'url':'https://example.org/v', 'status':'running'},
                              {'id':'v2', 'url':'https://example.org/w', 'status':'completed'}]))
    tg.write_text(json.dumps([{'user_id':42, 'message_id':3, 'status':'downloading'}]))
    with sqlite3.connect(links) as db:
        db.executescript('CREATE TABLE meta(key TEXT); CREATE TABLE packages(name TEXT);'
                         'CREATE TABLE files(path TEXT); INSERT INTO packages VALUES ("sample");')
    before = [p.read_bytes() for p in (yt,tg,links)]
    counts = migrate(target, yt, tg, links)
    assert counts == {'video':2, 'telegram':1, 'hardlinks':{'meta':0,'packages':1,'files':0}}
    assert not target.exists()
    assert migrate(target, yt, tg, links, apply=True) == counts
    with sqlite3.connect(target / 'downloads.sqlite3') as db:
        tasks = {key:json.loads(data) for key,data in db.execute('SELECT * FROM tasks')}
    assert tasks['v1']['status'] == 'cancelled'
    assert tasks['v2']['status'] == 'completed'
    assert tasks['tg-42-3']['status'] == 'cancelled'
    assert not (target / 'telegram').exists()
    with sqlite3.connect(target / 'hardlinks/manager.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM packages').fetchone()[0] == 1
    assert [p.read_bytes() for p in (yt,tg,links)] == before
    with pytest.raises(ValueError):
        migrate(target, yt, tg, links, apply=True)


def test_invalid_input_does_not_create_target(tmp_path):
    source = tmp_path / 'invalid.json'
    source.write_text('[{"id":"duplicate","url":"https://example.org"},'
                      '{"id":"duplicate","url":"https://example.org"}]')
    target = tmp_path / 'new'
    with pytest.raises(ValueError):
        migrate(target, yt=source, apply=True)
    assert not target.exists()


def test_manager_migration_preserves_link_identity(tmp_path):
    from backend.resources.hardlinks import Manager
    source, target = tmp_path/'R18', tmp_path/'R18Link'
    source.mkdir()
    target.mkdir()
    video = source/'sample.mp4'
    video.write_bytes(b'fixture')
    old = Manager(source, target, tmp_path/'state')
    old.scan()
    old.confirm(video.name)
    dest = tmp_path/'toolbox'
    counts = migrate(dest, hardlinks=old.db_path, apply=True)
    assert counts['hardlinks']['target_links'] == 1
    new = Manager(source, target, dest/'hardlinks')
    assert new.snapshot()['packages'][0]['linked'] == 1
    new.remove_package(video.name)
    assert video.exists() and not (target/video.name).exists()
    new.restore_package(video.name)
    assert video.samefile(target/video.name)
