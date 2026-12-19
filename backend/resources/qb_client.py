from __future__ import annotations

import http.cookiejar
import json
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

class QBWriteError(RuntimeError):
    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class QBClient:
    """Ordinary QB client for signed-off removals."""

    GET_PATHS = {"/api/v2/torrents/info", "/api/v2/torrents/files"}
    POST_PATHS = {"/api/v2/auth/login", "/api/v2/torrents/delete"}

    @staticmethod
    def _validate_hash(torrent_hash: str) -> str:
        if len(torrent_hash) != 40 or any(ch not in "0123456789abcdefABCDEF" for ch in torrent_hash):
            raise ValueError("invalid_qb_v1_hash")
        return torrent_hash

    def __init__(self, base_url: str | None = None, opener: Any | None = None, timeout: float = 12.0):
        if not base_url:
            raise ValueError("qb_url_required")
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise ValueError("invalid_qb_url")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        if opener is None:
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                                                   urllib.request.HTTPCookieProcessor(jar))
        self.opener = opener

    def _send(self, path: str, *, method: str, fields: dict[str, str] | None = None) -> bytes:
        if ((method == "GET" and path not in self.GET_PATHS)
                or (method == "POST" and path not in self.POST_PATHS)
                or method not in {"GET", "POST"}):
            raise ValueError("qb_endpoint_not_allowlisted")
        query = urllib.parse.urlencode(fields or {}) if method == "GET" else ""
        url = self.base_url + path + ("?" + query if query else "")
        headers: dict[str, str] = {}
        body: bytes | None = None
        if method == "POST":
            body = urllib.parse.urlencode(fields or {}).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                cap = 16_000_000 if path.endswith("/torrents/info") else (4_000_000 if path.endswith("/torrents/files") else 1_000_000)
                data = response.read(cap + 1)
                if len(data) > cap:
                    raise QBWriteError("response_too_large")
                return data
        except urllib.error.HTTPError as exc:
            raise QBWriteError(f"http_{exc.code}") from None
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                status = "timeout"
            elif isinstance(reason, ConnectionResetError):
                status = "connection_reset"
            elif isinstance(reason, ConnectionRefusedError):
                status = "connection_refused"
            else:
                status = "network_error"
            raise QBWriteError(status) from None
        except (TimeoutError, socket.timeout):
            raise QBWriteError("timeout") from None
        except ConnectionResetError:
            raise QBWriteError("connection_reset") from None
        except ssl.SSLCertVerificationError:
            raise QBWriteError("tls_certificate_error") from None
        except OSError:
            raise QBWriteError("network_error") from None

    def login(self, username: str, password: str) -> bool:
        response = self._send("/api/v2/auth/login", method="POST",
                              fields={"username": username, "password": password})
        return response.strip() == b"Ok."

    def info(self, torrent_hash: str | None = None) -> list[dict[str, Any]]:
        if torrent_hash is None:
            fields = {"filter": "all"}
        else:
            fields = {"hashes": self._validate_hash(torrent_hash)}
        raw = self._send("/api/v2/torrents/info", method="GET", fields=fields)
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise QBWriteError("unknown_info_response") from None
        if not isinstance(result, list) or not all(isinstance(row, dict) for row in result):
            raise QBWriteError("unknown_info_response")
        return result

    def files(self, torrent_hash: str) -> list[dict[str, Any]]:
        self._validate_hash(torrent_hash)
        raw = self._send("/api/v2/torrents/files", method="GET", fields={"hash": torrent_hash})
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise QBWriteError("unknown_files_response") from None
        if not isinstance(result, list) or not all(isinstance(row, dict) for row in result):
            raise QBWriteError("unknown_files_response")
        return result

    def delete(self, torrent_hash: str) -> bytes:
        self._validate_hash(torrent_hash)
        return self._send("/api/v2/torrents/delete", method="POST",
                          fields={"hashes": torrent_hash, "deleteFiles": "true"})
