"""In-sandbox loopback TCP -> Unix Domain Socket proxy bridge.

Executed inside `bwrap --unshare-net` so that the sandboxed process has zero direct
internet connectivity, while HTTP_PROXY / HTTPS_PROXY traffic flows over the mounted
Unix socket to Agent Hub's host-side EgressAllowlistProxy.

Usage:
    python3 sandbox_bridge.py <unix_socket_path> -- <cmd> [args...]
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading


def _relay(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(16384)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _handle_conn(client_sock: socket.socket, uds_path: str) -> None:
    uds = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        uds.connect(uds_path)
    except OSError:
        client_sock.close()
        uds.close()
        return
    t1 = threading.Thread(target=_relay, args=(client_sock, uds), daemon=True)
    t2 = threading.Thread(target=_relay, args=(uds, client_sock), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    try:
        client_sock.close()
    except OSError:
        pass
    try:
        uds.close()
    except OSError:
        pass


def main() -> int:
    if "--" not in sys.argv:
        sys.stderr.write("Usage: sandbox_bridge.py <unix_socket_path> -- <cmd> [args...]\n")
        return 2
    sep = sys.argv.index("--")
    if sep < 2 or sep + 1 >= len(sys.argv):
        sys.stderr.write("Missing socket path or command\n")
        return 2
    uds_path = sys.argv[1]
    child_argv = sys.argv[sep + 1 :]

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(64)

    stop_ev = threading.Event()

    def _accept_loop() -> None:
        srv.settimeout(0.5)
        while not stop_ev.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=_handle_conn, args=(conn, uds_path), daemon=True).start()

    threading.Thread(target=_accept_loop, daemon=True).start()

    proxy_url = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        env[key] = proxy_url
    # Do NOT bypass proxy for 127.0.0.1/localhost inside `--unshare-net`: host loopback services
    # (e.g. Ollama on host 127.0.0.1:11434) are only reachable through the UDS allowlist proxy!
    env["NO_PROXY"] = ""
    env["no_proxy"] = ""

    # Wire Zero-Key HTTP-to-HTTPS LLM Gateway base URLs to this sandbox-local loopback bridge port
    # Format: "provider:BASE_URL_ENV:base_path,..."
    zk_spec = env.pop("AGENT_HUB_ZERO_KEY_PROVIDERS", "").strip()
    if zk_spec:
        for item in zk_spec.split(","):
            parts = item.split(":", 2)
            if len(parts) == 3 and parts[0] and parts[1]:
                prov, base_env, base_path = parts
                env[base_env] = f"http://127.0.0.1:{port}/__agenthub_gateway/{prov}{base_path}"

    # Preserve only inherited trace-pipe FDs referenced as `/dev/fd/<N>` (e.g. `strace -o
    # /dev/fd/13`). Everything else (including our listening socket) stays closed in the child.
    pass_fds: list[int] = []
    for arg in child_argv:
        if arg.startswith("/dev/fd/"):
            try:
                fd = int(arg[len("/dev/fd/") :])
                os.fstat(fd)
                pass_fds.append(fd)
            except (ValueError, OSError):
                pass

    proc = subprocess.Popen(child_argv, env=env, pass_fds=tuple(pass_fds))

    def _forward_sig(signum: int, _frame: object) -> None:
        try:
            proc.send_signal(signum)
        except OSError:
            pass

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _forward_sig)
        except OSError:
            pass

    try:
        return proc.wait()
    finally:
        stop_ev.set()
        try:
            srv.close()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
