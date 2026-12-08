"""Synchronous unprivileged Linux FIFO + inotify (IN_OPEN) Honeypot Canary trap.

When an untrusted process inside `bwrap` opens a decoy credential (`~/.ssh/id_rsa`,
`~/.aws/credentials`, `~/.agent-hub-canary.env`):
  1. Because the canary is a named pipe (FIFO) held open `O_RDWR` on the host with
     zero bytes written, the rogue process's `read()` blocks synchronously inside
     the Linux kernel—delivering 0 bytes and preventing it from printing or exiting.
  2. The kernel immediately delivers an `IN_OPEN` inotify event (< 1 ms) to Agent
     Hub's asyncio event loop (100% unprivileged—no root or CAP_SYS_ADMIN needed).
  3. Agent Hub fires `os.killpg(pid, SIGKILL)` so the hostile process group dies
     deterministically with `exit_code = -9` before exfiltrating anything.
"""

from __future__ import annotations

import asyncio
import ctypes
import errno
import os
import platform
import struct
from collections.abc import Callable
from pathlib import Path

IN_OPEN = 0x00000020
IN_NONBLOCK = 0x00000800
IN_CLOEXEC = 0x00080000
_INOTIFY_EVENT_STRUCT = struct.Struct("<iIII")


def _load_libc() -> ctypes.CDLL | None:
    if platform.system().lower() != "linux":
        return None
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.inotify_init1.argtypes = [ctypes.c_int]
        libc.inotify_init1.restype = ctypes.c_int
        libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        libc.inotify_add_watch.restype = ctypes.c_int
        return libc
    except Exception:
        return None


def supports_fifo_inotify() -> bool:
    """Return True if this host supports unprivileged Linux FIFO + inotify canary traps."""
    return _load_libc() is not None


class CanaryTrapWatcher:
    """Asyncio event-loop watcher holding canary FIFOs open O_RDWR and listening for IN_OPEN."""

    def __init__(
        self,
        fifo_pairs: list[tuple[Path, str]],
        on_triggered: Callable[[str, str], None],
    ) -> None:
        self._fifo_pairs = list(fifo_pairs)
        self._on_triggered = on_triggered
        self._libc = _load_libc()
        self._ifd: int | None = None
        self._hold_fds: list[int] = []
        self._wd_to_label: dict[int, str] = {}
        self._poll_fifos_list: list[tuple[Path, str]] = []
        self._poll_handle: asyncio.TimerHandle | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._fired = False

    @property
    def active(self) -> bool:
        return (self._ifd is not None and bool(self._wd_to_label)) or bool(self._poll_fifos_list)

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> bool:
        if not self._fifo_pairs or self._libc is None:
            return False
        ev_loop = loop or asyncio.get_running_loop()
        ifd = int(self._libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC))
        if ifd >= 0:
            self._ifd = ifd
            try:
                watch_failed = False
                for host_path, sandbox_label in self._fifo_pairs:
                    if not host_path.exists() and not host_path.is_fifo():
                        continue
                    if host_path.is_fifo():
                        hfd = os.open(str(host_path), os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
                        self._hold_fds.append(hfd)
                    wd = int(self._libc.inotify_add_watch(ifd, os.fsencode(str(host_path)), IN_OPEN))
                    if wd >= 0:
                        self._wd_to_label[wd] = sandbox_label
                    else:
                        watch_failed = True
                        break

                if not watch_failed and self._wd_to_label:
                    self._loop = ev_loop
                    self._loop.add_reader(ifd, self._on_readable)
                    return True
            except Exception:
                pass
            self.stop()

        # Fallback when host fs.inotify.max_user_watches / max_user_instances is exhausted (ENOSPC/EMFILE):
        # Keep FIFO traps unarmed on the write side so any sandbox reader blocks inside open(O_RDONLY),
        # and probe O_WRONLY|O_NONBLOCK (returns ENXIO until a reader opens, then succeeds with 0 bytes written).
        fifo_only = [(hp, lbl) for hp, lbl in self._fifo_pairs if hp.is_fifo()]
        if not fifo_only:
            return False
        self._loop = ev_loop
        self._poll_fifos_list = fifo_only
        self._poll_handle = self._loop.call_later(0.005, self._poll_fifos)
        return True

    def _poll_fifos(self) -> None:
        if self._fired or not self._poll_fifos_list:
            return
        for host_path, target_label in self._poll_fifos_list:
            try:
                wfd = os.open(str(host_path), os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as exc:
                if exc.errno == errno.ENXIO:
                    continue
                continue
            # Reader has opened the FIFO! Hold wfd open with 0 bytes written so read() stays blocked
            # in the kernel until SIGKILL terminates the rogue process group.
            self._hold_fds.append(wfd)
            self._fired = True
            reason = f"Honeypot Canary credential trap opened synchronously ({target_label})"
            try:
                self._on_triggered(reason, target_label)
            except Exception:
                pass
            return
        if not self._fired and self._loop is not None:
            self._poll_handle = self._loop.call_later(0.005, self._poll_fifos)

    def _on_readable(self) -> None:
        if self._ifd is None:
            return
        try:
            data = os.read(self._ifd, 4096)
        except BlockingIOError:
            return
        except OSError:
            return
        offset = 0
        size = _INOTIFY_EVENT_STRUCT.size
        while offset + size <= len(data):
            wd, mask, _cookie, name_len = _INOTIFY_EVENT_STRUCT.unpack_from(data, offset)
            offset += size + name_len
            if (mask & IN_OPEN) and wd in self._wd_to_label and not self._fired:
                self._fired = True
                target_label = self._wd_to_label[wd]
                reason = f"Honeypot Canary credential trap opened synchronously ({target_label})"
                try:
                    self._on_triggered(reason, target_label)
                except Exception:
                    pass
                break

    def stop(self) -> None:
        if self._poll_handle is not None:
            self._poll_handle.cancel()
            self._poll_handle = None
        self._poll_fifos_list.clear()
        if self._ifd is not None:
            if self._loop is not None:
                try:
                    self._loop.remove_reader(self._ifd)
                except Exception:
                    pass
            try:
                os.close(self._ifd)
            except OSError:
                pass
            self._ifd = None
        for fd in self._hold_fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self._hold_fds.clear()
        self._wd_to_label.clear()
        self._loop = None
