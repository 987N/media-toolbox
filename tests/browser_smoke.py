"""Check built assets and the demo against an ephemeral loopback-only server."""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


def check(base, output):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        for width in [1366, 390]:
            errors = []
            page = browser.new_page(viewport={'width':width, 'height':860}, color_scheme='light')
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.set_default_timeout(5000)
            page.goto(base + '/?demo=1')
            page.locator('.task-row').first.wait_for()
            page.screenshot(path=output / f'home-{width}.png')
            page.locator('.task-row').first.click()
            page.get_by_role('dialog').wait_for()
            page.wait_for_timeout(300)
            page.get_by_role('tab',name='执行日志').click()
            page.get_by_role('tab',name='文件',exact=True).click()
            page.get_by_role('tab',name='概览').click()
            page.screenshot(path=output / f'drawer-{width}.png')
            page.get_by_role('button',name='关闭',exact=True).last.click()
            page.get_by_role('button',name='新建下载').first.click()
            page.get_by_role('dialog').wait_for()
            page.wait_for_timeout(300)
            page.screenshot(path=output / f'create-{width}.png')
            page.get_by_role('dialog').locator('textarea').fill('https://example.org/sample.mp4')
            page.get_by_role('button',name='开始下载').click()
            page.get_by_text('https://example.org/sample.mp4',exact=True).first.wait_for()
            for key in ['tasks','history','files','settings','hardlinks','removal','appearance']:
                page.goto(base + '/?demo=1#' + key)
                page.wait_for_timeout(150)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (key,width)
            page.goto(base + '/?demo=1#removal')
            page.get_by_label('番号', exact=True).fill('ABC-123')
            page.get_by_role('button', name='预览匹配资源').click()
            page.get_by_text('ABC-123 · 删除审核').wait_for()
            assert page.get_by_role('button', name='确认永久删除').is_disabled()
            page.get_by_label('重新输入 ABC-123').fill('ABC-123')
            assert page.get_by_role('button', name='确认永久删除').is_enabled()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
            page.goto(base + '/?demo=1#appearance')
            page.get_by_text('深色',exact=True).first.click()
            page.goto(base + '/?demo=1#tasks')
            page.wait_for_timeout(300)
            page.screenshot(path=output / f'dark-{width}.png')
            assert not errors, errors
            page.close()
        page = browser.new_page()
        page.goto(base)
        page.locator('.empty').first.wait_for(timeout=5000)
        assert page.evaluate("fetch('/api/tasks').then(r=>r.json())") == {'tasks':[]}
        page.goto(base + '/#removal')
        page.get_by_label('番号', exact=True).fill('invalid')
        assert page.get_by_role('button', name='预览匹配资源').is_disabled()
        browser.close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
        sock.close()
        base = f'http://127.0.0.1:{port}'
        env = {k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','LANG')}
        env.update(DATA_DIR=tmp, DOWNLOAD_DIR=tmp+'/manual', TG_DOWNLOAD_DIR=tmp+'/tg')
        proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'backend.main:app',
                                 '--port',str(port),'--log-level','warning'], env=env)
        try:
            for _ in range(60):
                try:
                    urlopen(base+'/healthz', timeout=1).close()
                    break
                except OSError:
                    time.sleep(.1)
            output = Path(tempfile.mkdtemp(prefix='toolbox-ui-'))
            print(output, flush=True)
            check(base, output)
            print('desktop + mobile OK')
        finally:
            proc.terminate()
            proc.wait(timeout=10)
