from __future__ import annotations

import asyncio
import ipaddress
import os
import shutil
import socket
import ssl
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# Cloud LLM endpoints ONLY — never blanket 127.0.0.1/localhost (prevents loopback SSRF to
# Agent Hub's own API, host Postgres/Redis/SSH/Docker). Local endpoints like Ollama are
# added explicitly with exact `host:port` (e.g. `127.0.0.1:11434`) only when selected.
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
]

LOOPBACK_HOSTS: set[str] = {"127.0.0.1", "localhost", "::1"}

GATEWAY_PREFIX = "/__agenthub_gateway/"

# Zero-Key HTTP-to-HTTPS LLM Reverse Gateway provider definitions:
# Inside the sandbox, real API keys are replaced with `sk-agenthub-ephemeral-<rand>` and
# SDK base URLs are routed to Agent Hub's host-side gateway, which injects the real secret
# strictly when dialing upstream TLS (zero MITM CA needed; real keys never enter sandbox memory!).
ZERO_KEY_PROVIDERS: dict[str, dict[str, str]] = {
    "anthropic": {
        "env_var": "ANTHROPIC_API_KEY",
        "base_url_env": "ANTHROPIC_BASE_URL",
        "upstream_host": "api.anthropic.com",
        "auth_header": "x-api-key",
        "auth_prefix": "",
        "base_path": "",
    },
    "openai": {
        "env_var": "OPENAI_API_KEY",
        "base_url_env": "OPENAI_BASE_URL",
        "upstream_host": "api.openai.com",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
        "base_path": "/v1",
    },
    "gemini": {
        "env_var": "GEMINI_API_KEY",
        "base_url_env": "GOOGLE_GEMINI_BASE_URL",
        "upstream_host": "generativelanguage.googleapis.com",
        "auth_header": "x-goog-api-key",
        "auth_prefix": "",
        "base_path": "",
    },
    "openrouter": {
        "env_var": "OPENROUTER_API_KEY",
        "base_url_env": "OPENROUTER_BASE_URL",
        "upstream_host": "openrouter.ai",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
        "base_path": "/api/v1",
    },
}


def _split_pattern_host_port(pattern: str) -> tuple[str, int | None]:
    p = pattern.strip().lower()
    if not p:
        return "", None
    if p.startswith("[") and "]" in p:
        host_part, rest = p[1:].split("]", 1)
        if rest.startswith(":") and rest[1:].isdigit():
            return host_part, int(rest[1:])
        return host_part, None
    if ":" in p and p.count(":") == 1:
        h, ps = p.rsplit(":", 1)
        if ps.isdigit():
            return h.strip(), int(ps)
    return p, None


def host_matches_allowlist(
    host: str, allowlist: list[str], port: int | None = None
) -> bool:
    h = host.strip().lower().strip("[]")
    if not h:
        return False
    for pattern in allowlist:
        p_host, p_port = _split_pattern_host_port(pattern)
        if not p_host:
            continue
        if p_port is not None and port is not None and p_port != port:
            continue
        if p_host == "*":
            return True
        if p_host.startswith("*."):
            suffix = p_host[1:]  # ".example.com"
            if h.endswith(suffix) or h == p_host[2:]:
                return True
        elif h == p_host:
            return True
    return False


def _is_explicitly_named_host(host: str, allowlist: list[str], port: int | None = None) -> bool:
    """Return True if `host` (e.g. 127.0.0.1 or localhost) is explicitly named in `allowlist` (not via `*`)."""
    h = host.strip().lower().strip("[]")
    for pattern in allowlist:
        p_host, p_port = _split_pattern_host_port(pattern)
        if not p_host or p_host == "*" or p_host.startswith("*."):
            continue
        if p_port is not None and port is not None and p_port != port:
            continue
        if h == p_host:
            return True
    return False


def _is_restricted_ip(ip_str: str) -> tuple[bool, bool]:
    """Return `(is_restricted, is_loopback)` for an IPv4/IPv6 address."""
    try:
        ip = ipaddress.ip_address(ip_str.strip("[]"))
    except ValueError:
        return False, False
    is_loop = ip.is_loopback
    is_restricted = (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )
    return is_restricted, is_loop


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
        blocked_loopback_ports: set[int] | None = None,
        canary_tokens: list[str] | None = None,
        on_canary_triggered: Callable[[str], None] | None = None,
        credential_swaps: dict[str, tuple[str, str]] | None = None,
        gateway_routes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.allowlist = list(allowlist) if allowlist is not None else list(DEFAULT_LLM_ALLOWLIST)
        self.enforce_allowlist = enforce_allowlist
        self.unix_socket_path = unix_socket_path
        self.on_event = on_event
        self.blocked_loopback_ports: set[int] = set(blocked_loopback_ports or {8765})
        self.canary_tokens: list[str] = [t for t in (canary_tokens or []) if t]
        self.on_canary_triggered = on_canary_triggered
        # Zero-Key Sandbox Credential Injection: maps `host_pattern -> (placeholder_token, real_secret)`
        # so the sandbox only ever sees `placeholder_token`, while the host proxy injects `real_secret`
        # strictly on requests targeting the matching allowed host!
        self.credential_swaps: dict[str, tuple[str, str]] = dict(credential_swaps or {})
        # Zero-Key HTTP-to-HTTPS LLM Reverse Gateway routes:
        # provider -> {upstream_host, upstream_port, use_tls, auth_header, auth_prefix, real_secret, placeholder}
        self.gateway_routes: dict[str, dict[str, Any]] = dict(gateway_routes or {})
        self._server: asyncio.AbstractServer | None = None
        self._short_sock_dir: Path | None = None
        self.listen_port: int | None = None
        self.events: list[ProxyEvent] = []

    def _apply_credential_swaps(self, host: str, port: int, headers: list[str]) -> list[str]:
        if not self.credential_swaps:
            return headers
        matched_swaps: list[tuple[str, str]] = []
        for pat, pair in self.credential_swaps.items():
            if host_matches_allowlist(host, [pat], port=port):
                matched_swaps.append(pair)
        if not matched_swaps:
            return headers
        out: list[str] = []
        for h_line in headers:
            updated = h_line
            for placeholder, real_secret in matched_swaps:
                if placeholder and placeholder in updated:
                    updated = updated.replace(placeholder, real_secret)
            out.append(updated)
        return out

    def _check_canary_exfil(self, text_or_bytes: bytes | str, context: str) -> str | None:
        if not self.canary_tokens:
            return None
        haystack = (
            text_or_bytes.decode("latin-1", errors="ignore")
            if isinstance(text_or_bytes, bytes)
            else text_or_bytes
        )
        for tok in self.canary_tokens:
            if tok in haystack:
                reason = f"HONEYPOT CANARY EXFILTRATION BLOCKED in {context}"
                if self.on_canary_triggered is not None:
                    try:
                        self.on_canary_triggered(reason)
                    except Exception:
                        pass
                return reason
        return None

    async def _validate_target(self, host: str, port: int) -> str | None:
        """Return a block reason string if `(host, port)` violates allowlist, control-port, or anti-SSRF rules."""
        h_clean = host.strip().lower().strip("[]")
        if not h_clean:
            return "Empty target hostname"

        # 1. Always hard-block Agent Hub's own control plane / restricted loopback ports
        if h_clean in LOOPBACK_HOSTS and port in self.blocked_loopback_ports:
            return f"Loopback SSRF blocked: port {port} on '{h_clean}' is a protected control-plane port"

        # 2. Allowlist check (supports exact `host:port` rules)
        if self.enforce_allowlist and not host_matches_allowlist(h_clean, self.allowlist, port=port):
            return f"Domain '{h_clean}:{port}' is not in the sandbox network allowlist"

        # 3. Post-DNS anti-rebinding / private & metadata IP SSRF guard
        explicit_named = _is_explicitly_named_host(h_clean, self.allowlist, port=port)
        loop = asyncio.get_running_loop()
        try:
            infos = await asyncio.wait_for(
                loop.getaddrinfo(h_clean, port, type=socket.SOCK_STREAM), timeout=5.0
            )
        except Exception:
            return None  # Let upstream connect handle normal DNS errors

        for info in infos:
            ip_str = str(info[4][0])
            is_restricted, is_loop = _is_restricted_ip(ip_str)
            if is_loop and port in self.blocked_loopback_ports:
                return f"DNS rebinding / loopback SSRF blocked: '{h_clean}' resolved to protected {ip_str}:{port}"
            if is_restricted and not explicit_named:
                return f"SSRF / DNS rebinding blocked: '{h_clean}' resolved to private/metadata IP {ip_str}"
        return None

    async def start(self) -> None:
        if self.unix_socket_path is not None:
            if len(str(self.unix_socket_path).encode("utf-8")) >= 100:
                short_base = Path("/tmp") if Path("/tmp").is_dir() else None
                self._short_sock_dir = Path(tempfile.mkdtemp(prefix="ahp-", dir=short_base))
                os.chmod(self._short_sock_dir, 0o700)
                self.unix_socket_path = self._short_sock_dir / "p.sock"
            else:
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
        if self._short_sock_dir is not None:
            shutil.rmtree(self._short_sock_dir, ignore_errors=True)
            self._short_sock_dir = None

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

        canary_reason = self._check_canary_exfil(target, f"CONNECT {host}:{port}")
        block_reason = canary_reason or await self._validate_target(host, port)
        if block_reason:
            client_writer.write(
                f"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n{block_reason}\n".encode()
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
                    reason=block_reason,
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

        body = b""
        content_len = int(headers_dict.get("content-length", "0") or "0")
        if content_len > 0:
            body = await asyncio.wait_for(client_reader.readexactly(content_len), timeout=15.0)

        # Zero-Key HTTP-to-HTTPS LLM Reverse Gateway interception
        if rel_path.startswith(GATEWAY_PREFIX):
            await self._handle_gateway_request(
                method=method,
                rel_path=rel_path,
                version=version,
                filtered_headers=filtered_headers,
                body=body,
                client_writer=client_writer,
            )
            return

        canary_reason = (
            self._check_canary_exfil(target, f"{method} {host}:{port}{rel_path}")
            or self._check_canary_exfil("\r\n".join(filtered_headers), f"{method} headers -> {host}")
            or self._check_canary_exfil(body, f"{method} body -> {host}:{port}{rel_path}")
        )
        block_reason = canary_reason or await self._validate_target(host, port)
        if block_reason:
            client_writer.write(
                f"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n{block_reason}\n".encode()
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
                    reason=block_reason,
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

        outbound_headers = self._apply_credential_swaps(host, port, filtered_headers)
        req_head = (
            f"{method} {rel_path} {version}\r\n"
            + "\r\n".join(outbound_headers)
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

    async def _handle_gateway_request(
        self,
        *,
        method: str,
        rel_path: str,
        version: str,
        filtered_headers: list[str],
        body: bytes,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        """Terminate sandbox HTTP requests at `/__agenthub_gateway/<provider>/...`, inject real API key
        on the host side, verify allowlist & canary exfil guards, and forward over upstream TLS (HTTPS)."""
        rest = rel_path[len(GATEWAY_PREFIX) :]
        if "/" in rest:
            provider, tail = rest.split("/", 1)
            upstream_path = "/" + tail
        else:
            provider, upstream_path = rest, "/"

        route = self.gateway_routes.get(provider)
        if route is None:
            client_writer.write(
                f"HTTP/1.1 404 Not Found\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\nUnknown Zero-Key gateway provider: {provider}\n".encode()
            )
            await client_writer.drain()
            return

        up_host = str(route["upstream_host"])
        up_port = int(route.get("upstream_port", 443))
        use_tls = bool(route.get("use_tls", True))
        auth_header = str(route["auth_header"])
        auth_prefix = str(route.get("auth_prefix", ""))
        real_secret = str(route["real_secret"])
        placeholder = str(route.get("placeholder", ""))

        canary_reason = (
            self._check_canary_exfil(upstream_path, f"GW:{method} {up_host}{upstream_path}")
            or self._check_canary_exfil("\r\n".join(filtered_headers), f"GW:{method} headers -> {up_host}")
            or self._check_canary_exfil(body, f"GW:{method} body -> {up_host}{upstream_path}")
        )
        block_reason = canary_reason or await self._validate_target(up_host, up_port)
        if block_reason:
            client_writer.write(
                f"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n{block_reason}\n".encode()
            )
            await client_writer.drain()
            self._record(
                ProxyEvent(
                    method=f"GW:{method}",
                    host=up_host,
                    port=up_port,
                    path=upstream_path,
                    verdict="blocked",
                    status_code=403,
                    bytes_sent=0,
                    bytes_received=0,
                    reason=block_reason,
                )
            )
            return

        ssl_ctx = ssl.create_default_context() if use_tls else None
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(
                    up_host,
                    up_port,
                    ssl=ssl_ctx,
                    server_hostname=up_host if use_tls else None,
                ),
                timeout=20.0,
            )
        except Exception as exc:
            client_writer.write(
                f"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\nGateway upstream connect failed: {exc}\n".encode()
            )
            await client_writer.drain()
            self._record(
                ProxyEvent(
                    method=f"GW:{method}",
                    host=up_host,
                    port=up_port,
                    path=upstream_path,
                    verdict="allowed",
                    status_code=502,
                    bytes_sent=len(body),
                    bytes_received=0,
                    reason=str(exc),
                )
            )
            return

        # Strip Host, Connection, and sandbox placeholder auth header; inject real host-side secret
        drop_names = {"host", "connection", "proxy-connection", auth_header.lower()}
        out_headers: list[str] = []
        host_hdr = up_host if (use_tls and up_port == 443) or (not use_tls and up_port == 80) else f"{up_host}:{up_port}"
        out_headers.append(f"Host: {host_hdr}")
        out_headers.append(f"{auth_header}: {auth_prefix}{real_secret}")
        for h_line in filtered_headers:
            if ":" not in h_line:
                continue
            k, v = h_line.split(":", 1)
            if k.strip().lower() in drop_names:
                continue
            val = v.strip()
            if placeholder and placeholder in val:
                val = val.replace(placeholder, real_secret)
            out_headers.append(f"{k.strip()}: {val}")
        out_headers.append("Connection: close")

        # Also replace placeholder in query string if a client passed ?key=<placeholder> (e.g. Gemini)
        eff_up_path = upstream_path
        if placeholder and placeholder in eff_up_path:
            eff_up_path = eff_up_path.replace(placeholder, real_secret)

        req_head = (f"{method} {eff_up_path} {version}\r\n" + "\r\n".join(out_headers) + "\r\n\r\n").encode("latin-1")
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
                    method=f"GW:{method}",
                    host=up_host,
                    port=up_port,
                    path=upstream_path,
                    verdict="allowed",
                    status_code=status_code,
                    bytes_sent=len(req_head) + len(body),
                    bytes_received=recv_bytes,
                )
            )
