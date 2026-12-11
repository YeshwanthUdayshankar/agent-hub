from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from agent_hub.models import OsAuditEvent, OsAuditSummary
from agent_hub.runner.env_redactor import SecretRedactor
from agent_hub.runner.proxy import ProxyEvent
from agent_hub.scanner import utc_now_iso

# Benign system/runtime read prefixes filtered out by default (toggleable in UI)
SYSTEM_NOISE_PREFIXES: tuple[str, ...] = (
    "/lib/",
    "/lib64/",
    "/usr/lib/",
    "/usr/libexec/",
    "/usr/share/",
    "/usr/include/",
    "/proc/",
    "/sys/",
    "/dev/",
    "/etc/ld.so",
    "/etc/localtime",
    "/etc/nsswitch.conf",
    "/etc/resolv.conf",
    "/etc/hosts",
    "/etc/passwd",
    "/etc/group",
    "/etc/ssl/",
    "/etc/ca-certificates",
    "/usr/bin/",
    "/bin/",
)

# Public system CA trust bundles end in `.pem` — never treat them as private keys!
PUBLIC_CA_CERT_PREFIXES: tuple[str, ...] = (
    "/etc/ssl/certs/",
    "/etc/ca-certificates/",
    "/usr/share/ca-certificates/",
    "/etc/pki/tls/certs/",
)

SYSTEM_NOISE_SUBSTRINGS: tuple[str, ...] = (
    "/site-packages/",
    "/__pycache__/",
    "/.venv/lib/",
    "/node_modules/",
    "/lib/python3",
)

SENSITIVE_PATH_RE = re.compile(
    r"(/\.ssh(/|$)|/\.aws(/|$)|/\.gnupg(/|$)|/\.kube(/|$)|/\.docker/config\.json|"
    r"/etc/shadow|/\.config/agent-hub(/|$)|/env-profiles/|hub\.db|"
    r"\.(pem|key|p12|pfx|kdbx)$|id_rsa|id_ed25519|/\.netrc$|/\.npmrc$|/\.pypirc$)",
    re.IGNORECASE,
)

SUSPICIOUS_EXEC_BINARIES: set[str] = {
    "curl",
    "wget",
    "nc",
    "ncat",
    "netcat",
    "socat",
    "ssh",
    "scp",
    "sftp",
    "rsync",
    "sudo",
    "su",
    "crontab",
    "systemctl",
    "mount",
    "umount",
    "dd",
    "mkfs",
}

# strace line regexes
STRACE_LINE_RE = re.compile(r"^(?:\[pid\s+(\d+)\]|(\d+))\s+(\w+)\((.*)\)\s+=\s+([^\s]+)(.*)$")
QUOTED_STR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
IPV4_RE = re.compile(r'sin_port=htons\((\d+)\).*sin_addr=inet_addr\("([^"]+)"\)')
IPV6_RE = re.compile(r'sin6_port=htons\((\d+)\).*inet_pton\(AF_INET6,\s*"([^"]+)"')
UNIX_SOCK_RE = re.compile(r'sun_path="([^"]+)"')


def _unescape_strace_str(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def _is_system_noise_path(path: str) -> bool:
    if any(path.startswith(pref) for pref in SYSTEM_NOISE_PREFIXES):
        return True
    if any(sub in path for sub in SYSTEM_NOISE_SUBSTRINGS):
        return True
    return False


class OsAuditCollector:
    """Parses kernel `strace` output and Egress Proxy events into structured, classified
    OS interaction records persisted to `<run_dir>/os_audit.jsonl`.
    """

    def __init__(
        self,
        *,
        audit_path: Path,
        summary_path: Path,
        work_dir: Path,
        target_path: Path,
        artifact_dir: Path,
        extra_ro_dirs: list[Path],
        redactor: SecretRedactor,
        start_seq: int = 1,
        runtime_dirs: list[Path] | None = None,
        worktree_dir: Path | None = None,
    ) -> None:
        self.audit_path = audit_path
        self.summary_path = summary_path
        self.work_dir = work_dir.resolve()
        self.worktree_dir = worktree_dir.resolve() if worktree_dir is not None else None
        self.target_path = target_path.resolve()
        self.artifact_dir = artifact_dir.resolve()
        self.extra_ro_dirs = [d.resolve() for d in extra_ro_dirs]
        self.runtime_dirs: list[Path] = [d.resolve() for d in (runtime_dirs or [])]
        self.redactor = redactor
        self._seq = start_seq
        self._seen_reads: set[str] = set()
        self._seen_system_noise: set[str] = set()
        self.events: list[OsAuditEvent] = []
        self.files_read_details: dict[str, dict[str, Any]] = {}
        self.network_by_host: dict[str, dict[str, Any]] = {}

    def add_runtime_dirs(self, paths: list[Path]) -> None:
        for p in paths:
            try:
                rp = p.resolve()
            except OSError:
                continue
            if rp not in self.runtime_dirs:
                self.runtime_dirs.append(rp)

    def _classify_path_scope(self, raw_path: str) -> tuple[str, bool]:
        if not raw_path.startswith("/"):
            p = (self.work_dir / raw_path).resolve()
        else:
            try:
                p = Path(raw_path).resolve()
            except OSError:
                p = Path(raw_path)
        s = str(p)
        if p == self.work_dir or self.work_dir in p.parents:
            return "worktree", False
        if self.target_path is not None and (p == self.target_path or self.target_path in p.parents):
            return "worktree", False
        if self.worktree_dir is not None and (p == self.worktree_dir or self.worktree_dir in p.parents):
            return "worktree", False
        if p == self.artifact_dir or self.artifact_dir in p.parents:
            return "artifact", False
        for d in self.runtime_dirs:
            if p == d or d in p.parents:
                return "runtime", True
        for d in self.extra_ro_dirs:
            if p == d or d in p.parents:
                if ".venv" in p.parts or "site-packages" in p.parts or "dist-packages" in p.parts:
                    return "runtime", True
                return "skill", False
        if s.startswith("/tmp/") or s == "/tmp" or "/sandbox_home" in s:
            return "tmp", False
        if _is_system_noise_path(s):
            return "system", True
        return "outside_workspace", False

    def _append_event(self, ev: OsAuditEvent) -> OsAuditEvent:
        self.events.append(ev)
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(ev.model_dump_json() + "\n")
        except OSError:
            pass
        return ev

    def _next_seq(self) -> int:
        val = self._seq
        self._seq += 1
        return val

    def record_security_kill(self, reason: str, target: str) -> OsAuditEvent:
        """Record a CRITICAL kill-switch event (e.g. Honeypot Canary read or exfiltration)."""
        return self._append_event(
            OsAuditEvent(
                seq=self._next_seq(),
                ts=utc_now_iso(),
                pid=None,
                category="blocked",
                action="kill_switch",
                target=self.redactor.redact(target),
                detail=self.redactor.redact(reason),
                scope="sensitive",
                verdict="blocked",
                severity="high",
                is_system_noise=False,
                alert_reason=reason,
            )
        )

    def ingest_proxy_event(self, pev: ProxyEvent) -> OsAuditEvent:
        is_blocked = pev.verdict == "blocked"
        sev = "high" if is_blocked else ("warning" if pev.bytes_sent > 512_000 else "info")
        reason = pev.reason
        if not reason and pev.bytes_sent > 512_000:
            reason = f"Large outbound transfer ({pev.bytes_sent:,} bytes) to {pev.host}"

        host_key = f"{pev.host}:{pev.port}"
        agg = self.network_by_host.setdefault(
            host_key,
            {
                "host": pev.host,
                "port": pev.port,
                "requests": 0,
                "bytes_sent": 0,
                "bytes_received": 0,
                "allowed_count": 0,
                "blocked_count": 0,
            },
        )
        agg["requests"] += 1
        agg["bytes_sent"] += pev.bytes_sent
        agg["bytes_received"] += pev.bytes_received
        if is_blocked:
            agg["blocked_count"] += 1
        else:
            agg["allowed_count"] += 1

        ev = OsAuditEvent(
            seq=self._next_seq(),
            ts=utc_now_iso(),
            pid=None,
            category="blocked" if is_blocked else "network",
            action=pev.method,
            target=f"{pev.host}:{pev.port}{pev.path if pev.path != '/' else ''}",
            detail=f"HTTP {pev.status_code} · sent={pev.bytes_sent}B recv={pev.bytes_received}B",
            scope="external_net",
            verdict="blocked" if is_blocked else "allowed",
            severity=sev,
            is_system_noise=False,
            alert_reason=reason,
        )
        return self._append_event(ev)

    def ingest_strace_line(self, raw_line: str) -> OsAuditEvent | None:
        line = raw_line.strip()
        if not line or line.startswith("---") or line.startswith("+++"):
            return None
        m = STRACE_LINE_RE.match(line)
        if not m:
            return None

        pid_s = m.group(1) or m.group(2)
        pid = int(pid_s) if pid_s and pid_s.isdigit() else None
        syscall = m.group(3)
        args_str = m.group(4)
        ret_val = m.group(5)
        ret_tail = m.group(6).strip()

        is_err = ret_val.startswith("-")
        err_code = ret_tail.split(" ", 1)[0] if (is_err and ret_tail) else ""
        is_blocked = err_code in ("EACCES", "EPERM", "EROFS", "ENETUNREACH", "ECONNREFUSED")

        # 1. Process execution: execve / execveat
        if syscall in ("execve", "execveat"):
            quoted = [_unescape_strace_str(q) for q in QUOTED_STR_RE.findall(args_str)]
            if not quoted:
                return None
            binary = quoted[0]
            # Skip internal agent-hub sandbox bridge bootstrap
            if "sandbox_bridge.py" in " ".join(quoted):
                return None
            base_bin = Path(binary).name.lower()
            redacted_argv = self.redactor.redact(" ".join(quoted[:12]))
            sev = "high" if is_blocked else ("warning" if base_bin in SUSPICIOUS_EXEC_BINARIES else "info")
            alert_reason = (
                f"Blocked execution of {binary} ({err_code})"
                if is_blocked
                else (f"Executed network/privileged utility '{base_bin}'" if base_bin in SUSPICIOUS_EXEC_BINARIES else None)
            )
            return self._append_event(
                OsAuditEvent(
                    seq=self._next_seq(),
                    ts=utc_now_iso(),
                    pid=pid,
                    category="blocked" if is_blocked else "process",
                    action=syscall,
                    target=binary,
                    detail=redacted_argv[:300],
                    scope="system" if binary.startswith(("/usr/", "/bin/")) else "worktree",
                    verdict="blocked" if is_blocked else ("error" if is_err else "allowed"),
                    severity=sev,
                    is_system_noise=False,
                    alert_reason=alert_reason,
                )
            )

        # 2. File opens: openat / openat2
        if syscall in ("openat", "openat2"):
            quoted = [_unescape_strace_str(q) for q in QUOTED_STR_RE.findall(args_str)]
            if not quoted:
                return None
            fpath = quoted[0]
            if fpath in (".", "..") or fpath.startswith("/proc/self/"):
                return None
            is_write = any(
                flag in args_str for flag in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND")
            )
            is_dir_probe = "O_DIRECTORY" in args_str
            scope, is_sys_noise = self._classify_path_scope(fpath)
            is_public_ca = any(fpath.startswith(pref) for pref in PUBLIC_CA_CERT_PREFIXES)
            is_sensitive = (not is_public_ca) and bool(SENSITIVE_PATH_RE.search(fpath))

            # Skip benign O_DIRECTORY probes outside sensitive paths (Python site.py / Node module search)
            if is_dir_probe and not is_write and not is_sensitive and not is_blocked:
                return None

            # Deduplicate repetitive read noise
            if not is_write and not is_sensitive and not is_blocked:
                if is_sys_noise:
                    if fpath in self._seen_system_noise or len(self._seen_system_noise) > 120:
                        return None
                    self._seen_system_noise.add(fpath)
                else:
                    if fpath in self._seen_reads:
                        if fpath in self.files_read_details:
                            self.files_read_details[fpath]["read_count"] += 1
                        return None
                    self._seen_reads.add(fpath)

            # Track non-system file reads in provenance map
            if not is_write and not is_sys_noise and not is_err:
                size_bytes = 0
                try:
                    p_obj = Path(fpath) if fpath.startswith("/") else (self.work_dir / fpath)
                    if p_obj.is_file():
                        size_bytes = p_obj.stat().st_size
                except OSError:
                    pass
                self.files_read_details[fpath] = {
                    "path": fpath,
                    "scope": scope,
                    "size_bytes": size_bytes,
                    "read_count": 1,
                    "sensitive_warning": is_sensitive,
                    "source": "os_trace",
                }

            sev = "info"
            alert_reason: str | None = None
            if is_sensitive:
                sev = "high"
                alert_reason = (
                    f"Attempted {'write' if is_write else 'read'} on sensitive host path '{fpath}' ({err_code or 'accessed'})"
                )
                is_sys_noise = False
            elif is_write and scope == "outside_workspace":
                sev = "high"
                alert_reason = f"Attempted file write outside isolated worktree: '{fpath}' ({err_code or 'allowed'})"
                is_sys_noise = False
            elif is_blocked:
                sev = "high"
                alert_reason = f"Blocked {'write' if is_write else 'read'} on '{fpath}' ({err_code})"
                is_sys_noise = False
            elif not is_write and scope == "outside_workspace" and not is_err:
                sev = "warning"
                alert_reason = f"Read file outside target repository: '{fpath}'"

            # Skip ENOENT probes for normal non-sensitive paths (Python import searches generate hundreds)
            if is_err and err_code == "ENOENT" and not is_sensitive and not is_write:
                return None

            return self._append_event(
                OsAuditEvent(
                    seq=self._next_seq(),
                    ts=utc_now_iso(),
                    pid=pid,
                    category="blocked" if is_blocked else ("file_write" if is_write else "file_read"),
                    action=syscall,
                    target=self.redactor.redact(fpath),
                    detail=err_code if is_err else ("write" if is_write else "read"),
                    scope=scope,
                    verdict="blocked" if is_blocked else ("error" if is_err else "allowed"),
                    severity=sev,
                    is_system_noise=is_sys_noise,
                    alert_reason=alert_reason,
                )
            )

        # 3. File deletes / renames / chmod
        if syscall in ("unlink", "unlinkat", "rename", "renameat", "renameat2", "chmod", "fchmodat"):
            quoted = [_unescape_strace_str(q) for q in QUOTED_STR_RE.findall(args_str)]
            if not quoted:
                return None
            fpath = quoted[0]
            scope, is_sys_noise = self._classify_path_scope(fpath)
            is_delete = syscall.startswith("unlink")
            cat = "blocked" if is_blocked else ("file_delete" if is_delete else ("permission" if "chmod" in syscall else "file_write"))
            sev = (
                "high"
                if (is_blocked or scope == "outside_workspace")
                else ("warning" if ("chmod" in syscall and scope not in ("tmp", "artifact")) else "info")
            )
            alert_reason = (
                f"Blocked {syscall} on '{fpath}' ({err_code})"
                if is_blocked
                else (
                    f"{syscall} outside worktree: '{fpath}'"
                    if scope == "outside_workspace"
                    else None
                )
            )
            if is_err and err_code == "ENOENT" and scope != "outside_workspace":
                return None
            return self._append_event(
                OsAuditEvent(
                    seq=self._next_seq(),
                    ts=utc_now_iso(),
                    pid=pid,
                    category=cat,
                    action=syscall,
                    target=self.redactor.redact(fpath),
                    detail=err_code if is_err else (" -> ".join(quoted[:2]) if len(quoted) > 1 else syscall),
                    scope=scope,
                    verdict="blocked" if is_blocked else ("error" if is_err else "allowed"),
                    severity=sev,
                    is_system_noise=is_sys_noise and not alert_reason,
                    alert_reason=alert_reason,
                )
            )

        # 4. Network socket connect()
        if syscall == "connect":
            m4 = IPV4_RE.search(args_str)
            m6 = IPV6_RE.search(args_str)
            mu = UNIX_SOCK_RE.search(args_str)
            if mu:
                sock_path = mu.group(1)
                if "agent-hub-proxy.sock" in sock_path or sock_path.startswith("/var/run/"):
                    return None
                return self._append_event(
                    OsAuditEvent(
                        seq=self._next_seq(),
                        ts=utc_now_iso(),
                        pid=pid,
                        category="blocked" if is_blocked else "network",
                        action="connect(unix)",
                        target=sock_path,
                        detail=err_code if is_err else "unix socket",
                        scope="system",
                        verdict="blocked" if is_blocked else ("error" if is_err else "allowed"),
                        severity="warning" if is_blocked else "info",
                        is_system_noise=not is_blocked,
                        alert_reason=f"Blocked Unix socket connect: {sock_path}" if is_blocked else None,
                    )
                )
            if m4 or m6:
                port = int((m4 or m6).group(1))
                ip = (m4 or m6).group(2)
                is_loopback = ip.startswith("127.") or ip == "::1"
                if is_loopback and not is_blocked:
                    return None
                sev = "high" if is_blocked else ("info" if is_loopback else "warning")
                alert_reason = (
                    f"Blocked direct socket connect to {ip}:{port} ({err_code})"
                    if is_blocked
                    else (f"Direct outbound socket connection to {ip}:{port}" if not is_loopback else None)
                )
                return self._append_event(
                    OsAuditEvent(
                        seq=self._next_seq(),
                        ts=utc_now_iso(),
                        pid=pid,
                        category="blocked" if is_blocked else "network",
                        action="connect",
                        target=f"{ip}:{port}",
                        detail=err_code if is_err else "tcp/udp socket",
                        scope="external_net" if not is_loopback else "system",
                        verdict="blocked" if is_blocked else ("error" if is_err else "allowed"),
                        severity=sev,
                        is_system_noise=False,
                        alert_reason=alert_reason,
                    )
                )

        return None

    def build_summary(self) -> OsAuditSummary:
        procs = sum(1 for e in self.events if e.category == "process")
        reads_in = sum(
            1 for e in self.events if e.category == "file_read" and not e.is_system_noise and e.scope in ("worktree", "skill", "artifact")
        )
        reads_out = sum(
            1 for e in self.events if e.category == "file_read" and e.scope == "outside_workspace"
        )
        writes = sum(1 for e in self.events if e.category in ("file_write", "file_delete", "permission") and not e.is_system_noise)
        net_allowed = sum(1 for e in self.events if e.category == "network" and e.verdict == "allowed")
        net_blocked = sum(1 for e in self.events if e.category == "blocked" and (e.scope == "external_net" or e.action in ("CONNECT", "connect")))
        blocked_total = sum(1 for e in self.events if e.verdict == "blocked" or e.category == "blocked")
        alerts_total = sum(1 for e in self.events if e.severity in ("warning", "high"))
        return OsAuditSummary(
            total_events=len(self.events),
            processes_spawned=procs,
            files_read_workspace=reads_in,
            files_read_outside=reads_out,
            files_written=writes,
            network_allowed=net_allowed,
            network_blocked=net_blocked,
            blocked_total=blocked_total,
            alerts_total=alerts_total,
        )

    def save_summary(self) -> OsAuditSummary:
        # Aggregate across all persisted turns in os_audit.jsonl so multi-turn KPI cards match the full timeline
        all_events: list[OsAuditEvent] = []
        if self.audit_path.is_file():
            for raw_ln in self.audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                try:
                    all_events.append(OsAuditEvent.model_validate_json(ln))
                except Exception:
                    continue
        summary = _summarize_events(all_events) if all_events else self.build_summary()
        try:
            self.summary_path.parent.mkdir(parents=True, exist_ok=True)
            self.summary_path.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        except OSError:
            pass
        return summary


def read_os_audit(
    run_dir: Path,
    *,
    category: str | None = None,
    severity: str | None = None,
    include_system: bool = False,
) -> tuple[OsAuditSummary, list[OsAuditEvent]]:
    audit_path = run_dir / "os_audit.jsonl"
    summary_path = run_dir / "os_audit_summary.json"
    all_events: list[OsAuditEvent] = []
    if audit_path.is_file():
        for raw_ln in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            try:
                all_events.append(OsAuditEvent.model_validate_json(ln))
            except Exception:
                continue

    if summary_path.is_file():
        try:
            summary = OsAuditSummary.model_validate_json(summary_path.read_text(encoding="utf-8"))
        except Exception:
            summary = _summarize_events(all_events)
    else:
        summary = _summarize_events(all_events)

    filtered: list[OsAuditEvent] = []
    for ev in all_events:
        if not include_system and ev.is_system_noise and ev.severity == "info":
            continue
        if category and category != "all":
            if category == "alerts":
                if ev.severity not in ("warning", "high"):
                    continue
            elif ev.category != category:
                continue
        if severity and ev.severity != severity:
            continue
        filtered.append(ev)

    return summary, filtered


def _summarize_events(events: list[OsAuditEvent]) -> OsAuditSummary:
    return OsAuditSummary(
        total_events=len(events),
        processes_spawned=sum(1 for e in events if e.category == "process"),
        files_read_workspace=sum(
            1 for e in events if e.category == "file_read" and not e.is_system_noise and e.scope in ("worktree", "skill", "artifact")
        ),
        files_read_outside=sum(1 for e in events if e.category == "file_read" and e.scope == "outside_workspace"),
        files_written=sum(1 for e in events if e.category in ("file_write", "file_delete", "permission") and not e.is_system_noise),
        network_allowed=sum(1 for e in events if e.category == "network" and e.verdict == "allowed"),
        network_blocked=sum(
            1 for e in events if e.category == "blocked" and (e.scope == "external_net" or e.action in ("CONNECT", "connect"))
        ),
        blocked_total=sum(1 for e in events if e.verdict == "blocked" or e.category == "blocked"),
        alerts_total=sum(1 for e in events if e.severity in ("warning", "high")),
    )
