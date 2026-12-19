"""Run one worker per data directory."""
import base64
import ipaddress
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, downloads, telegram
from .resources.removal import router as removal
from .resources.router import router as resources

DIST = Path(__file__).resolve().parents[1] / 'frontend' / 'dist'


@asynccontextmanager
async def lifespan(app):
    config.data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    await telegram.start()
    try:
        await downloads.start()
        yield
    finally:
        await downloads.stop()
        await telegram.stop()


app = FastAPI(title='Media Toolbox', lifespan=lifespan, docs_url=None, redoc_url=None)

def lan_allowed(request: Request):
    # LAN mode is opt-in and requires an explicit peer and Host allowlist.
    networks = [v.strip() for v in os.getenv('TOOLBOX_LAN_NETWORKS', '').split(',') if v.strip()]
    allowed_hosts = {v.strip().lower() for v in os.getenv('TOOLBOX_LAN_HOSTS', '').split(',') if v.strip()}
    if not networks or not allowed_hosts:
        return False
    try:
        networks = [ipaddress.ip_network(v) for v in networks]
    except ValueError:
        return False
    # The server must run with --no-proxy-headers to retain the socket peer.
    if any(key == 'forwarded' or key.startswith('x-forwarded-') or key == 'x-real-ip'
           for key in request.headers.keys()):
        return False
    hosts = request.headers.getlist('host')
    if len(hosts) != 1 or hosts[0].lower() not in allowed_hosts:
        return False
    try:
        peer = ipaddress.ip_address(request.client.host) if request.client else None
    except ValueError:
        return False
    return peer is not None and (any(peer in network for network in networks) or peer in (
        ipaddress.ip_address('127.0.0.1'), ipaddress.ip_address('::1')))


@app.middleware('http')
async def access(request: Request, call_next):
    if request.url.path == '/healthz':
        return await call_next(request)
    password = os.getenv('TOOLBOX_PASSWORD')
    lan_mode = os.getenv('TOOLBOX_LAN_NO_AUTH', '').lower() == 'true'
    if lan_mode:
        if not lan_allowed(request):
            return JSONResponse({'detail': '仅允许家庭局域网访问'}, 403)
    elif password:
        expected = 'Basic ' + base64.b64encode(('admin:' + password).encode()).decode()
        if not secrets.compare_digest(request.headers.get('authorization', '').encode(), expected.encode()):
            return JSONResponse({'detail': '请登录'}, 401, {'WWW-Authenticate': 'Basic realm="Media Toolbox"'})
    elif (request.client is None or request.client.host not in ('127.0.0.1', '::1', 'testclient')
          or request.url.hostname not in ('localhost', '127.0.0.1', '::1', 'testserver')):
        return JSONResponse({'detail': '请先配置 TOOLBOX_PASSWORD'}, 403)
    origin = request.headers.get('origin')
    try:
        valid_origin = not origin or (
            urlsplit(origin).scheme == request.url.scheme
            and urlsplit(origin).netloc == request.headers.get('host')
            and not urlsplit(origin).path and not urlsplit(origin).query
            and not urlsplit(origin).fragment)
    except ValueError:
        valid_origin = False
    if not valid_origin or request.headers.get('sec-fetch-site') == 'cross-site':
        return JSONResponse({'detail': '不允许跨站请求'}, 403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Frame-Options'] = 'DENY'
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse({'detail': '请求格式不正确，请检查输入'}, 422)


@app.get('/healthz')
def health():
    return {'ok': True}


@app.get('/api/runtime')
def runtime():
    bot = telegram._client
    return {'telegram_connected': bool(bot and bot.is_connected())}


app.include_router(config.router)
app.include_router(downloads.router)
app.include_router(resources)
app.include_router(removal)
app.mount('/assets', StaticFiles(directory=DIST / 'assets', check_dir=False), name='assets')


@app.get('/{path:path}')
def frontend(path: str):
    if path.startswith('api/'):
        raise HTTPException(404, '接口不存在')
    if path in ('favicon.svg', 'manifest.webmanifest', 'apple-touch-icon.png', 'icon.svg', 'manifest.json') and (DIST / path).is_file():
        return FileResponse(DIST / path)
    if not (DIST / 'index.html').is_file():
        raise HTTPException(503, '请先构建前端')
    return FileResponse(DIST / 'index.html')
