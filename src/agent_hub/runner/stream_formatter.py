from __future__ import annotations

import json
import re
from typing import Any

MAX_PARAM_CHARS = 400
MAX_OUTPUT_CHARS = 6000

ASK_TOOL_NAMES = {
    "ask_question",
    "ask_permission",
    "ask_custom_permission",
    "askuserquestion",
    "ask_user",
    "request_user_input",
}

QUESTION_HINT_RE = re.compile(
    r"(\?\s*$|please (confirm|choose|specify|provide|let me know|reply|answer)|"
    r"which (option|approach|repo|file|branch|model)|"
    r"would you like me to|do you want me to|should i proceed)",
    re.IGNORECASE,
)


def _compact_json(value: Any, limit: int = MAX_PARAM_CHARS) -> str:
    try:
        rendered = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    except Exception:
        rendered = str(value)
    if len(rendered) > limit:
        return rendered[:limit] + f"... ({len(rendered)} chars)"
    return rendered


def _truncate_block(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    cleaned = text.replace("\r\n", "\n").rstrip("\n")
    if len(cleaned) <= limit:
        return cleaned
    omitted = len(cleaned) - limit
    return f"{cleaned[:limit]}\n... [{omitted} chars truncated]"


def _indent_block(text: str, prefix: str = "  │ ") -> str:
    lines = _truncate_block(text).splitlines()
    return "\n".join(f"{prefix}{line}" for line in lines)


def _format_usage(usage: dict[str, Any] | None) -> str:
    if not isinstance(usage, dict):
        return ""
    parts: list[str] = []
    if usage.get("input_tokens") is not None:
        parts.append(f"in={usage['input_tokens']}")
    if usage.get("output_tokens") is not None:
        parts.append(f"out={usage['output_tokens']}")
    if usage.get("thinking_tokens"):
        parts.append(f"think={usage['thinking_tokens']}")
    if usage.get("cache_read_tokens") or usage.get("cache_read_input_tokens"):
        cache_val = usage.get("cache_read_tokens") or usage.get("cache_read_input_tokens")
        parts.append(f"cache={cache_val}")
    if usage.get("total_tokens") is not None:
        parts.append(f"total={usage['total_tokens']}")
    return " ".join(parts)


def _extract_total_tokens(usage: dict[str, Any] | None) -> int | None:
    if not isinstance(usage, dict):
        return None
    if isinstance(usage.get("total_tokens"), int):
        return usage["total_tokens"]
    in_t = usage.get("input_tokens") or 0
    out_t = usage.get("output_tokens") or 0
    cache_r = usage.get("cache_read_tokens") or usage.get("cache_read_input_tokens") or 0
    cache_c = usage.get("cache_creation_input_tokens") or 0
    total = int(in_t) + int(out_t) + int(cache_r) + int(cache_c)
    return total if total > 0 else None


def parse_stream_json_line(
    raw_line: str,
) -> tuple[str | None, list[dict[str, Any]], dict[str, Any]]:
    """Parse a single NDJSON line from coding CLIs (agy, gemini, claude).

    Returns `(formatted_text_or_none, structured_events, metadata_updates)`:
      - `formatted_text_or_none`:
          - formatted string ending in '\\n' when recognized
          - "" when recognized but intentionally suppressed (no-op heartbeat/echo)
          - None when not a recognized stream-json event (caller emits verbatim)
      - `structured_events`: list of `{kind, text, data}` dicts for `events.jsonl`
      - `metadata_updates`: optional dict with `session_id`, `total_tokens`, `total_cost_usd`,
        `assistant_text`, `asked_question`
    """
    stripped = raw_line.strip()
    if not stripped or not stripped.startswith("{") or not stripped.endswith("}"):
        return None, [], {}
    try:
        obj = json.loads(stripped)
    except json.JSONDecodeError:
        return None, [], {}
    if not isinstance(obj, dict):
        return None, [], {}

    events: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}

    # --- 1. Antigravity CLI (`agy --output-format stream-json`) ---
    if "event" in obj and isinstance(obj.get("event"), str):
        ev = obj["event"]
        if ev == "init":
            init = obj.get("init") or {}
            conv = obj.get("conversation_id") or init.get("conversation_id") or ""
            perm = init.get("permission_mode") or "default"
            cwd = init.get("cwd") or ""
            tools = init.get("tools") or []
            model = init.get("model")
            if conv:
                meta["session_id"] = str(conv)
            parts = [f"conversation={conv}" if conv else None]
            if model:
                parts.append(f"model={model}")
            parts.append(f"permission_mode={perm}")
            if cwd:
                parts.append(f"cwd={cwd}")
            if isinstance(tools, list) and tools:
                parts.append(f"tools={len(tools)}")
            summary = " · ".join(p for p in parts if p)
            events.append(
                {
                    "kind": "session",
                    "text": summary,
                    "data": {
                        "session_id": conv or None,
                        "model": model,
                        "permission_mode": perm,
                        "cwd": cwd,
                        "tools_count": len(tools) if isinstance(tools, list) else 0,
                    },
                }
            )
            return f"[session] {summary}\n", events, meta

        if ev == "step_update":
            su = obj.get("step_update") or {}
            if su.get("conversation_id"):
                meta["session_id"] = str(su["conversation_id"])
            step_type = str(su.get("step_type") or "")
            state = str(su.get("state") or "")
            idx = su.get("step_index")
            idx_tag = f"#{idx}" if idx is not None else ""
            dur = su.get("duration_seconds")
            dur_str = f"{dur:.2f}s" if isinstance(dur, (int, float)) else ""

            if step_type in ("user_input", "system_message"):
                return "", [], meta

            out_lines: list[str] = []

            if step_type == "tool":
                tinfo = su.get("tool_info") or {}
                tname = str(su.get("tool_name") or tinfo.get("name") or "tool")
                params = tinfo.get("parameters") or tinfo.get("arguments")
                if tname.lower() in ASK_TOOL_NAMES:
                    meta["asked_question"] = True
                if state in ("ACTIVE", "RUNNING", "PENDING", ""):
                    p_str = f" {_compact_json(params)}" if params else ""
                    out_lines.append(f"[tool {idx_tag} ▶] {tname}{p_str}")
                    events.append(
                        {
                            "kind": "tool_start",
                            "text": f"{tname}{p_str}",
                            "data": {
                                "step_index": idx,
                                "tool_name": tname,
                                "parameters": params if isinstance(params, dict) else {},
                            },
                        }
                    )
                else:
                    is_err = state.upper() in ("ERROR", "FAILED", "DENIED", "CANCELLED") or bool(
                        tinfo.get("error") or su.get("error")
                    )
                    icon = "✗" if is_err else "✓"
                    meta_str = ", ".join(p for p in (state, dur_str) if p)
                    out_lines.append(f"[tool {idx_tag} {icon}] {tname} ({meta_str})")
                    err_val = tinfo.get("error") or su.get("error")
                    if err_val:
                        out_lines.append(f"[error] {err_val}")
                    output_val = tinfo.get("output")
                    output_text = ""
                    if isinstance(output_val, str) and output_val.strip():
                        output_text = _truncate_block(output_val)
                        out_lines.append(_indent_block(output_val))
                    elif output_val is not None and not isinstance(output_val, str):
                        output_text = _compact_json(output_val, MAX_OUTPUT_CHARS)
                        out_lines.append(_indent_block(output_text))
                    events.append(
                        {
                            "kind": "tool_end",
                            "text": f"{tname} ({meta_str})",
                            "data": {
                                "step_index": idx,
                                "tool_name": tname,
                                "state": state,
                                "duration_seconds": dur,
                                "is_error": is_err,
                                "error": str(err_val) if err_val else None,
                                "output": output_text,
                                "parameters": params if isinstance(params, dict) else {},
                            },
                        }
                    )
                    if err_val:
                        events.append({"kind": "error", "text": f"{tname}: {err_val}", "data": {"tool_name": tname}})
                return ("\n".join(out_lines) + "\n") if out_lines else "", events, meta

            if step_type == "agent_response":
                thinking = su.get("thinking_delta") or su.get("thinking")
                if isinstance(thinking, str) and thinking.strip():
                    out_lines.append(f"[thinking] {thinking.strip()}")
                    events.append({"kind": "thinking", "text": thinking.strip(), "data": {"step_index": idx}})
                delta = su.get("text_delta") or su.get("text")
                is_active_delta = state.upper() in ("ACTIVE", "RUNNING", "STREAMING")
                if isinstance(delta, str) and delta:
                    if is_active_delta:
                        # Mark raw streaming delta so StreamOutputFormatter coalesces it cleanly
                        meta["stream_delta"] = delta
                        meta["stream_step"] = idx
                        return delta, events, meta
                    cleaned_delta = delta.rstrip("\n")
                    out_lines.append(cleaned_delta)
                    meta["assistant_text"] = cleaned_delta
                    meta["stream_delta_final"] = delta
                    meta["stream_step"] = idx
                    if QUESTION_HINT_RE.search(cleaned_delta):
                        meta["asked_question"] = True
                    events.append(
                        {
                            "kind": "assistant",
                            "text": cleaned_delta,
                            "data": {"step_index": idx, "duration_seconds": dur},
                        }
                    )
                usage = su.get("usage")
                usage_str = _format_usage(usage)
                if usage_str and state == "DONE":
                    tail = f" ({dur_str})" if dur_str else ""
                    out_lines.append(f"[usage {idx_tag}] {usage_str}{tail}")
                    tot = _extract_total_tokens(usage)
                    if tot is not None:
                        meta["total_tokens"] = tot
                    events.append(
                        {
                            "kind": "usage",
                            "text": f"{usage_str}{tail}",
                            "data": {"step_index": idx, "usage": usage, "duration_seconds": dur},
                        }
                    )
                err_val = su.get("error") or su.get("error_message")
                if err_val:
                    out_lines.append(f"[error] {err_val}")
                    events.append({"kind": "error", "text": str(err_val), "data": {"step_index": idx}})
                return ("\n".join(out_lines) + "\n") if out_lines else "", events, meta

            err_val = su.get("error") or su.get("error_message")
            if err_val:
                msg = f"step {idx_tag} ({step_type}/{state}): {err_val}"
                out_lines.append(f"[error] {msg}")
                events.append({"kind": "error", "text": msg, "data": {"step_index": idx, "step_type": step_type}})
            elif step_type:
                detail = su.get("message") or su.get("text_delta") or ""
                extra = f": {detail}" if detail else ""
                out_lines.append(f"[step {idx_tag}] {step_type} ({state}){extra}")
                events.append(
                    {
                        "kind": "lifecycle",
                        "text": f"step {idx_tag}: {step_type} ({state}){extra}",
                        "data": {"step_index": idx, "step_type": step_type, "state": state},
                    }
                )
            return ("\n".join(out_lines) + "\n") if out_lines else "", events, meta

        if ev == "result":
            res = obj.get("result") or {}
            if res.get("conversation_id"):
                meta["session_id"] = str(res["conversation_id"])
            status = str(res.get("status") or "DONE")
            dur = res.get("duration_seconds")
            dur_str = f"duration={dur:.2f}s" if isinstance(dur, (int, float)) else ""
            turns = res.get("num_turns")
            turns_str = f"turns={turns}" if turns is not None else ""
            usage = res.get("usage")
            usage_str = _format_usage(usage)
            tot = _extract_total_tokens(usage)
            if tot is not None:
                meta["total_tokens"] = tot
            resp_text = res.get("response")
            if isinstance(resp_text, str) and resp_text.strip():
                meta["assistant_text"] = resp_text.strip()
                if QUESTION_HINT_RE.search(resp_text.strip()):
                    meta["asked_question"] = True
            parts = [f"status={status}", turns_str, dur_str, f"tokens: {usage_str}" if usage_str else ""]
            summary = " · ".join(p for p in parts if p)
            lines = [f"[result] {summary}"]
            events.append(
                {
                    "kind": "result",
                    "text": summary,
                    "data": {
                        "status": status,
                        "num_turns": turns,
                        "duration_seconds": dur,
                        "usage": usage,
                    },
                }
            )
            err_val = res.get("error") or obj.get("error")
            if err_val:
                lines.append(f"[error] {err_val}")
                events.append({"kind": "error", "text": str(err_val), "data": {}})
            elif status.upper() not in ("SUCCESS", "OK", "DONE"):
                if isinstance(resp_text, str) and resp_text.strip():
                    lines.append(f"[error] {resp_text.strip()}")
                    events.append({"kind": "error", "text": resp_text.strip(), "data": {}})
            return "\n".join(lines) + "\n", events, meta

        if ev == "error":
            err_val = obj.get("error") or obj.get("message") or _compact_json(obj)
            events.append({"kind": "error", "text": str(err_val), "data": {}})
            return f"[error] {err_val}\n", events, meta

    # --- 2. Claude Code & Gemini CLI (`"type": ...`) ---
    ev_type = obj.get("type")
    if isinstance(ev_type, str):
        if obj.get("session_id"):
            meta["session_id"] = str(obj["session_id"])

        # Suppress noisy Claude Code heartbeats / allowed rate-limit events
        if ev_type == "rate_limit_event":
            rl = obj.get("rate_limit_info") or {}
            if rl.get("status") == "allowed":
                return "", [], meta
            msg = f"Rate limit status: {rl.get('status')} ({rl.get('rateLimitType') or ''})"
            events.append({"kind": "error", "text": msg, "data": rl})
            return f"[error] {msg}\n", events, meta

        if ev_type == "system":
            subtype = obj.get("subtype") or ""
            if subtype in ("thinking_tokens", "hook_started", "hook_response"):
                return "", [], meta
            if subtype == "init":
                parts = [
                    f"model={obj['model']}" if obj.get("model") else "",
                    f"session={obj['session_id']}" if obj.get("session_id") else "",
                    f"permission_mode={obj['permissionMode']}" if obj.get("permissionMode") else "",
                    f"cwd={obj['cwd']}" if obj.get("cwd") else "",
                ]
                summary = " · ".join(p for p in parts if p)
                events.append(
                    {
                        "kind": "session",
                        "text": summary,
                        "data": {
                            "session_id": obj.get("session_id"),
                            "model": obj.get("model"),
                            "permission_mode": obj.get("permissionMode"),
                            "cwd": obj.get("cwd"),
                            "tools_count": len(obj.get("tools") or []),
                        },
                    }
                )
                return (f"[session] {summary}\n" if summary else ""), events, meta
            msg = obj.get("message") or subtype
            if msg:
                events.append({"kind": "session", "text": str(msg), "data": {"subtype": subtype}})
                return f"[session] {msg}\n", events, meta
            return "", [], meta

        if ev_type == "assistant" and isinstance(obj.get("message"), dict):
            content = obj["message"].get("content")
            lines = []
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "thinking" and block.get("thinking"):
                        t_txt = str(block["thinking"]).strip()
                        if t_txt:
                            lines.append(f"[thinking] {t_txt}")
                            events.append({"kind": "thinking", "text": t_txt, "data": {}})
                    elif btype == "text" and block.get("text"):
                        txt = str(block["text"]).rstrip("\n")
                        lines.append(txt)
                        meta["assistant_text"] = txt
                        if QUESTION_HINT_RE.search(txt):
                            meta["asked_question"] = True
                        events.append({"kind": "assistant", "text": txt, "data": {"model": obj["message"].get("model")}})
                    elif btype == "tool_use":
                        name = str(block.get("name") or "tool")
                        inp = block.get("input")
                        if name.lower() in ASK_TOOL_NAMES:
                            meta["asked_question"] = True
                        lines.append(f"[tool ▶] {name} {_compact_json(inp)}")
                        events.append(
                            {
                                "kind": "tool_start",
                                "text": f"{name} {_compact_json(inp)}",
                                "data": {
                                    "tool_name": name,
                                    "tool_use_id": block.get("id"),
                                    "parameters": inp if isinstance(inp, dict) else {},
                                },
                            }
                        )
            elif isinstance(content, str) and content:
                txt = content.rstrip("\n")
                lines.append(txt)
                meta["assistant_text"] = txt
                events.append({"kind": "assistant", "text": txt, "data": {}})
            usage = obj["message"].get("usage")
            usage_str = _format_usage(usage)
            if usage_str and lines:
                lines.append(f"[usage] {usage_str}")
                tot = _extract_total_tokens(usage)
                if tot is not None:
                    meta["total_tokens"] = tot
                events.append({"kind": "usage", "text": usage_str, "data": {"usage": usage}})
            return ("\n".join(lines) + "\n") if lines else "", events, meta

        if ev_type == "user" and isinstance(obj.get("message"), dict):
            content = obj["message"].get("content")
            lines = []
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        is_err = bool(block.get("is_error"))
                        icon = "✗" if is_err else "✓"
                        state = "ERROR" if is_err else "DONE"
                        tid = str(block.get("tool_use_id") or "")[:12]
                        lines.append(f"[tool {icon}] result {tid} ({state})")
                        raw_c = block.get("content")
                        joined = ""
                        if isinstance(raw_c, str) and raw_c.strip():
                            joined = raw_c.strip()
                        elif isinstance(raw_c, list):
                            text_parts = [
                                str(p.get("text", "")) for p in raw_c if isinstance(p, dict) and p.get("text")
                            ]
                            joined = "\n".join(text_parts).strip()
                        if joined:
                            lines.append(f"[error] {joined}" if is_err else _indent_block(joined))
                        events.append(
                            {
                                "kind": "tool_end",
                                "text": f"result {tid} ({state})",
                                "data": {
                                    "tool_name": tid or "tool",
                                    "state": state,
                                    "is_error": is_err,
                                    "error": joined if is_err else None,
                                    "output": _truncate_block(joined) if not is_err else "",
                                },
                            }
                        )
                        if is_err and joined:
                            events.append({"kind": "error", "text": joined, "data": {"tool_use_id": tid}})
            return ("\n".join(lines) + "\n") if lines else "", events, meta

        # Gemini CLI: init / message / tool_use / tool_result / error / result
        if ev_type == "init":
            parts = [
                f"model={obj['model']}" if obj.get("model") else "",
                f"session={obj['session_id']}" if obj.get("session_id") else "",
            ]
            summary = " · ".join(p for p in parts if p)
            events.append(
                {
                    "kind": "session",
                    "text": summary,
                    "data": {"session_id": obj.get("session_id"), "model": obj.get("model")},
                }
            )
            return (f"[session] {summary}\n" if summary else ""), events, meta

        if ev_type == "message":
            role = obj.get("role")
            text = obj.get("content") or obj.get("text") or ""
            if role == "user":
                return "", [], meta
            if isinstance(text, str) and text:
                cleaned = text.rstrip("\n")
                meta["assistant_text"] = cleaned
                if QUESTION_HINT_RE.search(cleaned):
                    meta["asked_question"] = True
                events.append({"kind": "assistant", "text": cleaned, "data": {"role": role}})
                return cleaned + "\n", events, meta
            return "", [], meta

        if ev_type == "tool_use":
            name = str(obj.get("tool_name") or obj.get("name") or "tool")
            params = obj.get("parameters") or obj.get("args") or {}
            if name.lower() in ASK_TOOL_NAMES:
                meta["asked_question"] = True
            events.append(
                {
                    "kind": "tool_start",
                    "text": f"{name} {_compact_json(params)}",
                    "data": {"tool_name": name, "parameters": params if isinstance(params, dict) else {}},
                }
            )
            return f"[tool ▶] {name} {_compact_json(params)}\n", events, meta

        if ev_type == "tool_result":
            name = str(obj.get("tool_name") or obj.get("name") or obj.get("tool_id") or "tool")
            status = str(obj.get("status") or "done")
            is_err = status.lower() in ("error", "failed") or bool(obj.get("error"))
            icon = "✗" if is_err else "✓"
            lines = [f"[tool {icon}] {name} ({status})"]
            if obj.get("error"):
                lines.append(f"[error] {obj['error']}")
            out = obj.get("output")
            out_text = ""
            if isinstance(out, str) and out.strip():
                out_text = _truncate_block(out)
                lines.append(_indent_block(out))
            events.append(
                {
                    "kind": "tool_end",
                    "text": f"{name} ({status})",
                    "data": {
                        "tool_name": name,
                        "state": status,
                        "is_error": is_err,
                        "error": str(obj["error"]) if obj.get("error") else None,
                        "output": out_text,
                    },
                }
            )
            if obj.get("error"):
                events.append({"kind": "error", "text": f"{name}: {obj['error']}", "data": {"tool_name": name}})
            return "\n".join(lines) + "\n", events, meta

        if ev_type == "error":
            err_msg = obj.get("message") or obj.get("error") or _compact_json(obj)
            events.append({"kind": "error", "text": str(err_msg), "data": {}})
            return f"[error] {err_msg}\n", events, meta

        if ev_type == "result":
            is_err = bool(obj.get("is_error"))
            status = obj.get("status") or obj.get("subtype") or ("error" if is_err else "success")
            parts = [f"status={status}"]
            if obj.get("num_turns") is not None:
                parts.append(f"turns={obj['num_turns']}")
            if obj.get("duration_ms") is not None:
                parts.append(f"duration={float(obj['duration_ms']) / 1000.0:.2f}s")
            cost_val = obj.get("total_cost_usd")
            if isinstance(cost_val, (int, float)):
                meta["total_cost_usd"] = float(cost_val)
                parts.append(f"cost=${float(cost_val):.4f}")
            usage = obj.get("usage") or obj.get("stats")
            usage_str = _format_usage(usage)
            tot = _extract_total_tokens(usage)
            if tot is not None:
                meta["total_tokens"] = tot
            if usage_str:
                parts.append(f"tokens: {usage_str}")
            summary = " · ".join(parts)
            lines = [f"[result] {summary}"]
            events.append(
                {
                    "kind": "result",
                    "text": summary,
                    "data": {
                        "status": status,
                        "is_error": is_err,
                        "num_turns": obj.get("num_turns"),
                        "duration_ms": obj.get("duration_ms"),
                        "total_cost_usd": cost_val,
                        "usage": usage,
                    },
                }
            )
            if is_err or str(status).lower() in ("error", "failed"):
                detail = obj.get("error") or obj.get("result")
                if detail:
                    lines.append(f"[error] {detail}")
                    events.append({"kind": "error", "text": str(detail), "data": {}})
            return "\n".join(lines) + "\n", events, meta

    return None, [], {}


def format_stream_json_line(raw_line: str) -> str | None:
    """Backward-compatible wrapper returning only the formatted log text."""
    formatted, _, _ = parse_stream_json_line(raw_line)
    return formatted


class StreamOutputFormatter:
    """Line-buffered incremental parser & formatter for coding CLI stream-json output.

    Non-JSON lines (stderr errors, tracebacks, plain stdout) are preserved verbatim.
    Coalesces streaming token deltas (e.g. agy ACTIVE text_delta) into clean log lines
    and single assistant events while exposing live_deltas for real-time UI updates.
    """

    def __init__(self) -> None:
        self._buf = ""
        self._active_text_step: Any = None
        self._active_text_buf: str = ""
        self._active_text_needs_nl: bool = False
        self.live_deltas: list[str] = []
        self.session_id: str | None = None
        self.total_tokens: int | None = None
        self.total_cost_usd: float | None = None
        self.last_assistant_text: str | None = None
        self.asked_question: bool = False

    def feed(self, text: str) -> str:
        rendered, _ = self.feed_rich(text)
        return rendered

    def flush(self) -> str:
        rendered, _ = self.flush_rich()
        return rendered

    def pop_live_deltas(self) -> list[str]:
        if not self.live_deltas:
            return []
        out = self.live_deltas
        self.live_deltas = []
        return out

    def feed_rich(self, text: str) -> tuple[str, list[dict[str, Any]]]:
        if not text:
            return "", []
        self._buf += text
        out_parts: list[str] = []
        all_events: list[dict[str, Any]] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            rendered, evs = self._process_line(line + "\n")
            if rendered:
                out_parts.append(rendered)
            if evs:
                all_events.extend(evs)
        return "".join(out_parts), all_events

    def flush_rich(self) -> tuple[str, list[dict[str, Any]]]:
        out_parts: list[str] = []
        all_events: list[dict[str, Any]] = []
        if self._buf:
            rem = self._buf
            self._buf = ""
            r, evs = self._process_line(rem)
            if r:
                out_parts.append(r)
            if evs:
                all_events.extend(evs)
        r_tail, evs_tail = self._flush_active_text()
        if r_tail:
            out_parts.append(r_tail)
        if evs_tail:
            all_events.extend(evs_tail)
        return "".join(out_parts), all_events

    def _flush_active_text(self) -> tuple[str, list[dict[str, Any]]]:
        if not self._active_text_buf:
            return "", []
        full = self._active_text_buf.rstrip("\n")
        step = self._active_text_step
        nl_suffix = "\n" if self._active_text_needs_nl else ""
        self._active_text_buf = ""
        self._active_text_step = None
        self._active_text_needs_nl = False
        if full:
            self.last_assistant_text = full
            if QUESTION_HINT_RE.search(full):
                self.asked_question = True
            return nl_suffix, [{"kind": "assistant", "text": full, "data": {"step_index": step}}]
        return nl_suffix, []

    def _apply_meta(self, meta: dict[str, Any]) -> None:
        if meta.get("session_id"):
            self.session_id = str(meta["session_id"])
        if isinstance(meta.get("total_tokens"), int):
            self.total_tokens = meta["total_tokens"]
        if isinstance(meta.get("total_cost_usd"), float):
            self.total_cost_usd = meta["total_cost_usd"]
        if meta.get("assistant_text"):
            self.last_assistant_text = str(meta["assistant_text"])
        if meta.get("asked_question"):
            self.asked_question = True

    def _process_line(self, line_with_nl: str) -> tuple[str, list[dict[str, Any]]]:
        formatted, events, meta = parse_stream_json_line(line_with_nl)

        # Case 1: Active streaming text_delta chunk (coalesce without extra newlines)
        if "stream_delta" in meta:
            delta = str(meta["stream_delta"])
            step = meta.get("stream_step")
            prefix_log = ""
            prefix_evs: list[dict[str, Any]] = []
            if self._active_text_buf and step != self._active_text_step:
                prefix_log, prefix_evs = self._flush_active_text()
            self._active_text_step = step
            self._active_text_buf += delta
            self._active_text_needs_nl = not delta.endswith("\n")
            self.live_deltas.append(delta)
            self._apply_meta(meta)
            return prefix_log + delta, prefix_evs + events

        # Case 2: Final DONE chunk for a coalesced streaming response
        if "stream_delta_final" in meta and self._active_text_buf and meta.get("stream_step") == self._active_text_step:
            final_delta = str(meta["stream_delta_final"])
            full_text = (self._active_text_buf + final_delta).rstrip("\n")
            self._active_text_buf = ""
            self._active_text_step = None
            self._active_text_needs_nl = False
            meta["assistant_text"] = full_text
            if QUESTION_HINT_RE.search(full_text):
                meta["asked_question"] = True
            self._apply_meta(meta)
            # Replace the partial assistant event text with the full coalesced text
            updated_events = []
            for ev in events:
                if ev.get("kind") == "assistant":
                    updated_events.append({**ev, "text": full_text})
                else:
                    updated_events.append(ev)
            # Emit only the final delta (plus newline if needed) + any trailing lines like [usage]
            trailing_lines = [
                ln for ln in (formatted or "").splitlines() if ln.startswith("[usage") or ln.startswith("[error") or ln.startswith("[thinking")
            ]
            rendered_final = final_delta + ("" if final_delta.endswith("\n") else "\n")
            if trailing_lines:
                rendered_final += "\n".join(trailing_lines) + "\n"
            return rendered_final, updated_events

        # Any other event interrupts an in-progress streaming buffer: flush it cleanly first
        prefix_log = ""
        prefix_evs = []
        if self._active_text_buf:
            prefix_log, prefix_evs = self._flush_active_text()

        self._apply_meta(meta)
        if formatted is None:
            stripped = line_with_nl.strip()
            if not stripped:
                return prefix_log + line_with_nl, prefix_evs
            is_err = bool(
                re.search(
                    r"(^[a-z0-9_]*error:|\bfatal:|[a-z0-9_]*exception:|traceback \(most recent call last\)|"
                    r"permission denied|command not found|\binterrupted\b)",
                    stripped,
                    re.IGNORECASE,
                )
            )
            ev_kind = "error" if is_err else "raw"
            return prefix_log + line_with_nl, prefix_evs + [{"kind": ev_kind, "text": stripped, "data": {}}]
        return prefix_log + formatted, prefix_evs + events
