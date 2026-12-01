from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_LLM_ALLOWLIST: list[str] = [
    "api.anthropic.com",
    "*.anthropic.com",
    "generativelanguage.googleapis.com",
    "*.googleapis.com",
    "oauth2.googleapis.com",
    "accounts.google.com",
    "api.openai.com",
    "*.openai.com",
    "openrouter.ai",
    "127.0.0.1",
    "localhost",
]


def host_matches_allowlist(host: str, allowlist: list[str]) -> bool:
    h = host.strip().lower().strip("[]")
    if not h:
        return False
    for pattern in allowlist:
        p = pattern.strip().lower()
        if not p:
            continue
        if p == "*":
            return True
        if p.startswith("*."):
            suffix = p[1:]  # ".example.com"
            if h.endswith(suffix) or h == p[2:]:
                return True
        elif h == p:
            return True
    return False


@dataclass
class ProxyEvent:
    method: str
    host: str
    port: int
    path: str
    verdict: str  # "allowed" | "blocked"
    status_code: int
    bytes_sent: int
    bytes_received: int
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "host": self.host,
            "port": self.port,
            "path": self.path,
            "verdict": self.verdict,
            "status_code": self.status_code,
            "bytes_sent": self.bytes_sent,
            "bytes_received": self.bytes_received,
            "reason": self.reason,
        }


class EgressAllowlistProxy:
    """Async HTTP + HTTPS CONNECT egress proxy supporting Unix sockets (for bwrap --unshare-net)
    and loopback TCP (for host-monitored mode).

    Enforces domain allowlists when `enforce_allowlist=True` and logs every outbound request
    with host, port, verdict, and byte counts.
    """

    def __init__(
        self,
        *,
        allowlist: list[str] | None = None,
        enforce_allowlist: bool = True,
        unix_socket_path: Path | None = None,
        on_event: Callable[[ProxyEvent], None] | None = None,
    ) -> None:
        self.allowlist = list(allowlist) if allowlist is not None else list(DEFAULT_LLM_ALLOWLIST)
        self.enforce_allowlist = enforce_allowlist
        self.unix_socket_path = unix_socket_path
        self.on_event = on_event
        self._server: asyncio.AbstractServer | None = None
        self.listen_port: int | None = None
        self.events: list[ProxyEvent] = []

    async def start(self) -> None:
        if self.unix_socket_path is not None:
            self.unix_socket_path.parent.mkdir(parents=True, exist_ok=True)
            if self.unix_socket_path.exists():
                try:
                    self.unix_socket_path.unlink()
                except OSError:
                    pass
            self._server = await asyncio.start_unix_server(
                self._handle_client, path=str(self.unix_socket_path)
            )
            try:
                os.chmod(self.unix_socket_path, 0o600)
            except OSError:
                pass
        else:
            self._server = await asyncio.start_server(
                self._handle_client, host="127.0.0.1", port=0
            )
            socks = self._server.sockets
            if socks:
                self.listen_port = int(socks[0].getsockname()[1])

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=1.5)
            except Exception:
                pass
            self._server = None
        if self.unix_socket_path is not None and self.unix_socket_path.exists():
            try:
                self.unix_socket_path.unlink()
            except OSError:
                pass

    def _record(self, ev: ProxyEvent) -> None:
        self.events.append(ev)
        if self.on_event is not None:
            try:
                self.on_event(ev)
            except Exception:
                pass

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_bytes = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15.0)
        except Exception:
            writer.close()
            return

        try:
            header_text = header_bytes.decode("latin-1", errors="replace")
            lines = header_text.split("\r\n")
            if not lines:
                writer.close()
                return
            parts = lines[0].split(" ", 2)
            if len(parts) < 2:
                writer.close()
                return
            method, target = parts[0].upper(), parts[1]
            version = parts[2] if len(parts) > 2 else "HTTP/1.1"

            if method == "CONNECT":
                await self._handle_connect(target, reader, writer)
            else:
                await self._handle_http(method, target, version, lines[1:], reader, writer)
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _handle_connect(
        self,
        target: str,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        if ":" in target:
            host, port_s = target.rsplit(":", 1)
            try:
                port = int(port_s)
            except ValueError:
                port = 443
        else:
            host, port = target, 443

        allowed = (not self.enforce_allowlist) or host_matches_allowlist(host, self.allowlist)
        if not allowed:
            reason = f"Domain '{host}' is not in the sandbox network allowlist"
            client_writer.write(
                f"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n{reason}\n".encode()
            )
            await client_writer.drain()
            self._record(
                ProxyEvent(
                    method="CONNECT",
                    host=host,
                    port=port,
                    path="/",
                    verdict="blocked",
                    status_code=403,
                    bytes_sent=0,
                    bytes_received=0,
                    reason=reason,
                )
            )
            return

        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=15.0
            )
        except Exception as exc:
            client_writer.write(
                f"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\nUpstream connect failed: {exc}\n".encode()
            )
            await client_writer.drain()
            self._record(
                ProxyEvent(
                    method="CONNECT",
                    host=host,
                    port=port,
                    path="/",
                    verdict="allowed",
                    status_code=502,
                    bytes_sent=0,
                    bytes_received=0,
                    reason=str(exc),
                )
            )
            return

        client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await client_writer.drain()

        sent_bytes = 0
        recv_bytes = 0

        async def _pipe_c2u() -> None:
            nonlocal sent_bytes
            try:
                while True:
                    chunk = await client_reader.read(16384)
                    if not chunk:
                        break
                    sent_bytes += len(chunk)
                    up_writer.write(chunk)
                    await up_writer.drain()
            except Exception:
                pass
            finally:
                try:
                    up_writer.write_eof()
                except Exception:
                    pass

        async def _pipe_u2c() -> None:
            nonlocal recv_bytes
            try:
                while True:
                    chunk = await up_reader.read(16384)
                    if not chunk:
                        break
                    recv_bytes += len(chunk)
                    client_writer.write(chunk)
                    await client_writer.drain()
            except Exception:
                pass
            finally:
                try:
                    client_writer.write_eof()
                except Exception:
                    pass

        try:
            await asyncio.gather(_pipe_c2u(), _pipe_u2c())
        finally:
            try:
                up_writer.close()
            except Exception:
                pass
            self._record(
                ProxyEvent(
                    method="CONNECT",
                    host=host,
                    port=port,
                    path="/",
                    verdict="allowed",
                    status_code=200,
                    bytes_sent=sent_bytes,
                    bytes_received=recv_bytes,
                )
            )

    async def _handle_http(
        self,
        method: str,
        target: str,
        version: str,
        header_lines: list[str],
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        parsed = urlsplit(target)
        host = parsed.hostname or ""
        port = parsed.port or 80
        rel_path = parsed.path or "/"
        if parsed.query:
            rel_path += f"?{parsed.query}"

        # Fall back to Host header if origin-form path was sent
        headers_dict: dict[str, str] = {}
        filtered_headers: list[str] = []
        for ln in header_lines:
            if ":" in ln:
                k, v = ln.split(":", 1)
                lk = k.strip().lower()
                headers_dict[lk] = v.strip()
                if lk != "proxy-connection":
                    filtered_headers.append(f"{k.strip()}: {v.strip()}")
        if not host and "host" in headers_dict:
            hval = headers_dict["host"]
            if ":" in hval:
                host, ps = hval.rsplit(":", 1)
                port = int(ps) if ps.isdigit() else 80
            else:
                host = hval

        allowed = (not self.enforce_allowlist) or host_matches_allowlist(host, self.allowlist)
        if not allowed:
            reason = f"Domain '{host}' is not in the sandbox network allowlist"
            client_writer.write(
                f"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n{reason}\n".encode()
            )
            await client_writer.drain()
            self._record(
                ProxyEvent(
                    method=method,
                    host=host,
                    port=port,
                    path=rel_path,
                    verdict="blocked",
                    status_code=403,
                    bytes_sent=0,
                    bytes_received=0,
                    reason=reason,
                )
            )
            return

        body = b""
        content_len = int(headers_dict.get("content-length", "0") or "0")
        if content_len > 0:
            body = await asyncio.wait_for(client_reader.readexactly(content_len), timeout=15.0)

        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=15.0
            )
        except Exception as exc:
            client_writer.write(
                f"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\nUpstream connect failed: {exc}\n".encode()
            )
            await client_writer.drain()
            self._record(
                ProxyEvent(
                    method=method,
                    host=host,
                    port=port,
                    path=rel_path,
                    verdict="allowed",
                    status_code=502,
                    bytes_sent=len(body),
                    bytes_received=0,
                    reason=str(exc),
                )
            )
            return

        req_head = (
            f"{method} {rel_path} {version}\r\n"
            + "\r\n".join(filtered_headers)
            + "\r\nConnection: close\r\n\r\n"
        ).encode("latin-1")
        up_writer.write(req_head + body)
        await up_writer.drain()

        recv_bytes = 0
        status_code = 200
        first_chunk = True
        try:
            while True:
                chunk = await up_reader.read(16384)
                if not chunk:
                    break
                if first_chunk:
                    first_chunk = False
                    first_line = chunk.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
                    parts = first_line.split(" ")
                    if len(parts) >= 2 and parts[1].isdigit():
                        status_code = int(parts[1])
                recv_bytes += len(chunk)
                client_writer.write(chunk)
                await client_writer.drain()
        finally:
            try:
                up_writer.close()
            except Exception:
                pass
            self._record(
                ProxyEvent(
                    method=method,
                    host=host,
                    port=port,
                    path=rel_path,
                    verdict="allowed",
                    status_code=status_code,
                    bytes_sent=len(req_head) + len(body),
                    bytes_received=recv_bytes,
                )
            )
