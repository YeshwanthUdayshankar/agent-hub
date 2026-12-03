"""Zero-dependency Linux cBPF seccomp filter builder for `bwrap --seccomp <fd>`.

Blocks high-risk kernel-escape, module-loading, filesystem-mount, and io_uring syscalls
with `EPERM` while permitting normal user-space coding agent operations (Python, Node,
Git, compilers, test runners).

Architecture support: `x86_64` (`AUDIT_ARCH_X86_64`) and `aarch64` (`AUDIT_ARCH_AARCH64`).
Note: When `strace` is running inside `bwrap`, `ptrace` is excluded from the denylist so
`strace` can trace child processes cleanly; when `strace` is disabled (e.g. PTY or non-strace
runs), `ptrace` is also blocked.
"""

from __future__ import annotations

import errno
import os
import platform
import struct

# BPF opcodes
_BPF_LD = 0x00
_BPF_W = 0x00
_BPF_ABS = 0x20
_BPF_JMP = 0x05
_BPF_JEQ = 0x10
_BPF_K = 0x00
_BPF_RET = 0x06

# seccomp_data struct offsets
_OFFSET_NR = 0
_OFFSET_ARCH = 4

# Audit architectures
_AUDIT_ARCH_X86_64 = 0xC000003E
_AUDIT_ARCH_AARCH64 = 0xC00000B7

# Seccomp return actions
_SECCOMP_RET_ALLOW = 0x7FFF0000
_SECCOMP_RET_ERRNO = 0x00050000
_SECCOMP_RET_EPERM = _SECCOMP_RET_ERRNO | (errno.EPERM & 0xFFFF)

# High-risk syscalls blocked in sandboxed runs (returns EPERM)
_X86_64_DENY_SYSCALLS: dict[str, int] = {
    "ptrace": 101,
    "mount": 165,
    "umount2": 166,
    "swapon": 167,
    "swapoff": 168,
    "reboot": 169,
    "pivot_root": 155,
    "chroot": 161,
    "init_module": 175,
    "delete_module": 176,
    "kexec_load": 246,
    "perf_event_open": 298,
    "open_by_handle_at": 304,
    "process_vm_readv": 310,
    "process_vm_writev": 311,
    "finit_module": 313,
    "kexec_file_load": 320,
    "bpf": 321,
    "userfaultfd": 323,
    "io_uring_setup": 425,
    "io_uring_enter": 426,
    "io_uring_register": 427,
}

_AARCH64_DENY_SYSCALLS: dict[str, int] = {
    "ptrace": 117,
    "mount": 40,
    "umount2": 39,
    "swapon": 224,
    "swapoff": 225,
    "reboot": 142,
    "pivot_root": 41,
    "chroot": 51,
    "init_module": 105,
    "delete_module": 106,
    "kexec_load": 104,
    "perf_event_open": 241,
    "open_by_handle_at": 265,
    "process_vm_readv": 270,
    "process_vm_writev": 271,
    "finit_module": 273,
    "kexec_file_load": 294,
    "bpf": 280,
    "userfaultfd": 282,
    "io_uring_setup": 425,
    "io_uring_enter": 426,
    "io_uring_register": 427,
}

_SOCK_FILTER_STRUCT = struct.Struct("<HBBI")


def _stmt(code: int, k: int) -> bytes:
    return _SOCK_FILTER_STRUCT.pack(code, 0, 0, k)


def _jump(code: int, k: int, jt: int, jf: int) -> bytes:
    return _SOCK_FILTER_STRUCT.pack(code, jt, jf, k)


def build_seccomp_bpf(*, allow_ptrace: bool = False, machine: str | None = None) -> tuple[bytes, list[str]] | None:
    """Compile a minimal Linux cBPF seccomp denylist program for the current architecture.

    Returns `(bpf_bytes, blocked_syscall_names)` or `None` on unsupported platforms/architectures.
    """
    if platform.system().lower() != "linux" and machine is None:
        return None
    arch_name = (machine or platform.machine()).lower()
    if arch_name in ("x86_64", "amd64"):
        audit_arch = _AUDIT_ARCH_X86_64
        table = dict(_X86_64_DENY_SYSCALLS)
    elif arch_name in ("aarch64", "arm64"):
        audit_arch = _AUDIT_ARCH_AARCH64
        table = dict(_AARCH64_DENY_SYSCALLS)
    else:
        return None

    if allow_ptrace:
        table.pop("ptrace", None)

    names = sorted(table.keys())
    nrs = [table[n] for n in names]

    # Program layout:
    #   [0] LD arch
    #   [1] JEQ audit_arch -> +1 (load nr), else -> deny_end (return EPERM on foreign ABI!)
    #   [2] LD nr
    #   [3..3+N-1] for each nr: JEQ nr -> jump to ret_eperm, else next
    #   [3+N] RET ALLOW
    #   [3+N+1] RET EPERM
    total_checks = len(nrs)
    insns: list[bytes] = [
        _stmt(_BPF_LD | _BPF_W | _BPF_ABS, _OFFSET_ARCH),
        # If arch matches, skip 0 instructions (go to insn 2); else jump to RET EPERM at offset (1 + total_checks + 1)
        _jump(_BPF_JMP | _BPF_JEQ | _BPF_K, audit_arch, 0, total_checks + 2),
        _stmt(_BPF_LD | _BPF_W | _BPF_ABS, _OFFSET_NR),
    ]
    for idx, nr in enumerate(nrs):
        # Distance from current insn (3 + idx) to RET EPERM (3 + total_checks + 1):
        # jump offset = target - (current + 1) = (total_checks + 1) - (idx + 1) = total_checks - idx
        jt = total_checks - idx
        insns.append(_jump(_BPF_JMP | _BPF_JEQ | _BPF_K, nr, jt, 0))
    insns.append(_stmt(_BPF_RET | _BPF_K, _SECCOMP_RET_ALLOW))
    insns.append(_stmt(_BPF_RET | _BPF_K, _SECCOMP_RET_EPERM))
    return b"".join(insns), names


def create_seccomp_fd(*, allow_ptrace: bool = False) -> tuple[int, list[str]] | None:
    """Create an inheritable readable FD containing compiled seccomp BPF bytecode for `bwrap --seccomp <fd>`."""
    built = build_seccomp_bpf(allow_ptrace=allow_ptrace)
    if built is None:
        return None
    bpf_bytes, names = built
    # Prefer Linux memfd_create (zero pipe-buffer limit, seekable, auto-cleaned on close)
    try:
        mfd = os.memfd_create("agent-hub-seccomp", 0)
        os.write(mfd, bpf_bytes)
        os.lseek(mfd, 0, os.SEEK_SET)
        os.set_inheritable(mfd, True)
        return mfd, names
    except (AttributeError, OSError):
        pass
    # Fallback to an anonymous pipe (BPF program is < 300 bytes, easily fits in kernel pipe buffer)
    r_fd, w_fd = os.pipe()
    try:
        os.write(w_fd, bpf_bytes)
    finally:
        os.close(w_fd)
    os.set_inheritable(r_fd, True)
    return r_fd, names
