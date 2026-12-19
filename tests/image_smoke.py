"""Run as stdin in a network-isolated container with ephemeral tmpfs mounts."""
import json
import os
import subprocess
import sys
import time
from urllib.request import urlopen

assert os.getuid() == 1000
server = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app",
                           "--host", "127.0.0.1", "--no-access-log"])
try:
    def get(path):
        return urlopen("http://127.0.0.1:8000" + path, timeout=15).read()
    for _ in range(100):
        try:
            assert json.loads(get('/healthz'))['ok']
            break
        except OSError:
            time.sleep(.2)
    assert b'Media Toolbox' in get('/')
    assert b'standalone' in get('/manifest.webmanifest')
    assert json.loads(get('/api/tasks')) == {'tasks':[]}
    assert json.loads(get('/api/files')) == {'files':[]}
    assert json.loads(get('/api/settings'))['telegram_enabled'] is False
    print('yt-dlp',json.loads(get('/api/ytdlp/version'))['version'])
    assert b'Chrome' in subprocess.check_output(['/app/bin/yt-dlp','--list-impersonate-targets'])
    subprocess.run(['ffmpeg', '-version'], stdout=subprocess.DEVNULL, check=True)
finally:
    server.terminate()
    server.wait(timeout=15)
assert server.returncode in (0, -15)
print('Image smoke test OK')
